"""Synthetic cross-month cash, withholding and evidence replay."""
from copy import deepcopy
from decimal import Decimal
from random import Random

import pytest

from app.accounting import bank, bank_periods, return_controls, tally
from app.accounting.invoice_trace import TraceError
from tests.test_supplier_adjustments import scenario
from tests.test_supplier_rollforward import evaluate, fixture


def split_files(a, b):
    files = scenario(returns=[str(a), str(b)])
    header = files[0][3].splitlines()[0]
    files[0][3] = b"\n".join([
        header,
        b"PART-BANK,2026-11-14,Practice bank,INR,410,,PART-01,39590,40000,39000,40000,39000",
        b"SECOND,2026-11-15,Practice bank,INR,590,,PART-01,39000,,,,",
    ]) + b"\n"
    files[1][3] = files[1][3].removesuffix(b"PART-BANK\n") + b"SECOND\n"
    return files


@pytest.mark.parametrize("seed", [27, 144, 519])
def test_split_debits_multiple_credits_conserve_cash(seed):
    rng = Random(seed)
    for _ in range(32):
        a = Decimal(rng.randint(1, 41000)) / 100
        b = Decimal(rng.randint(1, 59000)) / 100
        if a == b:
            continue
        report = evaluate(split_files(a,b))
        control, = report["return_controls"]
        assert control["status"] == "cash_only"
        assert Decimal(control["net_outflow"]) == 1000 - a - b
        assert sum(Decimal(r["amount"]) for r in control["events"]) == a+b-1000
        assert [(e["period"],e["row"]) for e in control["events"]] == [
            ("2026-11",2), ("2026-11",3), ("2026-12",3), ("2026-12",4)]
        assert Decimal(report["adjustment_scenarios"][0]["uncovered"]) == a+b
        assert not report["payments"] and report["totals"]["bank_debit"] == "0.00"


def test_over_return_on_one_leg_cannot_use_other_leg_capacity():
    report = evaluate(split_files("410.01","1.00"))
    check, = report["return_controls"]
    assert check["status"] == "withheld" and not check["events"]
    assert "net_outflow" not in check and not report["adjustment_scenarios"]


@pytest.mark.parametrize("amount", ["0.01","19.99","19600.00","19600.01"])
def test_partial_return_on_shared_tds_payment_never_allocated_by_guess(amount):
    jan = [v.replace(b"2026-12",b"2027-01").replace(b"202612",b"202701")
           .replace(b"Dec 2026",b"Jan 2027").replace(b"INV-003",b"INV-004")
           .replace(b"B-03",b"B-04") for v in fixture("dec")]
    marker = b'<VOUCHER VCHTYPE="Payment">'
    payment = fixture("nov")[2].split(marker)[1].replace(b"202611", b"202701")
    jan[2] = jan[2].split(marker)[0] + marker + payment.replace(b"PART-01",b"JAN-1").replace(b"INV-001",b"INV-004")
    close = Decimal("18400.00") + Decimal(amount)
    jan[3] = (jan[3].splitlines()[0] + b",reversal_of\n" +
              f"JAN-BANK,2027-01-14,Practice bank,INR,1000,,JAN-1,18400,19400,{close},19400,18400,\n".encode() +
              f"REFUND,2027-01-16,Practice bank,INR,,{amount},,{close},,,,,BANK-77\n".encode())
    report = evaluate([fixture("nov"),fixture("dec"),jan],("2026-11","2026-12","2027-01"))
    assert [p["voucher"] for p in report["payments"]] == ["JAN-1"]
    assert not report["adjustment_scenarios"]
    check, = report["return_controls"]
    if Decimal(amount) > 19600:
        assert check["status"] == "withheld" and "net_outflow" not in check
    else:
        assert (check["supplier_debit"],check["bank_debit"],check["tds_credit"]) == (
            "19800.00","19600.00","200.00")
        assert Decimal(check["net_outflow"]) == 19600 - Decimal(amount)
        assert check["events"][-1]["period"] == "2027-01"


def test_approved_range_cannot_lose_or_relabel_row_evidence():
    sources=[]
    for month, (reg, portal, xml, statement) in zip(("2026-11","2026-12"), scenario(returns=["33.33"]),strict=True):
        report=bank.reconcile(statement,tally.analyse(xml,month))
        report.update(client_id="c1",status="APPROVED",daybook_status="APPROVED",review_id=month,
                      fingerprint=month,importer="maker",preparer="maker",daybook_id="d"+month,statement_id="s"+month)
        sources.append((reg,portal,xml,report))
    window=bank_periods.compare([(s[3],{}) for s in sources])
    return_controls.verify_range(sources,window)
    changed=deepcopy(window)
    changed["reversal_groups"][0]["rows"][-1]["amount"]="33.32"
    for bad in (changed,dict(window,reversal_groups=[]),dict(window,client_id="other")):
        with pytest.raises(TraceError):
            return_controls.verify_range(sources,bad)
    sources[0][3]["daybook_sha256"]="0"*64
    with pytest.raises(TraceError):
        return_controls.verify_range(sources,window)
