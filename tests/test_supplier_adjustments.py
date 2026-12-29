"""Cross-month synthetic reductions and returned cash, independent of accepted totals."""
from decimal import Decimal
from random import Random

import pytest

from app.accounting.bank_periods import PeriodError
from tests.test_supplier_rollforward import evaluate, fixture


def note(amount="120.00", number="CN-1", bill="INV-001"):
    return f"""<VOUCHER VCHTYPE="Credit Note">
      <DATE>20261209</DATE><VOUCHERNUMBER>{number}</VOUCHERNUMBER>
      <PARTYGSTIN>33AAACV1234F1Z2</PARTYGSTIN>
      <PARTYLEDGERNAME>Practice supplier 1</PARTYLEDGERNAME><REFERENCE>{bill}</REFERENCE>
      <ALLLEDGERENTRIES.LIST>
        <LEDGERNAME>Practice supplier 1</LEDGERNAME><ISDEEMEDPOSITIVE>Yes</ISDEEMEDPOSITIVE>
        <AMOUNT>-{amount}</AMOUNT><BILLALLOCATIONS.LIST>
        <NAME>{bill}</NAME><BILLTYPE>Agst Ref</BILLTYPE><AMOUNT>-{amount}</AMOUNT>
        </BILLALLOCATIONS.LIST>
      </ALLLEDGERENTRIES.LIST>
      <ALLLEDGERENTRIES.LIST>
        <LEDGERNAME>Practice purchase returns</LEDGERNAME><ISDEEMEDPOSITIVE>No</ISDEEMEDPOSITIVE>
        <AMOUNT>{amount}</AMOUNT>
      </ALLLEDGERENTRIES.LIST></VOUCHER>""".encode()


def scenario(notes=b"", returns=()):
    files = [fixture("nov"), fixture("dec")]
    files[1][2] = files[1][2].replace(b"</TALLYMESSAGE>", notes + b"</TALLYMESSAGE>")
    if returns:
        rows = [r + b"," for r in files[1][3].splitlines()]
        rows[0] += b"reversal_of"
        balance = Decimal(19400)
        for n, credit in enumerate(returns):
            balance += Decimal(credit)
            rows.append(f"RET-{n},2026-12-05,Practice bank,INR,,{credit},,{balance:.2f},,,,,PART-BANK".encode())
        rows[1] = rows[1].replace(b"39000,19400,39000", f"39000,{balance:.2f},39000".encode())
        files[1][3] = b"\n".join(rows) + b"\n"
    return files


def test_cross_period_return_with_note_and_split_shares():
    data = evaluate(scenario(note(), ["100", "900"]))
    assert not data["payments"] and data["totals"]["supplier_debit"] == "0.00"
    row, = data["adjustment_scenarios"]
    assert row["status"] == "review_scenario"
    assert (row["shares"], row["reductions"], row["returned"]) == ("11800.00", "120.00", "1000.00")
    assert (row["uncovered"], row["excess"]) == ("880.00", "0.00")
    assert [(e["period"], e["row"]) for e in row["events"]] == [
        ("2026-11", 3), ("2026-12", 2), ("2026-12", 3), ("2026-12", 4), ("2026-12", 3)]
    assert row["events"][2]["original"] == "PART-BANK"


def test_reduction_only_and_reversal_only():
    assert evaluate(scenario(note()))["adjustment_scenarios"][0]["excess"] == "120.00"
    data = evaluate(scenario(returns=["199.99"]))
    assert data["adjustment_scenarios"][0]["uncovered"] == "199.99"
    assert not data["payments"]


@pytest.mark.parametrize("seed", [405, 910, 22])
def test_generated_reversals_and_note_amounts(seed):
    rng = Random(seed)
    for _ in range(30):
        credit = Decimal(rng.randint(2, 100000)) / 100
        reduction = Decimal(rng.randint(1, 165000)) / 100
        data = evaluate(scenario(note(str(reduction)), ["0.01", str(credit - Decimal("0.01"))]))
        row, = data["adjustment_scenarios"]
        assert Decimal(row["uncovered"]) == max(0, credit - reduction)
        assert Decimal(row["excess"]) == max(0, reduction - credit)
        assert not data["payments"]


