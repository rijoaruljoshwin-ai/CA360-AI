"""Offline whole-installation backup for the two authenticated CA360 desks."""
import argparse
from contextlib import closing
from getpass import getpass
from io import BytesIO
import os
from pathlib import Path, PureWindowsPath
import shutil
import sqlite3
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

MAGIC = b"CA360-backup-v1\0"
LIMIT = 64 * 1024 * 1024
IDENTITY = "identity.sqlite3"


def cipher(password, salt):
    if len(password) < 16:
        raise ValueError("Use at least 16 characters")
    kdf = Scrypt(salt=salt, length=32, n=2**17, r=8, p=1)
    return AESGCM(kdf.derive(password.encode()))


def inventory(root):
    if root.is_symlink() or root.is_junction() or not root.is_dir():
        raise ValueError("Expected a local pilot directory")
    files = {}

    def fail(error):
        raise error

    for folder, dirs, names in root.walk(on_error=fail):
        for name in dirs + names:
            path = folder / name
            if path.is_symlink() or path.is_junction():
                raise ValueError("Linked paths are unsupported")
            if name in dirs:
                continue
            if not path.is_file() or name.endswith(("-wal", "-shm", "-journal")):
                raise ValueError("Stop both desks and check database sidecars")
            info = path.stat()
            files[path.relative_to(root).as_posix()] = (info.st_size, info.st_mtime_ns)
    if IDENTITY not in files:
        raise ValueError("Missing pilot identity database")
    return files


def check(root, reset=False):
    for name in inventory(root):
        if name != IDENTITY and not name.endswith("/workspace.sqlite3"):
            continue
        path = root / name
        mode = "rw" if reset and name == IDENTITY else "ro"
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=" + mode, uri=True)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("SQLite integrity check failed")
            if name == IDENTITY:
                db.execute("SELECT username FROM users LIMIT 1")
                db.execute("SELECT digest FROM sessions LIMIT 1")
                if reset:
                    with db:
                        db.execute("DELETE FROM sessions")


def backup(root, output, password):
    if output.resolve().is_relative_to(root.resolve()):
        raise ValueError("Save outside the pilot")
    before = inventory(root)
    if sum(size for size, _ in before.values()) > LIMIT:
        raise ValueError("Pilot exceeds 64 MiB")
    check(root)
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        for name in before:
            archive.write(root / name, name)
    if inventory(root) != before or data.tell() > LIMIT:
        raise ValueError("Workspace changed or archive exceeds 64 MiB")
    salt, nonce = os.urandom(16), os.urandom(12)
    payload = cipher(password, salt).encrypt(nonce, data.getvalue(), MAGIC)
    with open(output, "xb", opener=lambda p, f: os.open(p, f, 0o600)) as stream:
        stream.write(MAGIC + salt + nonce + payload)
        stream.flush()
        os.fsync(stream.fileno())
    return len(before)


def restore(source, destination, password):
    with source.open("rb") as stream:
        if stream.read(len(MAGIC)) != MAGIC:
            raise ValueError("Unknown backup format")
        salt, nonce, payload = stream.read(16), stream.read(12), stream.read(LIMIT + 17)
    if len(payload) > LIMIT + 16 or len(payload) < 16:
        raise ValueError("Invalid backup length")
    plain = cipher(password, salt).decrypt(nonce, payload, MAGIC)
    destination.mkdir(mode=0o700)
    try:
        with ZipFile(BytesIO(plain)) as archive:
            entries = archive.infolist()
            if sum(item.file_size for item in entries) > LIMIT:
                raise ValueError("Oversized archive")
            for item in entries:
                parts = item.filename.split("/")
                if any(part in ("", ".", "..") or ":" in part or "\\" in part
                       or part.endswith((" ", ".")) or PureWindowsPath(part).is_reserved()
                       for part in parts):
                    raise ValueError("Unsupported archive path")
                target = destination.joinpath(*parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("xb") as out:
                    out.write(archive.read(item))
        check(destination, reset=True)
        return len(entries)
    except BaseException:
        shutil.rmtree(destination)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["backup", "verify", "restore"])
    parser.add_argument("archive", type=Path)
    parser.add_argument("--root", type=Path, default=Path.home() / ".ca360-secure-pilot")
    parser.add_argument("--destination", type=Path)
    args = parser.parse_args()
    if args.action == "restore" and not args.destination:
        parser.error("Restore requires --destination pointing to a new directory")
    password = getpass("Backup passphrase: ")
    if args.action == "backup":
        if password != getpass("Repeat passphrase: "):
            parser.error("Passphrases differ")
        count = backup(args.root, args.archive, password)
    elif args.action == "restore":
        count = restore(args.archive, args.destination, password)
    else:
        with TemporaryDirectory() as tmp:
            count = restore(args.archive, Path(tmp) / "check", password)
    print(args.action, "OK,", count, "files")


if __name__ == "__main__":
    try:
        main()
    except InvalidTag:
        raise SystemExit("Wrong passphrase or damaged backup")
    except (OSError, ValueError, sqlite3.Error) as error:
        raise SystemExit(str(error))
