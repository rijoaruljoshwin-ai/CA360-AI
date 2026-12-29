"""A payment can cover more than one bill only through explicit, complete allocations."""

from copy import deepcopy
from decimal import Decimal
from random import Random
from xml.etree import ElementTree as ET

import pytest

from tests.test_invoice_trace import SAMPLES, trace

REGISTER, PORTAL, BOOK, STATEMENT = [
    (SAMPLES / ("synthetic_group_" + name)).read_bytes()
    for name in ("register.csv", "2b.csv", "payment.xml", "statement.csv")
]
SPLIT = STATEMENT.splitlines(keepends=True)[0] + (
    b"X,2026-11-14,Practice bank,INR,5000,,PAY-77\n"
    b"Y,2026-11-15,Practice bank,INR,15800,,PAY-77\n"
)


def run(book=BOOK, statement=STATEMENT, register=REGISTER, portal=PORTAL):
    return trace(register, portal, book, statement)


@pytest.mark.parametrize("statement", [STATEMENT, SPLIT])
def test_each_invoice_gets_only_its_share(statement):
    report = run(statement=statement)
    (batch,) = report["shared_payments"]
    a, b = report["items"]
    assert not report["unlinked"]
    assert [a["status"], b["status"]] == ["consistent", "review"]
    assert [a["linked_amount"], b["linked_amount"]] == ["11800.00", "9000.00"]
    assert [a["gross_less_linked"], b["gross_less_linked"]] == ["0.00", "440.00"]
    assert b["tax_difference"] == "90.00" and b["base_difference"] == "500.00"
    assert [r["row"] for r in batch["bank"]] == list(
        range(2, len(statement.splitlines()) + 1)
    )
    assert batch["amount"] == "20800.00"
    for i, item in enumerate((a, b), 1):
        (p,) = item["payments"]
        assert p["row"] == batch["row"] == 3 and p["bank"] == []
        assert p["allocation"] == i
        assert (
            batch["allocations"][i - 1]["amount"]
            == item["linked_amount"]
            == p["amount"]
        )


@pytest.mark.parametrize(
    "old,new",
    [
        (b"-9000", b"-8999.99"),
        (b"-9000", b"-9000.01"),
        (b"-9000", b"-9000.001"),
        (b"-9000", b"0"),
        (b"-9000", b"9000"),
        (b"-9000", b"NaN"),
        (b"Agst Ref", b"On Account"),
        (b"Agst Ref", b"Advance"),
        (b"<NAME>INV-002</NAME>", b"<NAME>inv-001</NAME>"),
        (b"<NAME>INV-002</NAME>", b"<NAME>INV-02</NAME>"),
        (b"<NAME>INV-002</NAME>", b"<NAME>INV-002</NAME><NAME>INV-001</NAME>"),
        (b"<AMOUNT>-9000", b"<CURRENCYNAME>USD</CURRENCYNAME><AMOUNT>-9000"),
        (b"20261114", b"20261111"),
    ],
)
def test_bad_payment_cannot_leak_a_partial_allocation(old, new):
    prefix, payment = BOOK.split(b'<VOUCHER VCHTYPE="Payment">')
    assert old in payment
    result = run(prefix + b'<VOUCHER VCHTYPE="Payment">' + payment.replace(old, new, 1))
    assert not result["shared_payments"]
    assert len(result["unlinked"]) == 1
    assert all(i["linked_amount"] is None for i in result["items"])
    assert result["items"][0]["conflicting_rows"] == [3]


@pytest.mark.parametrize(
    "statement",
    [
        STATEMENT.replace(b"20800,", b"20799.99,"),
        STATEMENT.replace(b"20800,", b"20800.01,"),
        STATEMENT.replace(b"PAY-77", b""),
        STATEMENT.replace(b"PAY-77", b"PAY-77|OTHER"),
        STATEMENT.replace(b"11-14", b"11-11"),
        SPLIT.replace(b"Y,", b"X,"),
        SPLIT.replace(b"15800", b"15799.99"),
    ],
)
def test_bank_conflicts_block_all_bills(statement):
    result = run(statement=statement)
    assert not result["shared_payments"]
    assert all(
        i["conflicting_rows"] == [3] and i["linked_amount"] is None
        for i in result["items"]
    )
    assert result["unlinked"][0]["problem"]