@pytest.mark.parametrize("bad", [
    note().replace(b"Agst Ref", b"New Ref"), note().replace(b"120.00", b"120.01", 1),
    note().replace(b"Practice purchase returns", b"TDS Payable"),
    note().replace(b"Practice supplier 1", b"Practice supplier 2"),
    note().replace(b"INV-001", b"INV-002", 1), note().replace(b"Credit Note", b"Journal"),
    note("11800.01"), note()+note(), note("8000")+note("3800.01","CN-2"),
    note()+note(number="CN-2").replace(b"Agst Ref", b"New Ref"),
])
def test_unsafe_note_never_changes_a_bill(bad):
    data = evaluate(scenario(bad))
    assert all(r["status"] == "withheld" and not r["events"] for r in data["adjustment_scenarios"])
    assert not data["payments"]


def test_excess_return_keeps_connected_shares_withheld():
    data = evaluate(scenario(note(), ["1000.01"]))
    assert data["adjustment_scenarios"][0]["status"] == "withheld"
    assert not data["payments"]


def test_multiple_valid_notes_separate_bills():
    data = evaluate(scenario(note("10")+note("11","CN-2")+note("400","CN-3","INV-002")))
    a, b = data["adjustment_scenarios"]
    assert a["excess"] == "21.00" and b["uncovered"] == "40.00"
    assert a["shares"] == "11800.00" and b["shares"] == "9000.00"


def test_bank_posting_disguised_as_note_fails_approved_balance_check():
    with pytest.raises(PeriodError, match="balance checks"):
        evaluate(scenario(note().replace(b"Practice purchase returns", b"Practice bank")))


def test_credit_after_financial_year_change_and_out_of_order_notes():
    files = scenario(note(number="CN-2") + note("80", "CN-1"), ["150.00"])
    for i, (before, after, old_label, new_label) in enumerate([
            (b"2026-11", b"2027-03", b"Nov 2026", b"Mar 2027"),
            (b"2026-12", b"2027-04", b"Dec 2026", b"Apr 2027")]):
        files[i] = [raw.replace(before, after).replace(before.replace(b"-", b""), after.replace(b"-", b""))
                    .replace(old_label, new_label) for raw in files[i]]
    data = evaluate(files, ("2027-03", "2027-04"))
    row, = data["adjustment_scenarios"]
    assert row["excess"] == "50.00"
    assert row["events"][0]["period"] == "2027-03"
    assert row["events"][-1]["period"] == "2027-04"


def test_bill_reference_on_return_blocks_automatic_scenario():
    files = scenario(note(), ["100.00"])
    files[1][3] = files[1][3].replace(b"100.00,,19500.00", b"100.00,OTHER,19500.00")
    row, = evaluate(files)["adjustment_scenarios"]
    assert row["status"] == "withheld" and row["events"] == []


def test_same_amount_multiple_returns_are_ambiguous():
    row, = evaluate(scenario(note(), ["100.00", "100.00"]))["adjustment_scenarios"]
    assert row["status"] == "withheld" and row["events"] == []


def test_preceding_month_checks_signed_balances_and_independence():
    from app.accounting.invoice_trace import TraceError
    from app.accounting.supplier_adjustments import opening
    from tests.test_bank_periods import source

    prior, _ = source("dec2026", "2026-12")
    prior.update(updated_by="reviewer", statement_sha256="synthetic", daybook_sha256="synthetic")
    prior["balances"].update(bank_closing="-2000.01", books_closing="-1800.00")
    first = dict(period="2027-01", bank_opening="-2000.00", books_opening="-1800.01")
    window = dict(client_id=prior["client_id"], ledger=prior["ledger"], months=[first])
    result = opening(window, prior)
    assert (result["bank_gap"], result["books_gap"], result["status"]) == ("0.01", "-0.01", "difference")
    for change in [dict(updated_by=prior["importer"]), dict(updated_by=prior["preparer"]),
                   dict(client_id="other"), dict(period="2026-11"), dict(daybook_status="PENDING")]:
        with pytest.raises(TraceError):
            opening(window, {**prior, **change})
