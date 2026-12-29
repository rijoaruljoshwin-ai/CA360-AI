"""Re-read the encrypted preceding originals for every preview and export."""
from pathlib import Path

import pytest

from tests import test_bank_pilot as bank
from tests import test_bank_periods_pilot as periods
from tests.test_bill_allocations_pilot import worksheet
from tests.test_supplier_adjustments import note, scenario
from tests.test_supplier_rollforward import fixture
from tests.test_supplier_rollforward_pilot import API, CSV, seed

workspace = bank.pilot


def prior_month(users, *, approved=True, ledger=b"Practice bank", gap=False):
    _, _, xml, csv = fixture("nov")
    xml = xml.replace(b"202611", b"202610").replace(b"Practice bank", ledger)
    xml = xml.replace(b"PART-01", b"OCT-01").replace(b"INV-00", b"OCT-00")
    csv = csv.replace(b"2026-11", b"2026-10").replace(b"Practice bank", ledger)
    csv = csv.replace(b"PART-", b"OCT-").replace(b"39000", b"40000").replace(
        b"40000,40000,40000,40000,40000", b"40000,41000,40000,41000,40000")
    if gap:
        csv = csv.replace(b"41000,40000,41000,40000", b"41000,40000,41000.01,40000.01")
    return periods.month(users, "nov2026", "2026-10", xml_filter=lambda _: xml,
                         csv_filter=lambda _: csv, approved=approved)


def adjusted_seed(users):
    q = seed(users, scenario(note(), ["300", "700"]))
    return dict(q, prior_review_id=prior_month(users)["review_id"])


@pytest.fixture(scope="module")
def adjusted(workspace):
    users, _, _ = workspace
    return users, adjusted_seed(users)


def test_opening_and_adjustments_export(adjusted):
    users, q = adjusted
    staff = users["worker"]
    result = staff.get(API, params=q)
    assert result.status_code == 200, result.text
    data = result.json()
    check = data["opening_check"]
    assert check["status"] == "agrees"
    assert check["bank_gap"] == check["books_gap"] == "0.00"
    assert check["reviewer"] == "reviewer"
    assert data["adjustment_scenarios"][0]["uncovered"] == "880.00"
    assert data["totals"]["supplier_debit"] == "0.00"
    query = {**q, "fingerprint": data["fingerprint"]}
    rows = worksheet(staff.get(CSV, params=query))
    assert [r["opening_gap_inr"] for r in rows if r["record"] == "opening_check"] == ["0.00", "0.00"]
    assert [r["event_amount_inr"] for r in rows if r["record"] == "bank_return"] == ["300.00", "700.00"]
    check, = [r for r in rows if r["record"] == "return_control"]
    assert check["review_net_outflow_inr"] == "0.00" and not check["supplier_debit_inr"]
    events = [r for r in rows if r["record"] == "return_statement"]
    assert [r["review_statement_signed_inr"] for r in events] == ["-1000.00", "300.00", "700.00"]
    assert all(r["voucher_period"] == "2026-11" and not r["bank_signed_inr"] for r in events)
    assert events[-1]["period"] == "2026-12" and events[-1]["statement_row"] == "4"
    summary, = [r for r in rows if r["record"] == "scenario"]
    assert summary["scenario_uncovered_inr"] == "880.00"
    assert summary["scenario_gross_inr"] == "11800.00" and summary["source_gross_inr"] == ""
    assert all(r["original_transaction"] == "'PART-BANK" for r in rows if r["record"] == "bank_return")
    assert users["other"].get(CSV, params=query).status_code == 404
    assert users["guest"].get(API, params=q).status_code == 401
    del query["prior_review_id"]
    assert staff.get(CSV, params=query).status_code == 409
    del query["fingerprint"]
    assert staff.get(API, params=query).json()["opening_check"]["status"] == "unverified"


def test_wrong_ledger_period_and_approval(adjusted):
    users, q = adjusted
    staff = users["worker"]
    for r in [prior_month(users, ledger=b"Another bank"),
              prior_month(users, ledger=b"Not approved", approved=False)]:
        assert staff.get(API, params={**q, "prior_review_id":r["review_id"]}).status_code == 400
    selected = staff.get(API, params=q).json()
    assert staff.get(API, params={**q, "prior_review_id":selected["sources"][0]["review_id"]}).status_code == 400
    assert staff.get(API, params={**q, "prior_review_id":"x"*97}).status_code == 400


def test_one_paise_books_difference_is_not_offset(adjusted):
    users, q = adjusted
    r = prior_month(users, gap=True)
    check = users["worker"].get(API, params={**q, "prior_review_id":r["review_id"]}).json()["opening_check"]
    assert (check["status"], check["bank_gap"], check["books_gap"]) == ("difference", "0.00", "-0.01")


@pytest.mark.parametrize("which", ["statement_id", "daybook_id"])
def test_changed_opening_original_blocks_export(adjusted, which):
    users, q = adjusted
    c = users["worker"]
    data = c.get(API, params=q).json()
    prior = bank.read(c, {"review_id":q["prior_review_id"]}).json()
    path = Path(bank.doc(c, prior[which])["storage_path"])
    raw = path.read_bytes()
    try:
        path.write_bytes(raw[:-1])
        assert c.get(CSV, params={**q, "fingerprint":data["fingerprint"]}).status_code == 503
    finally:
        path.write_bytes(raw)
