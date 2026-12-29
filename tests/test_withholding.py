"""Synthetic INR examples for supplier allocations with a separate TDS credit."""

from copy import deepcopy
from random import Random
from xml.etree import ElementTree as ET

import pytest

from tests.test_bill_allocations import PORTAL, REGISTER, SPLIT, run
from tests.test_invoice_trace import SAMPLES
from tests.test_payment_returns import DEBIT, HEADER, RETURN

BOOK = (SAMPLES / "synthetic_tds_payment.xml").read_bytes()
STATEMENT = (SAMPLES / "synthetic_tds_statement.csv").read_bytes()
SPLIT_NET = SPLIT.replace(b"15800", b"15600")
TOTALS = {"supplier_debit": "20800.00", "bank_credit": "20600.00", "tds_credit": "200.00"}


def blocked(report):
    assert not report.get("withholding_payments") and not report.get("withholding_totals")
    assert not report["shared_payments"] and report["shared_total"] == "0.00"
    for item in report["items"]:
        assert item["status"] == "review"
        assert item["linked_amount"] is None and "supplier_allocated" not in item


@pytest.mark.parametrize("statement", [STATEMENT, SPLIT_NET])
def test_reconcile_supplier_once_without_implied_cash_split(statement):
    report = run(BOOK, statement)
    assert report["withholding_totals"] == TOTALS
    assert not report["shared_payments"] and not report["unlinked"]
    (parent,) = report["withholding_payments"]
    assert parent["withholding"] == {
        "ledger": "TDS Payable", "supplier_line": 1, "bank_line": 2, "tds_line": 3,
        "tds_credit": "200.00", "bank_credit": "20600.00",
    }
    assert [r["row"] for r in parent["bank"]] == list(range(2, len(statement.splitlines()) + 1))
    assert report["counts"] == {"review": 2}
    a, b = report["items"]
    assert [a["supplier_allocated"], b["supplier_allocated"]] == ["11800.00", "9000.00"]
    assert [a["gross_less_allocated"], b["gross_less_allocated"]] == ["0.00", "440.00"]
    assert b["tax_difference"] == "90.00" and b["base_difference"] == "500.00"
    for item in (a, b):
        assert item["linked_amount"] is item["gross_less_linked"] is None
        assert not item["payments"][0]["bank"] and item["payments"][0]["has_withholding"]


@pytest.mark.parametrize("name", [
    b"TDS", b"TDS payable", b"GST TDS Payable", b"TDS Payable 1", b"Commission",
    b"Practice bank", b"Practice supplier 1", b"Discount", b"Rounding", b"",
])
def test_unknown_or_ambiguous_ledger_never_substitutes(name):
    blocked(run(BOOK.replace(b"TDS Payable", name), STATEMENT))


@pytest.mark.parametrize("old,new", [
    (b">200<", b">199.99<"), (b">200<", b">200.01<"), (b">200<", b">200.001<"),
    (b">200<", b">-200<"), (b">200<", b">0<"), (b">200<", b">NaN<"),
    (b"-9000", b"-8999.99"), (b"Agst Ref", b"Advance"),
    (b"20261114", b"20261111"), (b">INV-002<", b">INV-001<"),
    (b"<AMOUNT>200", b"<CURRENCYNAME>USD</CURRENCYNAME><AMOUNT>200"),
    (b"<AMOUNT>200", b"<BANKALLOCATIONS.LIST><TRANSACTIONTYPE>Cheque</TRANSACTIONTYPE></BANKALLOCATIONS.LIST><AMOUNT>200"),
])
def test_unsafe_credit_or_allocation_blocks_both(old, new):
    prefix, payment = BOOK.split(b'<VOUCHER VCHTYPE="Payment">')
    assert old in payment
    blocked(run(prefix + b'<VOUCHER VCHTYPE="Payment">' + payment.replace(old, new), STATEMENT))


@pytest.mark.parametrize("statement", [
    STATEMENT.replace(b"20600", b"20599.99"), STATEMENT.replace(b"20600", b"20600.01"),
    STATEMENT.replace(b"20600", b"20800"), STATEMENT.replace(b"PAY-77", b""),
    STATEMENT.replace(b"PAY-77", b"PAY-77|OTH"), STATEMENT.replace(b"11-14", b"11-11"),
    SPLIT_NET.replace(b"15600", b"15599.99"), SPLIT_NET.replace(b"Y,", b"X,"),
    HEADER + (DEBIT + RETURN).replace(b"20800", b"20600"),
])
def test_unsafe_bank_evidence_blocks_both(statement):
    report = run(BOOK, statement)
    blocked(report)
    assert report["unlinked"][0]["withholding"]["tds_credit"] == "200.00"
    assert report["items"][1]["tax_difference"] == "90.00"


def test_split_tds_lines_are_ambiguous_even_if_they_balance():
    root = ET.fromstring(BOOK)
    payment = root.find("TALLYMESSAGE")[-1]
    payment[-1].find("AMOUNT").text = "100"
    payment.append(deepcopy(payment[-1]))
    blocked(run(ET.tostring(root), STATEMENT))


