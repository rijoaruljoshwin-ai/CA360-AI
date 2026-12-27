"""Encrypted file storage for the local GST pilot.

The master key is operator-managed and stored outside the pilot data tree.
Database contents, multipart temporary files and CSV Desk data are not encrypted
by this module. The legacy demo has its existing plaintext behavior.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import hmac
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.security.scope import workspace

MAGIC = b"CA360-file-v1\x00"
LIMIT = 64 * 1024 * 1024
OVERHEAD = len(MAGIC) + 12 + 16
MARKER = "file-vault-v1"
AREAS = ("uploads", "reports")
DEFAULT_ROOT = Path.home() / ".ca360-secure-pilot"
DEFAULT_KEY = Path.home() / ".ca360-pilot-files.key"
_active = ContextVar("ca360_file_vault", default=None)


class VaultError(OSError):
    """An unavailable or unauthenticated file. Never return raw bytes on error."""


def linked(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def check_key(key: bytes) -> None:
    if not isinstance(key, bytes) or len(key) != 32:
        raise VaultError("A 32-byte file encryption key is required.")


def publish(path: Path, content: bytes, *, replace: bool = False, staging_dir: Path | None = None) -> None:
    """Write a temporary file on the same filesystem, flush, then publish. New files cannot overwrite others.

    Callers must validate the path. Online writers use exclusive publication
    through a hard link. Offline migration uses an atomic replacement.
    """
    tmp = None
    try:
        with NamedTemporaryFile(prefix=".ca360-stage-", dir=staging_dir or path.parent, delete=False) as out:
            tmp = Path(out.name)
            out.write(content)
            out.flush()
            os.fsync(out.fileno())
        if replace:
            os.replace(tmp, path)
        else:
            os.link(tmp, path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def key_location(path: Path, data_dir: Path) -> Path:
    if linked(path) or path.resolve().is_relative_to(data_dir.resolve()):
        raise VaultError("Keep the key in a separate local file outside the pilot data directory.")
    return path


def init_key(path: Path, data_dir: Path) -> None:
    path = key_location(path, data_dir)
    if (data_dir / MARKER).exists() or linked(data_dir / MARKER):
        raise VaultError("This pilot already has a file key. Recover the original key.")
    # Never replace an existing key. Parent must already exist.
    publish(path, AESGCM.generate_key(bit_length=256))


def load_key(path: Path, data_dir: Path) -> bytes:
    path = key_location(path, data_dir)
    if not path.is_file():
        raise VaultError("File key missing. Restore the original key or initialize a new pilot.")
    if os.name == "posix" and path.stat().st_mode & 0o077:
        raise VaultError("File key must be accessible only by its owner.")
    with path.open("rb") as source:
        key = source.read(33)
    check_key(key)
    return key


class FileVault:
    def __init__(self, root: Path, firm: str, master_key: bytes):
        check_key(master_key)
        if not re.fullmatch(r"[0-9a-f]{32}", firm):
            raise VaultError("Invalid firm identifier.")
        if linked(root) or linked(root.parent):
            raise VaultError("Linked storage paths are unsupported.")
        self.root = root.resolve()
        self.firm = firm
        key = HKDF(
            algorithm=hashes.SHA256(), length=32, salt=None,
            info=b"CA360-file-v1/firm/" + firm.encode("ascii"),
        ).derive(master_key)
        self.cipher = AESGCM(key)

    def relative(self, path: Path, area: str) -> str:
        if area not in AREAS or not path.is_absolute():
            raise VaultError("Invalid storage area.")
        try:
            parts = path.relative_to(self.root).parts
        except ValueError as exc:
            raise VaultError("File is outside the firm workspace.") from exc
        if len(parts) < 2 or parts[0] != area or ".." in parts:
            raise VaultError("File is outside the designated storage area.")
        cursor = self.root
        for part in parts:
            cursor /= part
            if linked(cursor):
                raise VaultError("Linked storage paths are unsupported.")
        return "/".join(parts)

    def aad(self, path: Path, area: str) -> bytes:
        return MAGIC + self.firm.encode("ascii") + b"\x00" + self.relative(path, area).encode("utf-8")

    def seal(self, path: Path, area: str, content: bytes) -> bytes:
        if len(content) > LIMIT:
            raise VaultError("File exceeds the pilot storage limit.")
        nonce = os.urandom(12)
        return MAGIC + nonce + self.cipher.encrypt(nonce, content, self.aad(path, area))

    def open(self, path: Path, area: str, blob: bytes) -> bytes:
        if (not blob.startswith(MAGIC) or len(blob) < OVERHEAD
                or len(blob) > LIMIT + OVERHEAD):
            raise VaultError("Encrypted file unavailable or invalid.")
        nonce = blob[len(MAGIC):len(MAGIC) + 12]
        try:
            return self.cipher.decrypt(nonce, blob[len(MAGIC) + 12:], self.aad(path, area))
        except InvalidTag as exc:
            raise VaultError("Encrypted file failed authentication.") from exc

    def read(self, path: Path, area: str) -> bytes:
        self.relative(path, area)
        return self.open(path, area, read_bounded(path))

    def write(self, path: Path, area: str, content: bytes) -> None:
        sealed = self.seal(path, area, content)
        publish(path, sealed, staging_dir=self.root)


def read_bounded(path: Path) -> bytes:
    if not path.is_file() or linked(path):
        raise VaultError("Stored file unavailable.")
    with path.open("rb") as source:
        blob = source.read(LIMIT + OVERHEAD + 1)
    if len(blob) > LIMIT + OVERHEAD:
        raise VaultError("Stored file exceeds the pilot storage limit.")
    return blob


@contextmanager
def scoped_files(root: Path, firm: str, master_key: bytes):
    marker = _active.set(FileVault(root, firm, master_key))
    try:
        yield
    finally:
        _active.reset(marker)


def active_vault() -> FileVault | None:
    root = workspace()
    if root is None:
        return None
    vault = _active.get()
    if vault is None or vault.root != root:
        raise VaultError("Encrypted storage is unavailable.")
    return vault


def write_file(path: Path, area: str, content: bytes) -> None:
    vault = active_vault()
    if vault is None:
        path.write_bytes(content)
    else:
        vault.write(path, area, content)


def read_file(path: Path, area: str) -> bytes:
    vault = active_vault()
    return path.read_bytes() if vault is None else vault.read(path, area)


def files_in(data_dir: Path, key: bytes):
    """Walk only the known GST desk file areas, with no linked paths."""
    firms = data_dir / "firms"
    if linked(firms):
        raise VaultError("Linked storage paths are unsupported.")
    if not firms.exists():
        return
    if not firms.is_dir():
        raise VaultError("Invalid firms directory.")

    def fail(error):
        raise error

    for firm in sorted(firms.iterdir()):
        if linked(firm) or not firm.is_dir() or not re.fullmatch(r"[0-9a-f]{32}", firm.name):
            raise VaultError("Unexpected firm storage directory.")
        backend = firm / "backend"
        if linked(backend):
            raise VaultError("Linked storage paths are unsupported.")
        vault = FileVault(backend, firm.name, key)
        for area in AREAS:
            directory = backend / area
            if linked(directory):
                raise VaultError("Linked storage paths are unsupported.")
            if not directory.exists():
                continue
            if not directory.is_dir():
                raise VaultError("Invalid file storage directory.")
            for folder, dirs, names in directory.walk(on_error=fail):
                for name in dirs + names:
                    path = folder / name
                    if linked(path):
                        raise VaultError("Linked storage paths are unsupported.")
                    if name in names:
                        vault.relative(path, area)
                        yield vault, path, area


def prepare_installation(data_dir: Path, key: bytes, *, migrate: bool = False) -> int:
    """Validate key and files before launch; explicitly migrate legacy files offline.

    The pending marker prevents starting the server during a partial migration.
    A ready vault never treats unrecognized plaintext as a legacy asset.
    """
    check_key(key)
    if linked(data_dir):
        raise VaultError("Linked pilot directories are unsupported.")
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    data_dir = data_dir.resolve()
    marker = data_dir / MARKER
    # A non-secret key identifier binds a previously initialized pilot to its key.
    fingerprint = hmac.digest(key, b"CA360-file-v1/key-check", hashlib.sha256).hex().encode()
    pending, ready = b"pending " + fingerprint, b"ready " + fingerprint
    current = None
    if linked(marker):
        raise VaultError("Invalid file key marker.")
    if marker.exists():
        with marker.open("rb") as source:
            current = source.read(74)
        if not (hmac.compare_digest(current, pending) or hmac.compare_digest(current, ready)):
            raise VaultError("The file key does not match this pilot.")
    if current == pending and not migrate:
        raise VaultError("Incomplete file migration. Stop both desks and run seal with the original key.")

    plaintext = []
    count = 0
    # Validate *all* existing ciphertext before modifying anything.
    for vault, path, area in files_in(data_dir, key):
        blob = read_bounded(path)
        if blob.startswith(MAGIC):
            vault.open(path, area, blob)
        elif migrate and current != ready and len(blob) <= LIMIT:
            plaintext.append((vault, path, area))
        else:
            raise VaultError("Unencrypted or invalid file found. Check recovery instructions.")
        count += 1

    if plaintext:
        if current is None:
            publish(marker, pending)
        for vault, path, area in plaintext:
            blob = read_bounded(path)
            # Offline only. If interrupted, the same key can resume.
            publish(path, vault.seal(path, area, blob), replace=True, staging_dir=vault.root)
    if current != ready:
        publish(marker, ready, replace=current == pending or bool(plaintext))
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("init-key", "seal", "verify"))
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--key-file", type=Path, default=DEFAULT_KEY)
    args = parser.parse_args()
    try:
        if args.action == "init-key":
            init_key(args.key_file, args.data_dir)
            print("New key created. Back it up privately before use.")
        else:
            key = load_key(args.key_file, args.data_dir)
            count = prepare_installation(args.data_dir, key, migrate=args.action == "seal")
            print(f"{args.action}: {count} file(s) authenticated.")
    except OSError as exc:
        parser.exit(1, f"File vault unavailable: {exc}\n")


if __name__ == "__main__":
    main()
