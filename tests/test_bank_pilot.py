"""Full pilot guardrails with disposable credentials, firms and statement files."""

import csv
import hashlib
import io
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest

from app.backend.tenant_pilot import create_pilot
from app.database import db
from app.security.file_vault import MAGIC
from tests.test_bank import CSV, XML
from tests.test_bank_balances import BALANCES, same_day_latest_first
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


def test_balance_controls_are_bound_to_review_and_export(pilot):
    users, root, key = pilot
    c, reviewer = users["worker"], users["reviewer"]
    sample = c.get("/api/bank/sample?balances=true")
    assert sample.content == BALANCES
    assert (
        "synthetic_bank_balances_nov2026.csv" in sample.headers["content-disposition"]
    )
    assert users["guest"].get("/api/bank/sample?balances=true").status_code == 401
    book = save(c, XML.replace(b"P-101", b"BAL-01"))
    before = c.get("/api/documents?client_id=c1").json()
    assert post(c, book, BALANCES.replace(b"8200.00", b"8200.01")).status_code == 400
    token = post(c, book, BALANCES).json()["preview_id"]
    for alternative in [CSV, BALANCES.replace(b"13600.00", b"13600.01")]:
        assert post(c, book, alternative, token, "submit").status_code == 409
    assert c.get("/api/documents?client_id=c1").json() == before
    assert decision(reviewer, book).status_code == 200
    run = submit(c, book, BALANCES)
    assert submit(c, book, BALANCES)["reused"]
    assert not submit(c, book, CSV)["reused"]
    for report in [False, True]:
        assert read(users["other"], run, report).status_code == 404
        assert read(users["owner"], run, report, "c2").status_code == 404
    assert decision(c, run).status_code == 403
    assert read(c, run, True).status_code == 409
    assert decision(reviewer, run).status_code == 200
    evidence = read(reviewer, run).json()
    assert evidence["version"] == evidence["engine_version"] == 2
    assert evidence["balances"]["closing_difference"] == "14.60"
    export = read(c, run, True)
    assert export.status_code == 200
    entries = list(csv.DictReader(io.StringIO(export.content.decode("utf-8-sig"))))
    assert len(entries) == 10 and all(None not in row for row in entries)
    assert all(
        row["balance_check"] == "consistent" and row["engine_version"] == "2"
        for row in entries
    )
    assert entries[0]["evidence_sha256"] == evidence["fingerprint"]
    assert entries[0]["running_balance_inr"] == "-1800.00"
    for k, v in evidence["balances"].items():
        if k != "status":
            assert [
                row[k + "_inr_once"] for row in entries if row[k + "_inr_once"]
            ] == [v]
    assert sum(bool(row["running_balance_inr"]) for row in entries) == 7
    assert all(
        row["source"] == "bank" or not row["running_balance_inr"] for row in entries
    )
    with ExitStack() as stack:
        fresh = client(stack, create_pilot(root, file_key=key), "reviewer")
        assert read(fresh, run, True).content == export.content
    bank_file = Path(doc(c, run["statement_id"])["storage_path"])
    encrypted = bank_file.read_bytes()
    assert encrypted.startswith(MAGIC) and b"13739.60" not in encrypted
    try:
        bank_file.write_bytes(encrypted[:-4])
        assert read(c, run, True).status_code == 503
    finally:
        bank_file.write_bytes(encrypted)


@pytest.mark.parametrize("reason", ["books_mismatch", "incomplete"])
def test_unproven_book_balance_is_reviewable_but_cannot_be_approved(pilot, reason):
    users, _, _ = pilot
    c, reviewer = users["worker"], users["reviewer"]
    xml = XML.replace(b"P-101", reason.encode())
    if reason == "incomplete":
        xml = xml.replace(b"Office cash", b"Practice bank")
    raw = (
        BALANCES
        if reason == "incomplete"
        else BALANCES.replace(b"13600.00", b"13600.01")
    )
    book = save(c, xml)
    run = submit(c, book, raw)
    assert decision(reviewer, book).status_code == 200
    assert read(reviewer, run).json()["balances"]["status"] == reason
    for user in (reviewer, users["owner"]):
        response = decision(user, run)
        assert response.status_code == 409 and "closing balance" in response.text
    assert read(reviewer, run).json()["status"] == "PENDING_REVIEW"
    assert decision(reviewer, run, action="REQUEST_MORE_EVIDENCE").status_code == 200
    assert decision(reviewer, run).status_code == 409
    assert read(c, run, True).status_code == 409
    assert decision(reviewer, run, action="REJECT").status_code == 200
    assert read(reviewer, run).json()["status"] == "REJECTED"


