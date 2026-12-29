"""Labelled synthetic evidence for the authenticated four-document trace."""

from copy import deepcopy
from pathlib import Path

import pytest

from app.accounting import bank, invoice_trace, tally

SAMPLES = Path(__file__).resolve().parents[1] / "sample_data"
REGISTER = (SAMPLES / "purchase_register_nov2026.csv").read_bytes()
PORTAL = (SAMPLES / "gstr2b_export_nov2026.csv").read_bytes()
BOOK = (SAMPLES / "synthetic_bill_trace_nov2026.xml").read_bytes()
STATEMENT = (SAMPLES / "synthetic_bill_trace_nov2026.csv").read_bytes()
SUPPLIER = b"33AAACV1234F1Z2"


def trace(register=REGISTER, portal=PORTAL, book=BOOK, statement=STATEMENT):
    report = bank.reconcile(statement, tally.analyse(book, "2026-11"))
    original = deepcopy(report)
    evidence = invoice_trace.trace(register, portal, book, report)
    assert report == original
    return evidence


def first(**kwargs):
    return next(
        x
        for x in trace(**kwargs)["items"]
        if x["gstin"] == SUPPLIER.decode() and x["invoice"] == "INV-001"
    )


def test_independent_findings_and_sources():
    result = trace()
    assert result["counts"] == {"consistent": 1, "review": 2}
    good, short, missing = result["items"]
    assert good["issues"] == []
    assert good["linked_amount"] == "11800.00" and good["gross_less_linked"] == "0.00"
    assert [b["row"] for b in good["payments"][0]["bank"]] == [2, 3]
    assert [
        short[k] for k in ("base_difference", "tax_difference", "gross_less_linked")
    ] == ["500.00", "90.00", "440.00"]
    assert short["register"][0]["row"] == short["gstr2b"][0]["row"] == 3
    assert [short[k][0]["row"] for k in ("purchases", "payments")] == [3, 4]
    assert missing["linked_amount"] is None and missing["tax_difference"] is None
    assert missing["gstr2b"] == [] and not missing["payments"]
    assert len(missing["issues"]) == 2


@pytest.mark.parametrize(
    "before,after",
    [
        (b"1800,", b"1800.001,"),
        (b"1800,", b","),
        (b"10000,", b"-10000,"),
        (b"10000,", b"1e4,"),
        (b"tax_amount", b"taxable_value"),
        (b"tax_amount", b"amount"),
        (b"2026-11-05", b"2026-12-05"),
        (b"Nov 2026", b"Oct 2026"),
        (b"INV-001", "K1".encode()),
        (SUPPLIER, b""),
        (SUPPLIER, b"=SENSITIVE"),
        (b"INV-001", b'"Hi\nThere"'),
    ],
)
def test_invalid_data_cannot_round_into_agreement(before, after):
    with pytest.raises(invoice_trace.TraceError) as exc:
        trace(portal=PORTAL.replace(before, after, 1))
    assert "SENSITIVE" not in str(exc.value)


def test_tax_is_independent_of_payment_and_base():
    item = first(portal=PORTAL.replace(b"1800,", b"1799.99,"))
    assert item["tax_difference"] == "0.01" and item["base_difference"] == "0.00"
    assert item["linked_amount"] == "11800.00" and item["status"] == "review"


def test_same_gross_different_components():
    item = first(portal=PORTAL.replace(b"10000,18,1800", b"9999,18,1801"))
    assert item["base_difference"] == "1.00" and item["tax_difference"] == "-1.00"
    assert len(item["issues"]) == 2


def test_same_invoice_different_supplier_never_merges():
    result = trace(portal=PORTAL.replace(SUPPLIER, b"33AAACV1234F1Z3"))
    assert len(result["items"]) == 4
    assert all(item["status"] == "review" for item in result["items"])
    assert sum(bool(i["payments"]) for i in result["items"]) == 2


def test_duplicate_register_retains_both_rows_without_multiplying_money():
    item = first(register=REGISTER + REGISTER.splitlines(keepends=True)[1])
    assert [r["row"] for r in item["register"]] == [2, 5]
    assert item["base_difference"] is None and item["linked_amount"] is None
    assert len(item["payments"]) == 1


def test_payment_requires_explicit_reference():
    book = BOOK.replace(b"<NAME>INV-001</NAME>", b"")
    result = trace(book=book)
    assert result["unlinked"][0]["row"] == 2
    assert first(book=book)["linked_amount"] is None


@pytest.mark.parametrize(
    "before,after",
    [
        (b"New Ref", b"Advance"),
        (b"Agst Ref", b"On Account"),
        (b"20261106", b"20261104"),
        (b"20261105", b"20261104"),
        (b"<AMOUNT>-11800</AMOUNT>", b"<AMOUNT>-11801</AMOUNT>"),
        (b"<REFERENCE>INV-001", b"<REFERENCE>INV-01"),
        (b"<BILLTYPE>New Ref", b"<CURRENCYNAME>USD</CURRENCYNAME><BILLTYPE>New Ref"),
        (b"<PARTYGSTIN>", b"<PARTYGSTIN>OTHER</PARTYGSTIN><PARTYGSTIN>"),
        (b"<VOUCHERNUMBER>B-01", b"<ISCANCELLED>Yes</ISCANCELLED><VOUCHERNUMBER>B-01"),
    ],
)
def test_invalid_links_are_not_credited(before, after):
    assert before in BOOK
    item = first(book=BOOK.replace(before, after, 1))
    assert item["linked_amount"] is None and item["status"] == "review"