@pytest.mark.parametrize(
    "register",
    [
        REGISTER.splitlines(keepends=True)[0] + REGISTER.splitlines(keepends=True)[1],
        REGISTER + REGISTER.splitlines(keepends=True)[2],
        REGISTER.replace(b"8000,", b"7999.99,"),
        REGISTER.replace(b"11-12", b"11-13"),
        REGISTER.replace(b"INV-002,2026-11-12,33", b"INV-002,2026-11-12,34"),
    ],
)
def test_missing_or_ambiguous_purchase_blocks_whole_voucher(register):
    result = run(register=register)
    assert not result["shared_payments"]
    assert result["items"][0]["linked_amount"] is None
    assert result["unlinked"][0]["bank"][0]["row"] == 2


def test_missing_tax_source_does_not_erase_payment_proof():
    result = run(
        portal=PORTAL.splitlines(keepends=True)[0] + PORTAL.splitlines(keepends=True)[2]
    )
    item = result["items"][0]
    assert item["status"] == "review" and item["tax_difference"] is None
    assert item["linked_amount"] == "11800.00"


def test_multiple_partial_payments_and_conflict_propagation():
    # A+B, B+C. The last bill is missing, so neither group may be presented as complete.
    root = ET.fromstring(BOOK)
    msg = root.find("TALLYMESSAGE")
    second = deepcopy(msg[-1])
    second.find("VOUCHERNUMBER").text = "PAY-88"
    names = second.findall(".//BILLALLOCATIONS.LIST/NAME")
    names[0].text = "INV-002"
    names[1].text = "INV-003"
    msg.insert(0, second)
    statement = STATEMENT + b"Z,2026-11-14,Practice bank,INR,20800,,PAY-88\n"
    result = run(ET.tostring(root), statement)
    assert not result["shared_payments"] and len(result["unlinked"]) == 2
    assert result["items"][0]["conflicting_rows"] == [4]
    assert result["items"][1]["conflicting_rows"] == [1, 4]
    # Once both target bills exist, both payments contribute to the correct bill once.
    names[1].text = "INV-001"
    result = run(ET.tostring(root), statement)
    assert len(result["shared_payments"]) == 2
    assert [i["linked_amount"] for i in result["items"]] == ["20800.00", "20800.00"]
    assert all("exceed" in i["issues"][-1] for i in result["items"])


def test_declared_one_paise_split_above_javascript_safe_integer():
    large = b"9007199254740993"
    register = REGISTER.replace(b"10000,1800", large + b",0")
    portal = PORTAL.replace(b"10000,1800", large + b",0")
    book = BOOK.replace(b"-10000", b"-9007199254740992").replace(b"-1800", b"-1")
    book = book.replace(b">11800<", b">" + large + b"<").replace(
        b"-11800", b"-" + large
    )
    book = book.replace(b"-9000<", b"-0.01<").replace(b"20800", large + b".01")
    result = run(book, STATEMENT.replace(b"20800", large + b".01"), register, portal)
    assert [i["linked_amount"] for i in result["items"]] == [
        "9007199254740993.00",
        "0.01",
    ]
    assert result["shared_payments"][0]["amount"] == "9007199254740993.01"


