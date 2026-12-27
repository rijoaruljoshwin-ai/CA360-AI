"""Multi-month review checks against encrypted synthetic source files."""

import csv
import io
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import pytest

from app.backend.tenant_pilot import create_pilot
from app.database import db
from tests import test_bank_pilot as support
from tests.test_bank_periods import MONTHS, fixture_files
from tests.test_bank_pilot import client, decision, doc, submit
from tests.test_tally_pilot import upload

bank_workspace = support.pilot
BASE = "/api/bank/periods"


def month(users, label, period, *, csv_filter=None, xml_filter=None, approved=True):
    xml, raw = fixture_files(label)
    if xml_filter:
        xml = xml_filter(xml)
    if csv_filter:
        raw = csv_filter(raw)
    c = users["owner"]
    query = {"client_id": "c1", "period": period}
    preview = upload(c, raw=xml, query=query)
    assert preview.status_code == 200
    saved = upload(c, "import", xml, preview.json()["preview_id"], query)
    assert saved.status_code == 200
    book = saved.json()
    if not book["reused"]:
        assert decision(users["reviewer"], book).status_code == 200
    run = submit(users["worker"], book, raw)
    if approved and not run["reused"]:
        assert decision(users["reviewer"], run).status_code == 200
    return {**run, "daybook_id": book["document_id"]}


@pytest.fixture(scope="module")
def sources(bank_workspace):
    users, _, _ = bank_workspace
    return [month(users, *pair) for pair in MONTHS]


def selection(runs):
    return {"client_id": "c1", "review_ids": [r["review_id"] for r in runs]}


def preview(c, runs):
    response = c.post(BASE + "/preview", json=selection(runs))
    assert response.status_code == 200, response.text[:90]
    return response.json()


def register(c, runs):
    return {**selection(runs), "preview_id": preview(c, runs)["preview_id"]}


def read(c, r, export=False, cid="c1"):
    return c.get(
        BASE + "/" + r["review_id"] + ("/report" if export else ""),
        params={"client_id": cid},
    )


def test_authenticated_scoped_bounded_input(bank_workspace, sources):
    users, _, _ = bank_workspace
    c = users["worker"]
    q = selection(sources)
    route = BASE + "/preview"
    for user, status in [("guest", 401), ("other", 404), ("reviewer", 403)]:
        assert users[user].post(route, json=q).status_code == status
    assert (
        c.post(route, json=q, headers={"Origin": "https://example.invalid"}).status_code
        == 403
    )
    assert (
        c.post(route, json=q, headers={"X-CA360-Session": "invalid"}).status_code == 409
    )
    assert c.post(route, json={**q, "client_id": "c2"}).status_code == 404
    assert users["owner"].post(route, json={**q, "client_id": "c2"}).status_code == 404
    assert c.post(route, json={**q, "firm": "B"}).status_code == 400
    assert c.post(route + "?client_id=c2", json=q).status_code == 400
    assert c.post(route, json={**q, "extra": "x" * 2048}).status_code == 413
    assert c.post(route, json=selection([sources[0], sources[0]])).status_code == 400
    assert c.post(route, json=selection(sources[::-1])).status_code == 409
    assert c.post(route, json=selection(sources[::2])).status_code == 409
    p = c.post(route, json=q)
    assert p.headers["cache-control"] == "no-store"
    assert p.json()["counts"] == {"candidate": 2, "partial": 1, "open": 1}
    assert c.post(BASE + "/submit", json=q).status_code == 400
    payload = register(c, sources)
    assert users["owner"].post(BASE + "/submit", json=payload).status_code == 409
    assert (
        c.post(BASE + "/submit", json={**payload, **selection(sources[1:])}).status_code
        == 409
    )


