import os
import sqlite3
from contextlib import closing

import pytest

from pilot_backup import InvalidTag, backup, restore
from tests.dual_desk_access import PASSWORD, secure


@pytest.fixture
def pilot(tmp_path):
    root = tmp_path / "pilot"
    security = secure.Security(root)
    security.provision("Sample", "owner", "admin", PASSWORD)
    return root, tmp_path / "copy", tmp_path / "restored"


def test_round_trip(pilot):
    root, archive, target = pilot
    security = secure.Security(root)
    token = security.login("owner", PASSWORD)
    workspace = security.database(security.session(token))
    for path in (workspace, workspace.parent / "backend" / workspace.name):
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE marker AS SELECT 123 AS amount")
    doc = workspace.parent / "backend/uploads/invoice.csv"
    doc.parent.mkdir()
    doc.write_bytes(b"synthetic invoice")
    assert backup(root, archive, PASSWORD) == 4
    assert b"synthetic invoice" not in archive.read_bytes()
    assert restore(archive, target, PASSWORD) == 4
    assert (target / doc.relative_to(root)).read_bytes() == doc.read_bytes()
    for path in target.rglob("workspace.sqlite3"):
        with closing(sqlite3.connect(path)) as db:
            assert db.execute("SELECT amount FROM marker").fetchone() == (123,)
    recovered = secure.Security(target)
    with pytest.raises(secure.Denied):
        recovered.session(token)
    assert recovered.login("owner", PASSWORD)
    assert security.session(token)
    with pytest.raises(FileExistsError):
        restore(archive, target, PASSWORD)
    with pytest.raises(FileExistsError):
        backup(root, archive, PASSWORD)


def test_authentication(pilot):
    root, archive, target = pilot
    backup(root, archive, PASSWORD)
    with pytest.raises(InvalidTag):
        restore(archive, target, PASSWORD + "x")
    raw = bytearray(archive.read_bytes())
    raw[-1] ^= 1
    archive.write_bytes(raw)
    with pytest.raises(InvalidTag):
        restore(archive, target, PASSWORD)
    assert not target.exists()


def test_unsafe_sources(pilot):
    root, archive, _ = pilot
    with pytest.raises(ValueError):
        backup(root, root / "copy", PASSWORD)
    (root / "identity.sqlite3-wal").touch()
    with pytest.raises(ValueError):
        backup(root, archive, PASSWORD)
    assert not archive.exists()


def test_recover_two_initialized_desks(tmp_path):
    from tests.dual_desk_access import exercise

    root = tmp_path / "original"
    from app.security.file_vault import FileVault, prepare_installation, VaultError

    key = os.urandom(32)
    exercise(root, 0, file_key=key)
    store = secure.Security(root)
    actor = store.session(store.login("worker", PASSWORD))
    backend = store.database(actor).parent / "backend"
    doc = backend / "uploads" / "backup-proof.csv"
    doc.parent.mkdir(parents=True, exist_ok=True)
    original = b"synthetic invoice contents"
    vault = FileVault(backend, actor["firm"], key)
    vault.write(doc, "uploads", original)
    archive = tmp_path / "snapshot"
    backup(root, archive, PASSWORD)
    root.rename(tmp_path / "retained")
    restore(archive, root, PASSWORD)
    store = secure.Security(root)
    actor = store.session(store.login("worker", PASSWORD))
    assert store.csv_clients(actor) == []
    assert store.database(actor).is_file()
    assert (store.database(actor).parent / "backend/workspace.sqlite3").is_file()
    assert prepare_installation(root, key) == 1
    assert FileVault(backend, actor["firm"], key).read(doc, "uploads") == original
    with pytest.raises(VaultError):
        prepare_installation(root, os.urandom(32))
