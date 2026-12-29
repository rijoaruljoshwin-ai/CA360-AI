"""Mapped CSV review, vault, tenancy and export using disposable credentials."""

import csv
import hashlib
import io
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import pytest

from app.accounting import statement_import as adapter
from app.backend.tenant_pilot import create_pilot
from app.database import db
from app.security.file_vault import MAGIC
from tests import test_bank_pilot as support
from tests.test_bank import XML
from tests.test_bank_periods import MONTHS
from tests.test_bank_periods_pilot import month, preview
from tests.test_bank_pilot import client, decision, doc, read, save
from tests.test_statement_import import BASIC, ORIGINAL, settings

workspace = support.pilot


@pytest.fixture(scope="module")
def daybook(workspace):
    users, _, _ = workspace
    book = save(users["owner"], XML)
    assert decision(users["reviewer"], book).status_code == 200
    return book


def post(
    c,
    book,
    raw=ORIGINAL,
    opts=None,
    *,
    action="preview",
    token=None,
    cid="c1",
    body=None,
    **headers,
):
    if body is None:
        body = (
            raw
            if action == "columns"
            else adapter.encode_options(settings(raw) if opts is None else opts)
            + b"\n"
            + raw
        )
    h = {
        "Content-Type": "text/csv" if action == "columns" else adapter.MEDIA,
        **headers,
    }
    if token is not None:
        h["X-CA360-Preview"] = token
    return c.post(
        "/api/bank/" + action,
        params={"client_id": cid, "daybook_id": book["document_id"]},
        headers=h,
        content=body,
    )


@pytest.mark.parametrize("action", ["columns", "preview", "submit"])
def test_access_and_session(workspace, daybook, action):
    users, _, _ = workspace
    c = users["worker"]
    # Supply a real preview token for submit so permission checks also
    # run past the missing-confirmation guard.
    token = post(c, daybook).json()["preview_id"] if action == "submit" else None
    for name, status in (("guest", 401), ("reviewer", 403), ("other", 404)):
        assert (
            post(users[name], daybook, action=action, token=token).status_code == status
        )
    for user in [c, users["owner"]]:
        assert (
            post(user, daybook, cid="c2", action=action, token=token).status_code == 404
        )
    assert (
        post(c, daybook, action=action, Origin="https://example.invalid").status_code
        == 403
    )
    assert (
        post(c, daybook, action=action, **{"X-CA360-Session": "stale"}).status_code
        == 409
    )
    assert (
        post(c, daybook, action=action, **{"Content-Encoding": "gzip"}).status_code
        == 415
    )


def test_read_columns_and_preview_are_read_only(workspace, daybook):
    users, _, _ = workspace
    c = users["worker"]
    paths = ["/api/documents?client_id=c1", "/api/reviews?client_id=c1"]
    before = [c.get(path).json() for path in paths]
    raw = c.get("/api/bank/sample?mapped=true")
    assert raw.content == ORIGINAL
    assert users["reviewer"].get("/api/bank/sample?mapped=true").status_code == 403
    info = post(c, daybook, action="columns")
    assert info.status_code == 200 and info.headers["cache-control"] == "no-store"
    assert info.json()["suggestions"]["debit"] == 3
    assert "Practice bank" in info.json()["ledgers"]
    result = post(c, daybook)
    assert (
        result.status_code == 200
        and result.json()["balances"]["closing_difference"] == "14.60"
    )
    for response in [info, result]:
        assert "Synthetic fee" not in response.text
    assert [c.get(path).json() for path in paths] == before


@pytest.mark.parametrize(
    "body,code",
    [
        (b"{}", 400),
        (b"{}\n", 400),
        (b"{bad}\nA", 400),
        (b"[]\nA", 400),
        (b"A" * 4097 + b"\na", 400),
        (b"{}\n" + b"X" * (2 * 1024 * 1024 + 1), 413),
    ],
    ids=["missing", "empty", "invalid", "array", "metadata-limit", "csv-limit"],
)
def test_payload_limits(workspace, daybook, body, code):
    users, _, _ = workspace
    assert post(users["worker"], daybook, body=body).status_code == code


def test_token_covers_session_settings_and_original(workspace, daybook):
    users, _, _ = workspace
    c = users["worker"]
    token = post(c, daybook).json()["preview_id"]
    assert post(c, daybook, action="submit").status_code == 409
    opts = settings()
    del opts["columns"]["voucher_refs"]
    assert post(c, daybook, opts=opts, token=token, action="submit").status_code == 409
    assert (
        post(users["owner"], daybook, token=token, action="submit").status_code == 409
    )
    new = ORIGINAL.replace(b"Synthetic fee", b"Different fee")
    assert (
        post(c, daybook, new, settings(), token=token, action="submit").status_code
        == 400
    )
    assert post(c, daybook, new, token=token, action="submit").status_code == 409
    assert post(c, daybook, action="submit").status_code == 409


