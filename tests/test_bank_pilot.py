"""Full pilot guardrails with disposable credentials, firms and statement files."""

import csv
import hashlib
import io
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest

from app.backend.tenant_pilot import create_pilot
from app.database import db
from app.security.file_vault import MAGIC
from tests.test_bank import CSV, XML
from tests.test_tally_pilot import PASSWORD, client, save


@pytest.fixture(scope="module")
def pilot(tmp_path_factory):
    root = tmp_path_factory.mktemp("bank")
    key = os.urandom(32)
    app = create_pilot(root, file_key=key)
    with ExitStack() as stack:
        users = {}
        for firm, user, role in [
            ("A", "owner", "admin"),
            ("A", "worker", "staff"),
            ("A", "reviewer", "reviewer"),
            ("B", "other", "admin"),
        ]:
            app.state.security.provision(firm, user, role, PASSWORD)
            users[user] = client(stack, app, user)
        users["guest"] = client(stack, app, None)
        for name in ("worker", "reviewer"):
            assert (
                users["owner"]
                .post(
                    "/api/security/assignments?client_id=c1",
                    json={"username": name, "grant": True},
                )
                .status_code
                == 200
            )
        yield users, root, key


def post(c, book, raw=CSV, token=None, action="preview", params=None, **headers):
    h = {"Content-Type": "text/csv", **headers}
    if token is not None:
        h["X-CA360-Preview"] = token
    return c.post(
        "/api/bank/" + action,
        params=params
        if params is not None
        else {"client_id": "c1", "daybook_id": book["document_id"]},
        content=raw,
        headers=h,
    )


def submit(c, book, raw=CSV):
    p = post(c, book, raw)
    assert p.status_code == 200, p.text[:120]
    r = post(c, book, raw, p.json()["preview_id"], "submit")
    assert r.status_code == 200, r.text[:120]
    return r.json()


def read(c, run, report=False, cid="c1"):
    return c.get(
        "/api/bank/runs/" + run["review_id"] + ("/report" if report else ""),
        params={"client_id": cid},
    )


def decision(c, run, **changes):
    return c.post(
        "/api/reviews/" + run["review_id"] + "/decision",
        json={
            "action": "APPROVE_DRAFT",
            "comment": "Checked all exceptions.",
            **changes,
        },
    )


def doc(c, doc_id):
    return c.get("/api/documents/" + doc_id).json()["document"]


def test_access_preview_and_confirmation(pilot):
    users, _, _ = pilot
    c = users["worker"]
    book = save(c, XML)
    before = c.get("/api/documents?client_id=c1").json()
    assert post(users["guest"], book).status_code == 401
    assert post(users["reviewer"], book).status_code == 403
    assert post(users["reviewer"], book, action="submit").status_code == 403
    assert post(users["other"], book).status_code == 404
    assert post(c, book, Origin="https://example.invalid").status_code == 403
    assert post(c, book, **{"X-CA360-Session": "bad"}).status_code == 409
    assert post(c, book, **{"Content-Type": "application/xml"}).status_code == 415
    assert post(c, book, **{"Content-Encoding": "gzip"}).status_code == 415
    assert post(c, book, b"x" * 2097153).status_code == 413
    assert post(c, book, b"bad,data").status_code == 400
    assert post(c, book, CSV.replace(b"2026-11", b"2026-10")).status_code == 400
    q = {"client_id": "c1", "daybook_id": book["document_id"]}
    assert post(c, book, params={**q, "tenant": "B"}).status_code == 400
    assert post(c, book, params=[*q.items(), ("client_id", "c2")]).status_code == 400
    for who in ("owner", "worker"):
        assert (
            post(users[who], book, params={**q, "client_id": "c2"}).status_code == 404
        )
    assert c.get("/api/bank/sample").content == CSV
    p = post(c, book)
    assert p.headers["cache-control"] == "no-store"
    token = p.json()["preview_id"]
    assert post(c, book, action="submit").status_code == 409
    assert post(users["owner"], book, CSV, token, "submit").status_code == 409
    assert (
        post(c, book, CSV.replace(b"35.40", b"35.41"), token, "submit").status_code
        == 409
    )
    assert c.get("/api/documents?client_id=c1").json() == before
    other = save(c, XML.replace(b"P-101", b"DIFFERENT"))
    assert post(c, other, CSV, token, "submit").status_code == 409


