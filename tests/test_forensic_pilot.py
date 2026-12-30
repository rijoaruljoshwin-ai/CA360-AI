"""Authenticated Day Book screening with temporary encrypted synthetic evidence."""
import csv
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import StringIO
from pathlib import Path

import pytest

from tests.test_forensic_review import repeated_batch, parts, envelope
from tests.test_tally_pilot import workspace, inspect, save, upload


def url(ref):
    return "/api/tally/documents/" + ref["document_id"] + "/forensic-report"


def query(review):
    return {"client_id": review["client_id"], "fingerprint": review["fingerprint"]}


@pytest.fixture(scope="module")
def record(workspace):
    users, _, _, _ = workspace
    raw = repeated_batch()
    preview = upload(users["clerk"], raw=raw).json()["forensics"]
    ref = save(users["clerk"], raw)
    review = inspect(users["partner"], ref).json()["forensics"]
    assert review["document_id"] == ref["document_id"]
    assert review["review_id"] == ref["review_id"]
    assert review["fingerprint"] != preview["fingerprint"]
    assert review["findings"] == preview["findings"]
    assert users["owner"].get(url(ref), params=query(preview)).status_code == 409
    assert review["daybook_sha256"] == sha256(raw).hexdigest()
    return ref, review


def test_roles_and_deterministic_overlapping_evidence(workspace, record):
    users, _, _, _ = workspace
    ref, review = record
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(
            lambda role: users[role].get(url(ref), params=query(review)),
            ("owner", "clerk", "partner"),
        ))
    assert all(r.status_code == 200 for r in results)
    assert len({r.content for r in results}) == 1
    assert "no-store" in results[0].headers["cache-control"]
    rows = list(csv.DictReader(StringIO(results[0].text)))
    assert rows[0]["source_sha256"] == review["daybook_sha256"]
    assert rows[0]["fingerprint"] == review["fingerprint"]
    assert rows[0]["document_id"] == "'" + ref["document_id"]
    assert [r["rule"] for r in rows if r["record"] == "finding"] == ["overallocated_bill"] * 2
    shares = [r for r in rows if r["role"] == "allocation"]
    assert [r["share_inr"] for r in shares] == ["11800.00"] * 2 + ["9000.00"] * 2
    assert {r["voucher_row"] for r in shares} == {"3", "4"}
    assert inspect(users["clerk"], ref).json()["forensics"] == review


def test_scope_is_checked_before_fingerprint(workspace, record):
    users, _, _, _ = workspace
    ref, review = record
    for role, client_id, status in [
        ("guest", "c1", 401), ("other", "c1", 404),
        ("clerk", "c2", 404), ("owner", "c2", 404),
    ]:
        response = users[role].get(url(ref), params=dict(query(review), client_id=client_id))
        assert response.status_code == status
        assert review["fingerprint"] not in response.text
        assert "PAY-NEW" not in response.text
    c = users["clerk"]
    assert c.get(url(ref), params=dict(query(review), fingerprint="0" * 64)).status_code == 409
    for key in ("fingerprint", "client_id", "extra"):
        params = list(query(review).items()) + [(key, "injected")]
        assert c.get(url(ref), params=params).status_code == 400


def test_different_document_and_literal_csv_numbers(workspace, record):
    users, _, _, _ = workspace
    _, review = record
    c = users["partner"]
    raw = envelope(parts("=SYNTHETIC(1)", 100), parts("+test,42", 100))
    ref = save(users["clerk"], raw)
    assert c.get(url(ref), params=query(review)).status_code == 409
    fingerprint = inspect(c, ref).json()["forensics"]
    result = c.get(url(ref), params=query(fingerprint))
    assert result.status_code == 200
    rows = list(csv.DictReader(StringIO(result.text)))
    assert [r["voucher"] for r in rows if r["record"] == "source"] == [
        "'=SYNTHETIC(1)", "'+test,42",
    ]