def test_concurrent_submission_independent_approval_and_export(bank_workspace, sources):
    users, root, key = bank_workspace
    c, reviewer = users["worker"], users["reviewer"]
    request = register(c, sources)
    with ThreadPoolExecutor(max_workers=3) as pool:
        answers = list(
            pool.map(lambda _: c.post(BASE + "/submit", json=request), range(3))
        )
    assert all(r.status_code == 200 for r in answers)
    assert len({r.json()["review_id"] for r in answers}) == 1
    assert sum(not r.json()["reused"] for r in answers) == 1
    run = answers[0].json()
    for export in (True, False):
        assert read(users["guest"], run, export).status_code == 401
        assert read(users["other"], run, export).status_code == 404
        assert read(users["owner"], run, export, cid="c2").status_code == 404
    assert decision(users["owner"], run).status_code == 403
    assert decision(c, run).status_code == 403
    assert decision(reviewer, run, comment="  ").status_code == 400
    assert decision(reviewer, run, edited_draft="overwrite").status_code == 400
    assert decision(reviewer, run, action="REQUEST_MORE_EVIDENCE").status_code == 200
    assert read(c, run, True).status_code == 409
    assert decision(reviewer, run, comment="=practice, checked").status_code == 200
    assert decision(reviewer, run).status_code == 400
    saved = read(c, run).json()
    assert saved["fingerprint"] == preview(c, sources)["fingerprint"]
    assert "preview_id" not in saved and saved["status"] == "APPROVED"
    assert c.post(BASE + "/submit", json=request).json()["reused"]
    report = read(c, run, True)
    assert (
        report.status_code == 200
        and "attachment" in report.headers["content-disposition"]
    )
    lines = list(csv.DictReader(io.StringIO(report.content.decode("utf-8-sig"))))
    assert len([r for r in lines if r["record"] == "month"]) == 3
    assert len([r for r in lines if r["record"] == "book"]) == 4
    assert len([r for r in lines if r["record"] == "later"]) == 3
    assert [r["note_once"] for r in lines if r["note_once"]] == ["'=practice, checked"]
    assert [r["cheque"] for r in lines if r["cheque"]] == ["'000321", "'000322"]
    assert all(r["fingerprint"] == saved["fingerprint"] for r in lines)
    assert [
        r["closing_difference_once"] for r in lines if r["closing_difference_once"]
    ] == ["14.60"]
    assert [
        r["opening_difference_once"] for r in lines if r["opening_difference_once"]
    ] == ["-200.00"]
    assert sum(bool(r["age_band"]) for r in lines) == 4
    assert "000321" not in users["owner"].get("/api/security/audit").text
    with ExitStack() as stack:
        fresh = client(stack, create_pilot(root, file_key=key), "reviewer")
        assert read(fresh, run, True).content == report.content


def test_gap_remains_visible_and_blocks_approval(bank_workspace, sources):
    users, _, _ = bank_workspace
    c, reviewer = users["worker"], users["reviewer"]
    changed = month(
        users,
        *MONTHS[2],
        csv_filter=lambda b: b.replace(b"8200.00,7850.00", b"8200.01,7850.01"),
    )
    request = register(c, [sources[1], changed])
    run = c.post(BASE + "/submit", json=request).json()
    report = read(reviewer, run).json()
    assert not report["continuity"] and report["months"][-1]["books_gap"] == "0.01"
    assert decision(reviewer, run).status_code == 409
    assert read(reviewer, run, True).status_code == 409
    assert decision(reviewer, run, action="REJECT").status_code == 200


def test_movements_only_and_pending_reports_not_eligible(bank_workspace, sources):
    users, _, _ = bank_workspace
    c = users["worker"]
    pending = month(
        users,
        *MONTHS[2],
        approved=False,
        csv_filter=lambda b: b.replace(b"JAN-01", b"OTHER"),
    )
    legacy = month(
        users,
        *MONTHS[0],
        csv_filter=lambda b: (
            b"\n".join(b",".join(row.split(b",")[:7]) for row in b.splitlines()) + b"\n"
        ),
    )
    for selected in [[sources[1], pending], [legacy, sources[1]]]:
        assert c.post(BASE + "/preview", json=selection(selected)).status_code == 409


def test_audit_rollback_and_source_integrity(bank_workspace, sources):
    users, _, _ = bank_workspace
    c, reviewer = users["worker"], users["reviewer"]
    request = register(c, sources[1:])
    before = c.get("/api/reviews?client_id=c1").json()
    with patch.object(db, "add_audit_log", side_effect=OSError("test")):
        assert c.post(BASE + "/submit", json=request).status_code == 503
    assert c.get("/api/reviews?client_id=c1").json() == before
    run = c.post(BASE + "/submit", json=request).json()
    assert not run["reused"]
    paths = [
        Path(doc(c, s[k])["storage_path"])
        for s in sources[1:]
        for k in ("statement_id", "daybook_id")
    ]
    for path in paths:
        raw = path.read_bytes()
        try:
            path.write_bytes(raw[:-2])
            assert read(c, run).status_code == 503
            assert decision(reviewer, run).status_code == 503
        finally:
            path.write_bytes(raw)
    assert decision(reviewer, run).status_code == 200
    for path in paths:
        raw = path.read_bytes()
        try:
            path.write_bytes(raw[:-2])
            assert read(c, run, True).status_code == 503
        finally:
            path.write_bytes(raw)


