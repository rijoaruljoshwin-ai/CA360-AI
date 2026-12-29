"""Authenticated replay, revision, CSV and source controls with synthetic records."""

import csv
import io
from unittest.mock import patch

import pytest

from tests import test_bank_pilot as support
from tests.test_bank_periods import MONTHS
from tests.test_bank_periods_pilot import BASE, decision, month, read, register
from tests.test_settlement_integrity import HEADER, SPLIT

workspace = support.pilot


def records(response):
    assert response.status_code == 200
    return list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))


def test_zero_net_cheque_stays_open_in_review_and_report(workspace):
    users, _, _ = workspace
    reviewer, worker = users["reviewer"], users["worker"]
    run = month(users, *MONTHS[1], csv_filter=lambda _: HEADER + SPLIT, approved=False)
    report = support.read(reviewer, run).json()
    case = next(c for c in report["cases"] if c["bank"])
    assert case["status"] == "conflict"
    assert report["exceptions"] == 4 and case["difference"] == "0.00"
    assert "single debit" in case["reason"]
    assert support.read(worker, run, True).status_code == 409
    assert decision(users["owner"], run).status_code == 403
    assert decision(worker, run).status_code == 403
    assert (
        decision(
            reviewer, run, comment="Recorded exceptions. Verify both debits."
        ).status_code
        == 200
    )
    lines = records(support.read(worker, run, True))
    conflict = [r for r in lines if r["status"] == "conflict"]
    assert len(conflict) == 3
    assert {r["reference"] for r in conflict} == {"'TX1", "'TX2", "'CH-101"}
    assert all("single debit" in r["reason"] for r in conflict)
    assert [
        r["case_difference_inr_once"] for r in conflict if r["case_difference_inr_once"]
    ] == ["0.00"]
    assert support.read(users["other"], run, True).status_code == 404


@pytest.mark.parametrize("approved", [True, False])
def test_old_split_result_cannot_be_reconfirmed_or_exported(workspace, approved):
    users, _, _ = workspace
    reviewer, worker = users["reviewer"], users["worker"]
    raw = HEADER + SPLIT.replace(b"TX1", b"OLD1" if approved else b"OLD2")
    with patch("app.accounting.bank._cheque_exception", return_value=None):
        run = month(users, *MONTHS[1], csv_filter=lambda _: raw, approved=approved)
        old = support.read(worker, run).json()
        assert old["counts"]["split"] == 1
    assert support.read(worker, run).status_code == 409
    assert support.read(reviewer, run, True).status_code == 409
    if not approved:
        assert decision(reviewer, run).status_code == 409


def test_cross_month_warnings_preserve_links_without_inflating_outstanding(workspace):
    users, _, _ = workspace
    reviewer, worker = users["reviewer"], users["worker"]
    nov = month(
        users,
        *MONTHS[0],
        csv_filter=lambda b: b.replace(b"35.40,,,", b"35.40,,CH-101,"),
    )
    dec = month(
        users, *MONTHS[1], csv_filter=lambda b: b.replace(b",C-01,", b",RV-19,")
    )
    jan = month(users, *MONTHS[2])
    request = register(worker, [nov, dec, jan])
    result = worker.post(BASE + "/submit", json=request)
    assert result.status_code == 200
    saved = result.json()
    review = read(reviewer, saved).json()
    assert review["reference_alerts"][0]["voucher"] == "RV-19"
    assert "candidate" not in review["counts"]
    assert review["bridge"]["closing"] == "14.60"
    queue = reviewer.get("/api/reviews?client_id=c1").json()["reviews"]
    summary = next(r["evidence"] for r in queue if r["id"] == saved["review_id"])
    assert (
        "References outside matched months" in summary and "Prior references" in summary
    )
    assert "RV-19" not in summary and "CH-101" not in summary
    assert read(worker, saved, True).status_code == 409
    assert (
        decision(
            reviewer, saved, comment="Check the additional references."
        ).status_code
        == 200
    )
    lines = records(read(worker, saved, True))
    assert len([r for r in lines if r["original_outstanding_inr"]]) == 4
    warning = next(r for r in lines if r["record"] == "matched_voucher")
    assert warning["voucher"] == "'RV-19" and warning["source_status"] == "split"
    related = [r for r in lines if r["item"] == warning["item"]]
    assert {(r["record"], r["transaction"]) for r in related if r["transaction"]} == {
        ("matched_bank", "'DEMO-002"),
        ("matched_bank", "'DEMO-003"),
        ("outside_reference", "'DEC-01"),
    }
    assert all(
        not r["original_outstanding_inr"] and not r["candidate_balance_inr"]
        for r in related
    )
    cheque = next(r for r in lines if r["voucher"] == "'CH-101")
    assert not cheque["candidate_balance_inr"] and cheque["status"] == "ambiguous"
    assert {r["record"] for r in lines if r["item"] == cheque["item"]} == {
        "earlier",
        "book",
        "later",
    }
    assert read(users["other"], saved, True).status_code == 404