@pytest.mark.parametrize(
    "statement",
    [
        STATEMENT.replace(b"5000,,P-01", b"5000,,"),
        STATEMENT.replace(b"5000,,", b"4999.99,,"),
        STATEMENT.replace(b"T-02", b"T-01"),
        STATEMENT.replace(b"2026-11-06", b"2026-11-04"),
        STATEMENT.splitlines(keepends=True)[0]
        + b"SHARED,2026-11-07,Practice bank,INR,20800,,P-01|P-02\n",
    ],
)
def test_no_credit_for_uncertain_bank_evidence(statement):
    assert first(statement=statement)["linked_amount"] is None


def test_multiple_payments_one_bill_once_each():
    changed = (
        BOOK.replace(b"INV-002", b"INV-001")
        .replace(b"Practice supplier 2", b"Practice supplier 1")
        .replace(b"33AABCL5678G1Z9", SUPPLIER)
    )
    start = changed.index(b'<VOUCHER VCHTYPE="Purchase">', changed.index(b"P-01"))
    changed = (
        changed[:start]
        + changed[changed.index(b'<VOUCHER VCHTYPE="Payment">', start) :]
    )
    item = first(book=changed)
    assert len(item["payments"]) == 2
    assert (
        item["linked_amount"] == "20800.00" and item["gross_less_linked"] == "-9000.00"
    )
    assert item["status"] == "review"


def test_combined_bill_keeps_both_references_visible_without_reusing_bank_rows():
    # A second payment includes the already matched bill and a different bill.
    payment = BOOK[
        BOOK.index(b'<VOUCHER VCHTYPE="Payment">') : BOOK.index(
            b"</VOUCHER>", BOOK.index(b"P-01")
        )
        + 10
    ]
    extra = (
        payment.replace(b"P-01", b"P-99")
        .replace(
            b"</BILLALLOCATIONS.LIST>",
            b"""</BILLALLOCATIONS.LIST>
    <BILLALLOCATIONS.LIST><NAME>INV-099</NAME><BILLTYPE>Agst Ref</BILLTYPE>
    <AMOUNT>-1800</AMOUNT></BILLALLOCATIONS.LIST>""",
        )
        .replace(
            b"<AMOUNT>-11800</AMOUNT>\n        </BILLALLOCATIONS.LIST>",
            b"<AMOUNT>-10000</AMOUNT>\n        </BILLALLOCATIONS.LIST>",
        )
    )
    book = BOOK.replace(b"</TALLYMESSAGE>", extra + b"</TALLYMESSAGE>")
    statement = STATEMENT + b"T-99,2026-11-06,Practice bank,INR,11800,,P-99\n"
    result = trace(book=book, statement=statement)
    item = result["items"][0]
    assert item["status"] == "review"
    assert item["linked_amount"] is None and item["conflicting_rows"] == [6]
    assert [b["id"] for b in result["unlinked"][0]["bank"]] == ["T-99"]
    assert [b["id"] for b in item["payments"][0]["bank"]] == ["T-01", "T-02"]


@pytest.mark.parametrize("seed", [73, 607])
def test_same_amount_and_invoice_numbers_across_100_suppliers(seed):
    """Independent labels. Reorder every input, including purchase and payment XML."""
    from random import Random

    rng = Random(seed)
    register, portal, vouchers, rows = [], [], [], []
    expected = {}
    block = BOOK.split(b"<TALLYMESSAGE>")[1].split(b'<VOUCHER VCHTYPE="Purchase">')[1]
    pair = (b'<VOUCHER VCHTYPE="Purchase">' + block).decode()
    for i in range(100):
        supplier = f"33TEST{i:09}"
        for role in ("exact", "tax", "absent", "short", "no_ref"):
            number = f"{role}-{i}"
            key = (supplier, role.upper())
            line = f"{supplier},{role},2026-11-05,10000,"
            register.append(line + "1800")
            if role != "absent":
                portal.append(line + ("1799.99" if role == "tax" else "1800"))
            linked = role not in {"short", "no_ref"}
            expected[key] = (
                "consistent" if role == "exact" else "review",
                "11800.00" if linked else None,
                {"tax": "0.01", "absent": None}.get(role, "0.00"),
            )
            xml = (
                pair.replace(SUPPLIER.decode(), supplier)
                .replace("INV-001", role)
                .replace("B-01", "B-" + number)
                .replace("P-01", "P-" + number)
                .replace("Practice supplier 1", "Firm " + str(i))
            )
            vouchers.extend(
                v + "</VOUCHER>" for v in xml.split("</VOUCHER>") if v.strip()
            )
            reference = "" if role == "no_ref" else "P-" + number
            amount = "11799.99" if role == "short" else "11800"
            rows.append(
                f"T-{number},2026-11-06,Practice bank,INR,{amount},,{reference}"
            )
    for batch in (register, portal, vouchers, rows):
        rng.shuffle(batch)
    header = "supplier_gstin,invoice_no,invoice_date,taxable_value,tax_amount\n"
    evidence = trace(
        (header + "\n".join(register)).encode(),
        (header + "\n".join(portal)).encode(),
        (
            "<ENVELOPE><TALLYMESSAGE>"
            + "".join(vouchers)
            + "</TALLYMESSAGE></ENVELOPE>"
        ).encode(),
        STATEMENT.splitlines(keepends=True)[0] + "\n".join(rows).encode(),
    )
    assert evidence["counts"] == {"consistent": 100, "review": 400}
    assert {
        (i["gstin"], i["invoice"]): (
            i["status"],
            i["linked_amount"],
            i["tax_difference"],
        )
        for i in evidence["items"]
    } == expected
    positions = []
    for item in evidence["items"]:
        for payment in item["payments"]:
            for b in payment["bank"]:
                positions.append(b["row"])
                assert rows[b["row"] - 2].endswith("," + payment["voucher"])
    assert len(positions) == len(set(positions)) == 400