def test_immutable_encrypted_mapping_replay_review_and_export(workspace, daybook):
    users, root, key = workspace
    c, reviewer = users["worker"], users["reviewer"]
    p = post(c, daybook).json()

    def submit(_):
        return post(c, daybook, action="submit", token=p["preview_id"])

    with ThreadPoolExecutor(max_workers=3) as pool:
        replies = list(pool.map(submit, range(3)))
    assert all(r.status_code == 200 for r in replies)
    assert len({r.json()["review_id"] for r in replies}) == 1
    assert sum(not r.json()["reused"] for r in replies) == 1
    run = replies[0].json()
    opts = settings()
    del opts["columns"]["voucher_refs"]
    other_token = post(c, daybook, opts=opts).json()["preview_id"]
    assert (
        post(c, daybook, opts=opts, token=other_token, action="submit").status_code
        == 409
    )
    for user in (c, users["owner"]):
        assert decision(user, run).status_code == 403
    assert read(users["other"], run).status_code == 404
    assert read(c, run, True).status_code == 409
    saved = read(reviewer, run).json()
    assert saved["statement_import"] == p["statement_import"]
    assert saved["fingerprint"] == p["fingerprint"]
    original = Path(doc(c, run["statement_id"])["storage_path"])
    mapping = next(root.rglob(run["review_id"] + "_statement-mapping.json"))
    assert (
        c.get("/api/documents/" + run["statement_id"] + "/download").content == ORIGINAL
    )
    for path in [original, mapping]:
        intact = path.read_bytes()
        assert (
            intact.startswith(MAGIC)
            and b"Practice bank" not in intact
            and b"Synthetic fee" not in intact
        )
        try:
            path.write_bytes(intact[:-1])
            assert read(c, run).status_code == 503
            assert decision(reviewer, run).status_code == 503
            assert submit(None).status_code == 503
        finally:
            path.write_bytes(intact)
    assert decision(reviewer, run).status_code == 200
    exported = read(c, run, True)
    assert exported.status_code == 200
    assert read(users["other"], run, True).status_code == 404
    rows = list(csv.DictReader(io.StringIO(exported.content.decode("utf-8-sig"))))
    assert len(rows) == 10 and all(None not in r for r in rows)
    assert [r["mapping_sha256_once"] for r in rows if r["mapping_sha256_once"]] == [
        p["statement_import"]["mapping_sha256"]
    ]
    assert (
        json.loads(rows[0]["column_mapping_once"][1:])
        == p["statement_import"]["columns"]
    )
    assert {r["statement_sha256"] for r in rows} == {
        hashlib.sha256(ORIGINAL).hexdigest()
    }
    assert "Synthetic fee" not in exported.text
    assert "Practice bank" not in users["owner"].get("/api/security/audit").text
    with ExitStack() as stack:
        fresh = client(stack, create_pilot(root, file_key=key), "reviewer")
        assert read(fresh, run, True).content == exported.content
    december = month(users, *MONTHS[1])
    assert preview(c, [run, december])["continuity"]
    intact = mapping.read_bytes()
    try:
        mapping.unlink()
        assert read(c, run, True).status_code == 503
        assert (
            c.post(
                "/api/bank/periods/preview",
                json={
                    "client_id": "c1",
                    "review_ids": [run["review_id"], december["review_id"]],
                },
            ).status_code
            == 503
        )
    finally:
        mapping.write_bytes(intact)


def test_failed_audit_leaves_neither_file(workspace, daybook):
    users, root, _ = workspace
    c = users["worker"]
    token = post(c, daybook, BASIC).json()["preview_id"]
    before = set(root.rglob("*.csv")) | set(root.rglob("*_statement-mapping.json"))
    docs = c.get("/api/documents?client_id=c1").json()
    with patch.object(db, "add_audit_log", side_effect=OSError("practice")):
        assert post(c, daybook, BASIC, token=token, action="submit").status_code == 503
    assert (
        set(root.rglob("*.csv")) | set(root.rglob("*_statement-mapping.json")) == before
    )
    assert c.get("/api/documents?client_id=c1").json() == docs


def test_mapped_movement_only_report(workspace, daybook):
    users, _, _ = workspace
    c = users["worker"]
    token = post(c, daybook, BASIC).json()["preview_id"]
    run = post(c, daybook, BASIC, token=token, action="submit").json()
    assert decision(users["reviewer"], run).status_code == 200
    response = read(c, run, True)
    rows = list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))
    assert (
        rows[0]["mapping_version_once"] == "1" and "running_balance_inr" not in rows[0]
    )
    assert all(None not in row for row in rows)
    assert any(r["reference"] == "'000021" and r["status"] == "candidate" for r in rows)