def test_modified_encrypted_original_blocks_export(workspace, record):
    users, _, _, _ = workspace
    ref, review = record
    c = users["owner"]
    path = Path(c.get("/api/documents/" + ref["document_id"]).json()["document"]["storage_path"])
    sealed = path.read_bytes()
    assert b"PAY-NEW" not in sealed
    try:
        path.write_bytes(sealed[:-1])
        response = c.get(url(ref), params=query(review))
        assert response.status_code == 503
        assert "PAY-NEW" not in response.text
    finally:
        path.write_bytes(sealed)
    assert c.get(url(ref), params=query(review)).status_code == 200


def test_cycle_direction_evidence_and_spreadsheet_safe_ledger(workspace):
    from tests.test_forensic_review import edge

    users, _, _, _ = workspace
    raw = envelope(edge("1", "B", "C"), edge("2", "=A", "B"), edge("3", "C", "=A"))
    ref = save(users["clerk"], raw)
    c = users["partner"]
    review = inspect(c, ref).json()["forensics"]
    response = c.get(url(ref), params=query(review))
    assert response.status_code == 200
    rows = list(csv.DictReader(StringIO(response.text)))
    assert [r["step"] for r in rows if r["record"] == "source"] == ["2", "1", "3"]
    lines = [r for r in rows if r["record"] == "ledger_line"]
    assert len(lines) == 6
    assert [(r["side"], r["raw_amount"]) for r in lines if r["ledger_name"] == "'=A"] == [
        ("Credit", "'100"), ("Debit", "'-100")]


def test_same_bytes_in_distinct_firms_cannot_reuse_saved_fingerprints(workspace, record):
    users, _, _, _ = workspace
    ref, review = record
    other = users["other"]
    second = save(other, repeated_batch())
    local = inspect(other, second).json()["forensics"]
    assert local["daybook_sha256"] == review["daybook_sha256"]
    assert second["document_id"] != ref["document_id"]
    assert local["fingerprint"] != review["fingerprint"]
    assert other.get(url(second), params=query(review)).status_code == 409
    assert users["clerk"].get(url(ref), params=query(local)).status_code == 409
    assert other.get(url(second), params=query(local)).status_code == 200


def test_export_requires_audit_and_keeps_source_details_out_of_security_log(workspace, record):
    from unittest.mock import patch
    from app.database import db

    users, _, _, _ = workspace
    ref, review = record
    reviewer = users["partner"]
    with patch.object(db, "add_audit_log", side_effect=OSError("synthetic failure")):
        result = reviewer.get(url(ref), params=query(review))
        assert result.status_code == 503
        assert "PAY-NEW" not in result.text and "synthetic failure" not in result.text
    assert reviewer.get(url(ref), params=query(review)).status_code == 200
    audit = users["owner"].get("/api/security/audit")
    assert audit.status_code == 200 and "forensic-report" in audit.text
    for marker in ("PAY-NEW", "INV-001", review["fingerprint"]):
        assert marker not in audit.text


def test_balanced_but_flagged_import_surfaces_both_counts_in_queue(workspace, record):
    users, _, _, _ = workspace
    ref, review = record
    c = users["partner"]
    doc = c.get("/api/documents/" + ref["document_id"]).json()["document"]
    assert doc["status"] == "Exceptions Flagged"
    assert doc["flags"][0]["code"] == "DAYBOOK_SCREENING"
    assert "2 flags across 2 vouchers" in doc["flags"][0]["message"]
    assert doc["extracted"]["screening"]["affected_count"] == review["affected_count"]
    rows = c.get("/api/reviews?client_id=c1").json()["reviews"]
    entry, = [row for row in rows if row["id"] == ref["review_id"]]
    assert "Parser held 0 for review" in entry["evidence"]
    assert "Payment and journal checks v1 · 2 flags across 2 vouchers" in entry["evidence"]
    assert "PAY-NEW" not in entry["evidence"]
    assert inspect(c, ref).json()["counts"]["included"] == 4