def test_all_vouchers_match_but_balance_difference_still_flagged(pilot):
    users, _, _ = pilot
    c, reviewer = users["worker"], users["reviewer"]
    book = save(c, XML.replace(b"P-101", b"BAL-OPEN"))
    raw = BALANCES.splitlines(keepends=True)[0] + (
        b"A,2026-11-03,Practice bank,INR,11800,,PV-15,-1800,10000,13400,10200,13600\n"
        b"B,2026-11-04,Practice bank,INR,,17700,RV-19,15900,,,,\n"
        b"C,2026-11-05,Practice bank,INR,2500,,C-01,13400,,,,\n"
    )
    run = submit(c, book, raw)
    evidence = read(reviewer, run).json()
    assert evidence["exceptions"] == 0
    assert evidence["balances"]["closing_difference"] == "-200.00"
    queue = reviewer.get("/api/reviews?client_id=c1").json()["reviews"]
    summary = next(row["evidence"] for row in queue if row["id"] == run["review_id"])
    assert "Investigate the opening and closing balance differences" in summary
    first_line = summary.splitlines()[0]
    assert "13400" not in first_line and "13600" not in first_line


def test_version_change_blocks_previously_saved_evidence(pilot):
    users, root, _ = pilot
    c, reviewer = users["worker"], users["reviewer"]
    book = save(c, XML.replace(b"P-101", b"BAL-VERSION"))
    run = submit(c, book, BALANCES)
    assert decision(reviewer, book).status_code == 200
    assert decision(reviewer, run).status_code == 200
    # Simulate a damaged version field in the disposable firm's workspace.
    with ExitStack() as stack:
        for path in root.rglob("workspace.sqlite3"):
            conn = stack.enter_context(closing(sqlite3.connect(path)))
            if conn.execute(
                "SELECT 1 FROM bank_runs WHERE review_id=?", (run["review_id"],)
            ).fetchone():
                break
        else:
            pytest.fail("Bank review missing")

        def version(v):
            with conn:
                conn.execute(
                    "UPDATE bank_runs SET engine_version=? WHERE review_id=?",
                    (v, run["review_id"]),
                )

        try:
            for v in (1, 999):
                version(v)
                assert read(c, run).status_code == 409
                assert read(reviewer, run, True).status_code == 409
        finally:
            version(2)
        assert read(reviewer, run, True).status_code == 200


def test_latest_first_day_preserves_review_integrity_and_export_rows(pilot):
    users, _, _ = pilot
    worker, reviewer = users["worker"], users["reviewer"]
    book = save(worker, XML.replace(b"P-101", b"REVERSE-DAY"))
    assert decision(reviewer, book).status_code == 200
    raw = same_day_latest_first()
    preview = post(worker, book, raw).json()
    assert preview["balances"]["status"] == "consistent"
    assert post(worker, book, raw.replace(b",20.00,", b",20.01,")).status_code == 400
    different = raw.replace(b"MIDDLE", b"NEW-ID")
    assert (
        post(worker, book, different, preview["preview_id"], "submit").status_code
        == 409
    )
    run = submit(worker, book, raw)
    assert read(worker, run, True).status_code == 409
    assert decision(reviewer, run).status_code == 200
    exported = read(worker, run, True)
    assert exported.status_code == 200
    rows = list(csv.DictReader(io.StringIO(exported.content.decode("utf-8-sig"))))
    assert {r["statement_sha256"] for r in rows} == {hashlib.sha256(raw).hexdigest()}
    assert {
        r["reference"]: (r["source_row"], r["running_balance_inr"])
        for r in rows
        if r["source"] == "bank"
    } == {"'FIRST": ("4", "10.00"), "'MIDDLE": ("3", "20.00"), "'LAST": ("2", "5.00")}