def test_sample_access_is_limited_to_practice_files(bank_workspace):
    users, _, _ = bank_workspace
    for label, period in MONTHS[1:]:
        for kind, raw in zip(("book", "bank"), fixture_files(label), strict=True):
            route = f"{BASE}/sample/{period}/{kind}"
            assert users["worker"].get(route).content == raw
            assert users["guest"].get(route).status_code == 401
            assert users["reviewer"].get(route).status_code == 403
    assert users["worker"].get(BASE + "/sample/other/book").status_code == 404
    assert users["worker"].get(BASE + "/sample/2027-01/other").status_code == 404


def test_pending_comparison_remains_bound_to_the_versioned_evidence(
    bank_workspace, sources
):
    users, _, _ = bank_workspace
    c, reviewer = users["worker"], users["reviewer"]
    run = c.post(BASE + "/submit", json=register(c, sources[:2])).json()
    assert not run["reused"]
    with patch("app.accounting.bank_periods.VERSION", 99):
        assert read(c, run).status_code == 409
        assert decision(reviewer, run).status_code == 409
    assert decision(reviewer, run).status_code == 200
    with patch("app.accounting.bank_periods.VERSION", 99):
        assert read(reviewer, run, True).status_code == 409
    assert read(c, run, True).status_code == 200


def test_incomplete_cheque_is_visible_through_review_and_export(
    bank_workspace, sources
):
    users, _, _ = bank_workspace
    worker, reviewer = users["worker"], users["reviewer"]
    december = month(
        users,
        *MONTHS[1],
        xml_filter=lambda b: b.replace(
            b"<INSTRUMENTNUMBER>000321</INSTRUMENTNUMBER>", b""
        ),
    )
    selected = [december, sources[2]]
    request = register(worker, selected)
    result = worker.post(BASE + "/submit", json=request)
    assert result.status_code == 200
    run = result.json()
    queue = reviewer.get("/api/reviews?client_id=c1").json()["reviews"]
    summary = next(r["evidence"] for r in queue if r["id"] == run["review_id"])
    assert "Incomplete cheque details" in summary
    evidence = read(reviewer, run).json()
    target = next(item for item in evidence["items"] if item["voucher"] == "CH-101")
    assert target["instrument_check"] == "incomplete"
    assert target["cheque"] is target["candidate_balance"] is None
    assert target["later"][0]["id"] == "JAN-01"
    assert evidence["cheque_count"] == 1 and "candidate" not in evidence["counts"]
    assert read(worker, run, True).status_code == 409
    assert (
        decision(
            reviewer, run, comment="Keep open pending the original cheque."
        ).status_code
        == 200
    )
    result = read(worker, run, True)
    assert result.status_code == 200
    rows = list(csv.DictReader(io.StringIO(result.content.decode("utf-8-sig"))))
    book = next(r for r in rows if r["record"] == "book" and r["voucher"] == "'CH-101")
    assert book["status"] == "ambiguous" and "incomplete" in book["reason"]
    assert book["original_outstanding_inr"] == "-6200.00"
    assert (
        book["candidate_balance_inr"] == book["cheque"] == book["instrument_date"] == ""
    )
    assert any(
        r["record"] == "later"
        and r["item"] == book["item"]
        and r["transaction"] == "'JAN-01"
        for r in rows
    )
    assert read(users["other"], run, True).status_code == 404


def test_old_false_candidate_cannot_be_reused_or_exported(bank_workspace, sources):
    from app.accounting.bank_periods import cheque_evidence

    users, _, _ = bank_workspace
    worker, reviewer = users["worker"], users["reviewer"]
    december = month(
        users,
        *MONTHS[1],
        xml_filter=lambda b: b.replace(
            b"20261230</INSTRUMENTDATE>", b"invalid</INSTRUMENTDATE>"
        ),
    )
    pair = [december, sources[2]]

    def old_parser(raw, ledger):
        return {
            k: v
            for k, v in cheque_evidence(raw, ledger).items()
            if not v.get("incomplete")
        }

    # Simulate an approved report made before the parser distinguished
    # declarations from complete instruments. Keep both original files intact.
    with patch("app.accounting.bank_periods.cheque_evidence", old_parser):
        old = register(worker, pair)
        run = worker.post(BASE + "/submit", json=old).json()
        assert read(reviewer, run).json()["counts"]["candidate"] == 1
        assert decision(reviewer, run).status_code == 200
    assert read(worker, run).status_code == 409
    assert read(reviewer, run, True).status_code == 409
    assert worker.post(BASE + "/submit", json=old).status_code == 409
    assert worker.post(BASE + "/submit", json=register(worker, pair)).status_code == 409
    assert preview(worker, pair)["counts"]["ambiguous"] == 1