def test_independent_decisions_export_and_restart(pilot):
    users, root, key = pilot
    c, reviewer = users["worker"], users["reviewer"]
    book = save(c, XML.replace(b"P-101", b"REVIEW-01"))
    raw = CSV.replace(b"DEMO-005", b"PRIVATE-ROW-05")
    run = submit(c, book, raw)
    assert not run["reused"]
    assert submit(c, book, raw) == {**run, "reused": True}
    statement = doc(c, run["statement_id"])
    stored = Path(statement["storage_path"]).read_bytes()
    assert stored.startswith(MAGIC) and b"PRIVATE-ROW-05" not in stored
    assert c.get("/api/documents/" + run["statement_id"] + "/download").content == raw
    assert (
        users["owner"].delete("/api/documents/" + run["statement_id"]).status_code
        == 409
    )
    for report in (False, True):
        assert read(users["guest"], run, report).status_code == 401
        assert read(users["other"], run, report).status_code == 404
        assert read(users["owner"], run, report, "c2").status_code == 404
    assert read(c, run, True).status_code == 409
    assert decision(users["other"], run).status_code == 404
    assert decision(c, run).status_code == 403
    assert decision(reviewer, run).status_code == 409
    assert decision(reviewer, book).status_code == 200
    assert decision(reviewer, run, comment=" ").status_code == 400
    assert decision(reviewer, run, edited_draft="new conclusion").status_code == 400
    assert decision(reviewer, run, action="REQUEST_MORE_EVIDENCE").status_code == 200
    assert read(c, run, True).status_code == 409
    assert decision(reviewer, run, comment="=demo,reviewed").status_code == 200
    assert decision(reviewer, run).status_code == 400
    assert submit(c, book, raw)["reused"]
    r = read(reviewer, run)
    assert r.json()["status"] == "APPROVED" and r.json()["exceptions"] == 4
    assert r.json()["preparer"] == "worker" and "preview_id" not in r.json()
    exported = read(c, run, True)
    assert (
        exported.status_code == 200
        and "attachment" in exported.headers["content-disposition"]
    )
    records = list(csv.DictReader(io.StringIO(exported.content.decode("utf-8-sig"))))
    assert len(records) == 10
    assert all(
        x["decision"] == "APPROVED" and x["approved_by"] == "'reviewer" for x in records
    )
    first = records[0]
    assert first["review_note_once"].startswith("'=")
    assert first["statement_sha256"] == hashlib.sha256(raw).hexdigest()
    assert (
        first["daybook_sha256"]
        == hashlib.sha256(XML.replace(b"P-101", b"REVIEW-01")).hexdigest()
    )
    assert first["daybook_review_id"] == book["review_id"]
    assert first["evidence_sha256"] == r.json()["fingerprint"]
    assert first["exception_cases"] == "4" and first["unvalued_vouchers"] == "0"
    assert first["bank_net_inr_once"] == "3614.60"
    assert first["known_books_net_inr_once"] == "3400.00"
    assert first["bank_less_books_inr_once"] == "214.60"
    for row in records[1:]:
        assert not row["review_note_once"] and not row["bank_less_books_inr_once"]
    assert sum(Decimal(x["case_difference_inr_once"] or 0) for x in records) == Decimal(
        "214.60"
    )
    audit = users["owner"].get("/api/security/audit").text
    assert "/api/bank/" in audit and "PRIVATE-ROW-05" not in audit
    assert not any(b"PRIVATE-ROW-05" in p.read_bytes() for p in root.rglob("*.sqlite3"))
    with ExitStack() as stack:
        fresh = client(stack, create_pilot(root, file_key=key), "reviewer")
        assert read(fresh, run, True).content == exported.content


def test_admin_must_be_independent_of_both_sources(pilot):
    users, _, _ = pilot
    owner, c, reviewer = users["owner"], users["worker"], users["reviewer"]
    book = save(owner, XML.replace(b"P-101", b"IMPORTER-01"))
    assert decision(reviewer, book).status_code == 200
    run = submit(c, book)
    assert decision(owner, run).status_code == 403
    other = submit(owner, book, CSV.replace(b"35.40", b"35.42"))
    assert decision(owner, other).status_code == 403
    assert decision(reviewer, run).status_code == 200


