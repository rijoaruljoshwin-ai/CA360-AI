"""Labelled bank returns across suppliers who reuse identical invoice numbers."""

from collections import Counter
from decimal import Decimal
from random import Random
from xml.etree import ElementTree as ET

import pytest

from app.accounting import bank, invoice_trace, tally
from tests.test_bill_allocations import BOOK, PORTAL, REGISTER
from tests.test_payment_returns import HEADER

KINDS = (
    "clean",
    "unreferenced",
    "missing",
    "offset",
    "partial",
    "excess",
    "conflict",
    "ambiguous",
)


def transactions(n, kind):
    original = f"BANK-{n:05d}"
    yield original, -20800, f"PAY-{n}", ""
    if kind == "clean":
        return
    # Ignore similar-looking missing targets and opposite movements with no link.
    target = original.lower()
    if kind == "unreferenced":
        yield f"FREE-{n}", 20800, "", ""
    elif kind == "missing":
        yield f"RET-{n}", 500 + n, "", f"BANK-{n:06d}"
    elif kind == "offset":
        yield f"A-{n}", 100 + n, "", target
        yield f"B-{n}", 20700 - n, "", target
    elif kind == "partial":
        yield f"RET-{n}", 1000 + n, "", target
    elif kind == "excess":
        yield f"RET-{n}", 21000 + n, "", target
    elif kind == "conflict":
        yield f"RET-{n}", -(3000 + n), "", target
    elif kind == "ambiguous":
        yield f"RET-{n}", 4000 + n, "", target
        yield f"CHAIN-{n}", -(4000 + n), "", f"RET-{n}"
    else:
        raise AssertionError(kind)


@pytest.mark.parametrize("seed", [93, 444, 1439])
def test_return_evaluation(seed):
    rng = Random(seed)
    register, portal = REGISTER.decode().splitlines(), PORTAL.decode().splitlines()
    vouchers = [
        ET.tostring(v, encoding="unicode")
        for v in ET.fromstring(BOOK).find("TALLYMESSAGE")
    ]
    purchases, tax, books, statements = [], [], [], []
    shares, labels, amounts = {}, {}, {}
    for n in range(240):
        gstin = f"33DEMO{n:09d}"
        kind = KINDS[n % len(KINDS)]

        def identify(s, n=n, gstin=gstin):
            return (
                s.replace("33AAACV1234F1Z2", gstin)
                .replace("Practice supplier 1", f"Practice firm {n}")
                .replace("PAY-77", f"PAY-{n}")
                .replace("B-01", f"B1-{n}")
                .replace("B-02", f"B2-{n}")
            )

        books.extend(map(identify, vouchers))
        purchases.extend(map(identify, register[1:]))
        tax.extend(map(identify, portal[1:]))
        linked = kind in ("clean", "unreferenced", "missing")
        shares[gstin, "INV-001"] = "11800.00" if linked else None
        shares[gstin, "INV-002"] = "9000.00" if linked else None

        ids = set()
        for txn, amount, voucher, target in transactions(n, kind):
            if target or not linked:
                ids.add(txn)
            amounts[txn] = amount
            debit, credit = (-amount, "") if amount < 0 else ("", amount)
            day = 14 if voucher else 16 if txn.startswith("CHAIN-") else 15
            statements.append(
                f"{txn},2026-11-{day},Practice bank,INR,{debit},{credit},{voucher},{target}"
            )
        if ids:
            labels[frozenset(ids)] = (kind, sum(amounts[k] for k in ids))
    for rows in (books, statements, purchases, tax):
        rng.shuffle(rows)
    xml = (
        "<ENVELOPE><TALLYMESSAGE>" + "".join(books) + "</TALLYMESSAGE></ENVELOPE>"
    ).encode()
    report = bank.reconcile(
        HEADER + "\n".join(statements).encode(), tally.analyse(xml, "2026-11")
    )
    assert report["bank_rows"] == len(amounts)
    assert Decimal(report["bank_net"]) == sum(amounts.values())
    assert Counter(row["id"] for c in report["cases"] for row in c["bank"]) == Counter(
        amounts.keys()
    )
    groups = report["reversal_groups"]
    assert len(groups) == len(labels) == 180
    assert {
        frozenset(row["id"] for row in g["rows"]): (g["status"], Decimal(g["net"]))
        for g in groups
    } == labels
    result = invoice_trace.trace(
        "\n".join([register[0], *purchases]).encode(),
        "\n".join([portal[0], *tax]).encode(),
        xml,
        report,
    )
    assert len(result["items"]) == 480
    assert {
        (i["gstin"], i["invoice"]): i["linked_amount"] for i in result["items"]
    } == shares
    assert len(result["shared_payments"]) == 90
    assert len(result["unlinked"]) == 150
    assert result["shared_total"] == "1872000.00"
    assert all(
        i["tax_difference"] == "90.00"
        for i in result["items"]
        if i["invoice"] == "INV-002"
    )
