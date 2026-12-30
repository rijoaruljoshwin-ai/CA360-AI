"""Cross-month excess allocation history over authenticated synthetic evidence."""
from copy import deepcopy
from decimal import Decimal
from random import Random
from xml.etree import ElementTree as ET

import pytest

from app.accounting.invoice_trace import TraceError
from app.accounting.supplier_controls import analyse
from tests.test_bill_allocations_pilot import worksheet
from tests.test_supplier_rollforward import fixture, evaluate
from tests.test_supplier_rollforward_pilot import workspace, seed, API, CSV


def shifted(first=Decimal("10800.01")):
    files = [fixture("nov"), fixture("dec")]
    second = Decimal("19800.00") - first
    files[1][2] = files[1][2].replace(b"-10800<", f"-{first:.2f}<".encode()).replace(
        b"-9000<", f"-{second:.2f}<".encode())
    return files


def test_paise_excess_and_gap_preserved_on_separate_invoices():
    data = evaluate(shifted())
    bill, = data["controls"]["excess_history"]
    assert bill["invoice"] == "INV-001"
    assert bill["purchase_period"] == "2026-11" and bill["purchase_row"] == 1
    assert bill["excess"] == "0.01" and bill["first_excess_date"] == "2026-12-04"
    assert data["items"][1]["control"]["uncovered"] == "440.01"
    nov, dec = bill["events"]
    assert nov["increase"] == "0.00" and nov["cumulative"] == "1000.00"
    assert dec["increase"] == "0.01" and dec["cumulative"] == "11800.01"
    assert dec["sources"] == [dict(row=2, allocation=1, voucher="PAY-77",
                                   amount="10800.01", has_withholding=True)]
    assert data["totals"]["bank_debit"] == "20600.00"
    assert data["totals"]["tds_credit"] == "200.00"


def test_rejected_payment_blocks_related_history():
    assert not evaluate()["controls"]["excess_history"]
    files = shifted()
    files[1][3] = files[1][3].replace(b"19600,", b"19599.99,").replace(
        b"19400,39000,19400", b"19400.01,39000,19400.01")
    report = evaluate(files)
    assert not report["payments"]
    assert not report["controls"]["excess_history"]


@pytest.mark.parametrize("seed_value", [601, 1447, 3313])
def test_random_allocations_reconstruct_daily_events(seed_value):
    rng = Random(seed_value)
    for _ in range(36):
        first = Decimal(rng.randrange(1, 1980000)) / 100
        files = shifted(first)
        for month in files:
            root = ET.fromstring(month[2])
            group = root.find("TALLYMESSAGE")
            vouchers = list(group)
            rng.shuffle(vouchers)
            group[:] = vouchers
            month[2] = ET.tostring(root)
        data = evaluate(files)
        histories = data["controls"]["excess_history"]
        expected = {"INV-001": first - 10800, "INV-002": 19800 - first - 9440}
        assert {item["invoice"]: Decimal(item["excess"]) for item in histories} == {
            k: v for k, v in expected.items() if v > 0}
        for bill in histories:
            running = Decimal(0)
            for event in bill["events"]:
                previous = running
                for link in event["sources"]:
                    index = 0 if event["date"][:7] == "2026-11" else 1
                    xml = ET.fromstring(files[index][2]).find("TALLYMESSAGE")[link["row"] - 1]
                    assert xml.findtext("VOUCHERNUMBER") == link["voucher"]
                    part = xml.findall(".//BILLALLOCATIONS.LIST")[link["allocation"] - 1]
                    assert part.findtext("NAME") == bill["invoice"]
                    running -= Decimal(part.findtext("AMOUNT"))
                gross = Decimal(bill["gross"])
                assert Decimal(event["cumulative"]) == running
                assert Decimal(event["subtotal"]) == running - previous
                assert Decimal(event["increase"]) == max(0, running - gross) - max(0, previous - gross)


@pytest.mark.parametrize("field, wrong", [
    ("date", "2026-12-05"), ("voucher", "WRONG"), ("has_withholding", False),
])
def test_reject_misattributed_voucher_evidence(field, wrong):
    data = evaluate(shifted())
    data["items"][0]["payments"][1][field] = wrong
    with pytest.raises(TraceError):
        analyse(data["items"], data["payments"], ["2026-11", "2026-12"])


def test_same_day_is_one_event_and_later_allocations_are_entirely_excess():
    data = evaluate(shifted())
    invoice = data["items"][0]
    first = data["payments"][0]
    for n, day in [(4, "2026-11-14"), (5, "2026-11-18")]:
        payment = deepcopy(first)
        payment.update(row=n, voucher=f"PART-{n}", date=day, amount="11000.00")
        payment["allocations"][0]["amount"] = "11000.00"
        payment["bank"][0].update(row=n, id=f"BANK-{n}", date=day, amount="-11000.00")
        data["payments"].append(payment)
        link = deepcopy(invoice["payments"][0])
        link.update(row=n, voucher=payment["voucher"], date=day, amount=payment["amount"])
        invoice["payments"].append(link)
    invoice["payments"].reverse()
    controls = analyse(data["items"], data["payments"], ["2026-11", "2026-12"])
    history, = controls["excess_history"]
    assert history["first_excess_date"] == "2026-11-14"
    assert [e["increase"] for e in history["events"]] == ["200.00", "11000.00", "10800.01"]
    assert [s["row"] for s in history["events"][0]["sources"]] == [3, 4]
    assert [m["excess"] for m in controls["monthly"]] == ["11200.00", "10800.01"]


def test_authenticated_history_matches_fingerprinted_csv(workspace):
    users, _, _ = workspace
    params = seed(users, shifted())
    reviewer = users["reviewer"]
    response = reviewer.get(API, params=params)
    assert response.status_code == 200
    data = response.json()
    assert data["controls"]["excess_history"] == evaluate(shifted())["controls"]["excess_history"]
    export = {**params, "fingerprint": data["fingerprint"]}
    rows = worksheet(reviewer.get(CSV, params=export))
    assert [r["first_excess_date"] for r in rows if r["record"] == "excess_purchase"] == ["2026-12-04"]
    assert [r["excess_increase_inr"] for r in rows if r["record"] == "excess_day"] == ["0.00", "0.01"]
    assert [(r["period"], r["daybook_row"], r["share_inr"], r["voucher_has_withholding"])
            for r in rows if r["record"] == "excess_share"] == [
        ("2026-11", "3", "1000.00", "no"), ("2026-12", "2", "10800.01", "yes")]
    assert users["other"].get(CSV, params=export).status_code == 404
    assert reviewer.get(CSV, params={**export, "fingerprint": "1" * 64}).status_code == 409