def test_concurrent_submit_and_different_book(pilot):
    users, _, _ = pilot
    c = users["worker"]
    book = save(c, XML.replace(b"P-101", b"PARALLEL"))
    raw = CSV.replace(b"DEMO-001", b"CONCURRENT")
    token = post(c, book, raw).json()["preview_id"]
    with ThreadPoolExecutor(max_workers=3) as pool:
        replies = list(
            pool.map(lambda _: post(c, book, raw, token, "submit"), range(3))
        )
    assert all(r.status_code == 200 for r in replies)
    assert len({r.json()["review_id"] for r in replies}) == 1
    assert sum(not r.json()["reused"] for r in replies) == 1
    second = save(c, XML.replace(b"P-101", b"PARALLEL-2"))
    run = submit(c, second, raw)
    assert run["statement_id"] == replies[0].json()["statement_id"]
    assert run["review_id"] != replies[0].json()["review_id"]


def test_rollback_on_audit_failure(pilot):
    users, root, _ = pilot
    c = users["worker"]
    book = save(c, XML.replace(b"P-101", b"ROLLBACK"))
    raw = CSV.replace(b"DEMO-001", b"ROLLBACK")
    token = post(c, book, raw).json()["preview_id"]
    before = set(root.rglob("*.csv"))
    reviews = c.get("/api/reviews?client_id=c1").json()
    with patch.object(db, "add_audit_log", side_effect=OSError("test")):
        assert post(c, book, raw, token, "submit").status_code == 503
    assert set(root.rglob("*.csv")) == before
    assert c.get("/api/reviews?client_id=c1").json() == reviews


@pytest.mark.parametrize("target", ["bank", "tally"])
def test_both_originals_rechecked(pilot, target):
    users, _, _ = pilot
    c, reviewer = users["worker"], users["reviewer"]
    book = save(c, XML.replace(b"P-101", b"DAMAGED-" + target.encode()))
    assert decision(reviewer, book).status_code == 200
    run = submit(c, book, CSV.replace(b"DEMO-001", b"DAMAGED-" + target.encode()))
    path = Path(
        doc(c, run["statement_id"] if target == "bank" else book["document_id"])[
            "storage_path"
        ]
    )
    original = path.read_bytes()
    try:
        path.write_bytes(original[:-2])
        assert read(reviewer, run).status_code == 503
        assert decision(reviewer, run).status_code == 503
        path.write_bytes(original)
        assert decision(reviewer, run).status_code == 200
        path.write_bytes(original[:-2])
        assert read(reviewer, run, True).status_code == 503
    finally:
        path.write_bytes(original)


def test_rejection_blocks_export(pilot):
    users, _, _ = pilot
    c, reviewer = users["worker"], users["reviewer"]
    book = save(c, XML.replace(b"P-101", b"REJECT"))
    run = submit(c, book)
    assert decision(reviewer, book, action="REJECT").status_code == 200
    assert post(c, book).status_code == 409
    assert decision(reviewer, run).status_code == 409
    assert decision(reviewer, run, action="REJECT").status_code == 200
    assert read(reviewer, run, True).status_code == 409


def test_report_does_not_show_incomplete_ledger_as_reconciled(pilot):
    users, _, _ = pilot
    c, reviewer = users["worker"], users["reviewer"]
    book = save(c, XML.replace(b"Office cash", b"Practice bank"))
    run = submit(c, book)
    assert decision(reviewer, book).status_code == 200
    assert (
        decision(
            reviewer, run, comment="Three postings still need evidence."
        ).status_code
        == 200
    )
    exported = read(c, run, True)
    assert exported.status_code == 200
    rows = list(csv.DictReader(io.StringIO(exported.content.decode("utf-8-sig"))))
    assert rows[0]["unvalued_vouchers"] == "3"
    assert all(not r["bank_less_books_inr_once"] for r in rows)
    unknown = [r for r in rows if r["status"] == "book_review"]
    assert all(not r["case_difference_inr_once"] for r in unknown)
    assert [r["signed_amount_inr"] for r in unknown if r["source"] == "books"] == [
        "",
        "",
        "",
    ]
    assert [r["signed_amount_inr"] for r in unknown if r["source"] == "bank"] == [
        "-2000.00"
    ]