@pytest.mark.parametrize("seed", [109, 987])
def test_shuffled_high_volume_same_bill_numbers_different_suppliers(seed):
    rng = Random(seed)
    base = ET.fromstring(BOOK).find("TALLYMESSAGE")
    register = REGISTER.decode().splitlines()
    portal = PORTAL.decode().splitlines()
    statement = STATEMENT.decode().splitlines()
    purchases, tax, payments, vouchers = [], [], [], []
    expected = {}
    for n in range(250):
        supplier = f"33TEST{n:09}"

        def converted(s, supplier=supplier, n=n):
            return (
                s.replace("33AAACV1234F1Z2", supplier)
                .replace("Practice supplier 1", f"Party {n}")
                .replace("PAY-77", f"PAY-{n}")
                .replace("BANK-77", f"BANK-{n}")
                .replace("B-01", f"X-{n}")
                .replace("B-02", f"Y-{n}")
            )

        purchases.extend(map(converted, register[1:]))
        tax.extend(map(converted, portal[1:]))
        vouchers.extend(converted(ET.tostring(v, encoding="unicode")) for v in base)
        debit = converted(statement[1])
        if n % 5 == 0:
            debit = debit.replace("20800", "20799.99")
        payments.append(debit)
        expected[supplier, "INV-001"] = None if n % 5 == 0 else "11800.00"
        expected[supplier, "INV-002"] = None if n % 5 == 0 else "9000.00"
    for rows in (purchases, tax, vouchers, payments):
        rng.shuffle(rows)

    def csv(header, rows):
        return "\n".join([header, *rows]).encode()

    result = run(
        (
            "<ENVELOPE><TALLYMESSAGE>"
            + "".join(vouchers)
            + "</TALLYMESSAGE></ENVELOPE>"
        ).encode(),
        csv(statement[0], payments),
        csv(register[0], purchases),
        csv(portal[0], tax),
    )
    assert {
        (i["gstin"], i["invoice"]): i["linked_amount"] for i in result["items"]
    } == expected
    assert len(result["shared_payments"]) == 200
    assert len(result["unlinked"]) == 50
    assert sorted(
        b["row"]
        for p in result["shared_payments"] + result["unlinked"]
        for b in p["bank"]
    ) == list(range(2, 252))
    assert sum(Decimal(i["linked_amount"] or "0") for i in result["items"]) == Decimal(
        4160000
    )


def test_unsupported_extra_payment_blocks_connected_bills_but_other_suppliers_are_isolated():
    root = ET.fromstring(BOOK)
    msg = root.find("TALLYMESSAGE")
    payment = deepcopy(msg[-1])
    payment.find("VOUCHERNUMBER").text = "INVALID"
    payment.find(".//BILLTYPE").text = "On Account"
    msg.append(payment)
    report = run(ET.tostring(root))
    assert len(report["unlinked"]) == 2 and not report["shared_payments"]
    assert all(i["linked_amount"] is None for i in report["items"])
    payment.find("PARTYGSTIN").text = "33AAACV1234F1Z3"
    report = run(ET.tostring(root))
    assert len(report["unlinked"]) == 1 and report["shared_total"] == "20800.00"


def test_unresolved_single_bill_blocks_its_connected_payment():
    root = ET.fromstring(BOOK)
    msg = root.find("TALLYMESSAGE")
    payment = deepcopy(msg[-1])
    payment.find("VOUCHERNUMBER").text = "SINGLE"
    party, bank = payment.findall("ALLLEDGERENTRIES.LIST")
    party.remove(party.findall("BILLALLOCATIONS.LIST")[-1])
    party.find("AMOUNT").text = "-11800"
    bank.find("AMOUNT").text = "11800"
    msg.append(payment)
    result = run(ET.tostring(root))
    assert result["shared_total"] == "0.00"
    assert all(i["linked_amount"] is None for i in result["items"])
    assert result["items"][0]["payments"][0]["bank_status"] == "books_only"


def test_two_vouchers_combined_on_one_statement_row_are_not_allocated():
    root = ET.fromstring(BOOK)
    msg = root.find("TALLYMESSAGE")
    payment = deepcopy(msg[-1])
    payment.find("VOUCHERNUMBER").text = "PAY-88"
    msg.append(payment)
    result = run(
        ET.tostring(root), STATEMENT.replace(b"20800,,PAY-77", b"41600,,PAY-77|PAY-88")
    )
    assert len(result["unlinked"]) == 2
    assert all(r["case"] == 1 and not r["bank"] for r in result["unlinked"])
    assert not result["shared_payments"]


def test_non_party_bill_allocations_do_not_support_a_split():
    root = ET.fromstring(BOOK)
    party, bank = root.find("TALLYMESSAGE")[-1].findall("ALLLEDGERENTRIES.LIST")
    moved = party.findall("BILLALLOCATIONS.LIST")[-1]
    party.remove(moved)
    bank.append(moved)
    result = run(ET.tostring(root))
    assert all(i["linked_amount"] is None for i in result["items"])
    assert not result["shared_payments"]
