"""Encrypted file and recovery checks using only temporary synthetic assets."""

from pathlib import Path
import os

import pytest

from app.security import file_vault as storage
from app.security.scope import firm_scope

FIRM = "a" * 32
OTHER = "b" * 32
PAYLOAD = b"synthetic private invoice\x00\x01"


@pytest.fixture
def vault_setup(tmp_path):
    root = tmp_path / "pilot"
    backend = root / "firms" / FIRM / "backend"
    for area in storage.AREAS:
        (backend / area).mkdir(parents=True, exist_ok=True)
    key = os.urandom(32)
    return root, backend, key


def test_key_file_and_marker(vault_setup, tmp_path):
    root, _, key = vault_setup
    path = tmp_path / "key"
    storage.init_key(path, root)
    original = storage.load_key(path, root)
    assert len(original) == 32
    assert original != key
    with pytest.raises(FileExistsError):
        storage.init_key(path, root)
    assert original == storage.load_key(path, root)
    with pytest.raises(storage.VaultError):
        storage.init_key(root / "key", root)
    with pytest.raises(storage.VaultError):
        storage.load_key(tmp_path / "missing", root)
    storage.prepare_installation(root, original)
    with pytest.raises(storage.VaultError):
        storage.prepare_installation(root, key)
    if os.name == "posix":
        path.chmod(0o644)
        with pytest.raises(storage.VaultError):
            storage.load_key(path, root)


def test_round_trip_and_nonce(vault_setup):
    root, backend, key = vault_setup
    storage.prepare_installation(root, key)
    vault = storage.FileVault(backend, FIRM, key)
    path = backend / "uploads" / "first.csv"
    vault.write(path, "uploads", PAYLOAD)
    blob = path.read_bytes()
    assert blob.startswith(storage.MAGIC)
    assert PAYLOAD not in blob
    assert storage.MAGIC != blob
    assert vault.read(path, "uploads") == PAYLOAD
    assert blob != vault.seal(path, "uploads", PAYLOAD)
    with pytest.raises(FileExistsError):
        vault.write(path, "uploads", b"replacement")
    assert path.read_bytes() == blob
    assert storage.prepare_installation(root, key) == 1


@pytest.mark.parametrize("mutation", ["ciphertext", "nonce", "header", "truncate", "plaintext"])
def test_damage_fails_closed(vault_setup, mutation):
    root, backend, key = vault_setup
    storage.prepare_installation(root, key)
    path = backend / "uploads" / "original.csv"
    vault = storage.FileVault(backend, FIRM, key)
    blob = bytearray(vault.seal(path, "uploads", PAYLOAD))
    if mutation == "ciphertext":
        blob[-1] ^= 1
    elif mutation == "nonce":
        blob[len(storage.MAGIC)] ^= 1
    elif mutation == "header":
        blob[0] ^= 1
    elif mutation == "truncate":
        del blob[-8:]
    else:
        blob = bytearray(PAYLOAD)
    path.write_bytes(blob)
    with pytest.raises(storage.VaultError):
        vault.read(path, "uploads")
    with pytest.raises(storage.VaultError):
        storage.prepare_installation(root, key)
    # A completed migration cannot wrap corrupt files as if they were legacy.
    with pytest.raises(storage.VaultError):
        storage.prepare_installation(root, key, migrate=True)


def test_wrong_firm_path_and_directory(vault_setup):
    _, backend, key = vault_setup
    path = backend / "uploads" / "original.csv"
    vault = storage.FileVault(backend, FIRM, key)
    blob = vault.seal(path, "uploads", PAYLOAD)
    wrong_firm = storage.FileVault(backend, OTHER, key)
    with pytest.raises(storage.VaultError):
        wrong_firm.open(path, "uploads", blob)
    wrong_key = storage.FileVault(backend, FIRM, os.urandom(32))
    with pytest.raises(storage.VaultError):
        wrong_key.open(path, "uploads", blob)
    with pytest.raises(storage.VaultError):
        vault.open(path.with_name("other.csv"), "uploads", blob)
    with pytest.raises(storage.VaultError):
        vault.open(backend / "reports" / path.name, "reports", blob)
    with pytest.raises(storage.VaultError):
        vault.seal(backend.parent / path.name, "uploads", PAYLOAD)
    with pytest.raises(storage.VaultError):
        vault.seal(backend / "uploads" / ".." / "secret.csv", "uploads", PAYLOAD)