def test_one_bill_reordered_lines_and_exact_one_paise_credit():
    root = ET.fromstring(BOOK)
    payment = root.find("TALLYMESSAGE")[-1]
    party, bank, tds = payment.findall("ALLLEDGERENTRIES.LIST")
    party.remove(party.findall("BILLALLOCATIONS.LIST")[1])
    party.find("AMOUNT").text = "-11800"
    bank.find("AMOUNT").text = "11799.99"
    tds.find("AMOUNT").text = "0.01"
    payment.remove(tds)
    payment.insert(0, tds)
    report = run(ET.tostring(root), STATEMENT.replace(b"20600", b"11799.99"))
    assert report["withholding_totals"]["tds_credit"] == "0.01"
    assert report["withholding_payments"][0]["withholding"]["tds_line"] == 1
    assert report["items"][0]["gross_less_allocated"] == "0.00"
    assert "supplier_allocated" not in report["items"][1]


def test_conflict_propagates_to_connected_payment():
    root = ET.fromstring(BOOK)
    msg = root.find("TALLYMESSAGE")
    other = deepcopy(msg[-1])
    other.find("VOUCHERNUMBER").text = "PAY-88"
    msg.append(other)
    blocked(run(ET.tostring(root), STATEMENT))


@pytest.mark.parametrize("seed", [501, 907])
def test_shuffled_suppliers_one_paise_short(seed):
    rng = Random(seed)
    purchases, portal, statement = [s.decode().splitlines() for s in (REGISTER, PORTAL, STATEMENT)]
    vouchers = [ET.tostring(v, encoding="unicode") for v in ET.fromstring(BOOK).find("TALLYMESSAGE")]
    sets = [[], [], [], []]
    expected = {}
    for n in range(200):
        supplier = f"33TEST{n:09}"
        for source, dest in zip((purchases[1:], portal[1:], statement[1:], vouchers), sets, strict=True):
            for row in source:
                converted = (row.replace("33AAACV1234F1Z2", supplier)
                             .replace("Practice supplier 1", f"Practice {n}")
                             .replace("B-01", f"A-{n}").replace("B-02", f"B-{n}")
                             .replace("PAY-77", f"PAY-{n}").replace("BANK-77", f"TX-{n}"))
                if dest is sets[2] and n % 4 == 0:
                    converted = converted.replace("20600,", "20599.99,")
                dest.append(converted)
        for inv, amount in (("INV-001", "11800.00"), ("INV-002", "9000.00")):
            expected[supplier, inv] = amount if n % 4 else None
    for rows in sets:
        rng.shuffle(rows)
    csvs = ["\n".join([src[0], *rows]).encode()
            for src, rows in zip((purchases, portal, statement), sets[:3], strict=True)]
    xml = ("<ENVELOPE><TALLYMESSAGE>" + "".join(sets[3]) + "</TALLYMESSAGE></ENVELOPE>").encode()
    result = run(xml, csvs[2], csvs[0], csvs[1])
    assert {(r["gstin"], r["invoice"]): r.get("supplier_allocated") for r in result["items"]} == expected
    assert len(result["withholding_payments"]) == 150 and len(result["unlinked"]) == 50
    assert result["withholding_totals"] == {
        "supplier_debit": "3120000.00", "bank_credit": "3090000.00", "tds_credit": "30000.00",
    }
    assert result["counts"] == {"review": 400}


def test_two_line_payment_cannot_use_reserved_tds_account_as_bank():
    from tests.test_bill_allocations import BOOK as plain_book, STATEMENT as plain_statement

    blocked(run(plain_book.replace(b"Practice bank", b"TDS Payable"),
                plain_statement.replace(b"Practice bank", b"TDS Payable")))


def test_mixed_single_payment_and_withholding_preserve_total_once():
    root = ET.fromstring(BOOK)
    msg = root.find("TALLYMESSAGE")
    extra = deepcopy(msg[-1])
    extra.find("VOUCHERNUMBER").text = "PAY-88"
    party, bank, tds = extra.findall("ALLLEDGERENTRIES.LIST")
    extra.remove(tds)
    party.remove(party.findall("BILLALLOCATIONS.LIST")[0])
    party.find("BILLALLOCATIONS.LIST/AMOUNT").text = "-440"
    party.find("AMOUNT").text = "-440"
    bank.find("AMOUNT").text = "440"
    msg.append(extra)
    statement = STATEMENT + b"BANK-88,2026-11-15,Practice bank,INR,440,,PAY-88\n"
    result = run(ET.tostring(root), statement)
    assert result["withholding_totals"] == TOTALS
    second = result["items"][1]
    assert second["supplier_allocated"] == "9440.00" and second["gross_less_allocated"] == "0.00"
    assert second["linked_amount"] is None and second["tax_difference"] == "90.00"
    assert second["status"] == "review"