def test_scoped_no_plaintext_fallback(vault_setup):
    _, backend, key = vault_setup
    path = backend / "uploads" / "original.csv"
    with firm_scope(backend, "tester"):
        with pytest.raises(storage.VaultError):
            storage.write_file(path, "uploads", PAYLOAD)
        assert not path.exists()
        with storage.scoped_files(backend, FIRM, key):
            storage.write_file(path, "uploads", PAYLOAD)
            assert storage.read_file(path, "uploads") == PAYLOAD
        with pytest.raises(storage.VaultError):
            storage.read_file(path, "uploads")


def test_migration_recovers_after_interruption(vault_setup, monkeypatch):
    root, backend, key = vault_setup
    doc = backend / "uploads" / "legacy.csv"
    report = backend / "reports" / "legacy.pdf"
    doc.write_bytes(PAYLOAD)
    report.write_bytes(b"%PDF-synthetic")
    with pytest.raises(storage.VaultError):
        storage.prepare_installation(root, key)
    assert not (root / storage.MARKER).exists()
    assert doc.read_bytes() == PAYLOAD
    original = storage.publish
    count = 0

    def interrupted(path, content, **kwargs):
        nonlocal count
        if path in (doc, report):
            count += 1
            if count == 2:
                raise OSError("synthetic interrupted migration")
        return original(path, content, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(storage, "publish", interrupted)
        with pytest.raises(OSError):
            storage.prepare_installation(root, key, migrate=True)
    assert count == 2
    assert (root / storage.MARKER).read_bytes().startswith(b"pending ")
    assert doc.read_bytes().startswith(storage.MAGIC)
    assert report.read_bytes() == b"%PDF-synthetic"
    # A recovered staging artifact is outside the stored file areas.
    (backend / ".ca360-stage-crash").write_bytes(doc.read_bytes())
    with pytest.raises(storage.VaultError):
        storage.prepare_installation(root, key)
    with pytest.raises(storage.VaultError):
        storage.prepare_installation(root, os.urandom(32), migrate=True)
    assert storage.prepare_installation(root, key, migrate=True) == 2
    before = (doc.read_bytes(), report.read_bytes())
    assert storage.prepare_installation(root, key, migrate=True) == 2
    assert (doc.read_bytes(), report.read_bytes()) == before
    vault = storage.FileVault(backend, FIRM, key)
    assert vault.read(doc, "uploads") == PAYLOAD
    assert vault.read(report, "reports") == b"%PDF-synthetic"


def test_linked_paths_rejected(vault_setup, tmp_path):
    root, backend, key = vault_setup
    outside = tmp_path / "outside.csv"
    outside.write_bytes(PAYLOAD)
    link = backend / "uploads" / "linked.csv"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("Symlink creation unavailable")
    vault = storage.FileVault(backend, FIRM, key)
    with pytest.raises(storage.VaultError):
        vault.read(link, "uploads")
    with pytest.raises(storage.VaultError):
        storage.prepare_installation(root, key, migrate=True)
    assert outside.read_bytes() == PAYLOAD


def test_size_limit(vault_setup, monkeypatch):
    root, backend, key = vault_setup
    monkeypatch.setattr(storage, "LIMIT", 64)
    vault = storage.FileVault(backend, FIRM, key)
    path = backend / "reports" / "too-large.csv"
    with pytest.raises(storage.VaultError):
        vault.write(path, "reports", b"x" * 65)
    assert not path.exists()
    path.write_bytes(b"x" * 65)
    with pytest.raises(storage.VaultError):
        storage.prepare_installation(root, key, migrate=True)
    assert path.read_bytes() == b"x" * 65
