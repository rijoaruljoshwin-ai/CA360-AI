"""Labelled, synthetic reconciliation exercise through XML and balance CSV ingestion.

The labels and expected amounts come from scenario construction, independently
of the matching code. All statements in a batch mix cases for the same ledger.
"""

import csv
import io
from collections import Counter
from decimal import Decimal
from random import Random

import pytest

from app.accounting import bank_periods
from tests.test_bank_periods import MONTHS, fixture_files, source

PAISE = Decimal("0.01")
BATCHES = 50


def scenarios(face):
    # Each tuple gives the instrument, December posting, initial allocation,
    # January transfers, expected disposition and possible remaining balance.
    small = Decimal("0.02")
    return {
        "exact": ("cheque", -face, 0, [-face], "candidate", 0),
        "open": ("cheque", -face, 0, [], "open", None),
        "no_reference": ("cheque", -face, 0, [-face], "open", None),
        "near_reference": ("cheque", -face, 0, [-face], "open", None),
        "missing_number": ("invalid", -face, 0, [-face], "ambiguous", None),
        "reissued": ("cheque", -face, 0, [-face], "ambiguous", None),
        "reused_id": ("payment", -face, -small, [-face + small], "ambiguous", None),
        "multi_ref": ("payment", -face, 0, [-face], "ambiguous", None),
        "duplicate": ("receipt", face, 0, [face, face], "ambiguous", None),
        "cheque_split": ("cheque", -face, 0, [-small, -face + small], "conflict", None),
        "cheque_short": ("cheque", -face, 0, [-face + PAISE], "conflict", None),
        "cheque_over": ("cheque", -face, 0, [-face - PAISE], "conflict", None),
        "reversal": ("receipt", face, 0, [face, -face], "conflict", None),
        "overpaid": ("receipt", face, small, [face - small + PAISE], "conflict", None),
        "receipt_split": ("receipt", face, 0, [small, face - small], "candidate", 0),
        "payment_split": ("payment", -face, 0, [-small, -face + small], "candidate", 0),
        "receipt_short": (
            "receipt",
            face,
            small,
            [face - small - PAISE],
            "partial",
            PAISE,
        ),
        "payment_short": (
            "payment",
            -face,
            -small,
            [-face + small + PAISE],
            "partial",
            -PAISE,
        ),
        "partial_closed": ("receipt", face, small, [face - small], "candidate", 0),
        "partial_open": ("receipt", face, small, [], "open", None),
    }


def voucher(key, signed, instrument, number):
    def entry(ledger, amount, detail=""):
        direction = "Yes" if amount < 0 else "No"
        return (
            f"<ALLLEDGERENTRIES.LIST><LEDGERNAME>{ledger}</LEDGERNAME>"
            f"<ISDEEMEDPOSITIVE>{direction}</ISDEEMEDPOSITIVE>"
            f"<AMOUNT>{amount:.2f}</AMOUNT>{detail}</ALLLEDGERENTRIES.LIST>"
        )

    detail = ""
    if instrument in {"cheque", "invalid"}:
        detail = (
            "<BANKALLOCATIONS.LIST><TRANSACTIONTYPE>Cheque</TRANSACTIONTYPE>"
            f"<INSTRUMENTNUMBER>{number if instrument == 'cheque' else ''}</INSTRUMENTNUMBER>"
            "<INSTRUMENTDATE>20261230</INSTRUMENTDATE>"
            f"<AMOUNT>{-signed:.2f}</AMOUNT></BANKALLOCATIONS.LIST>"
        )
    kind = "Payment" if signed < 0 else "Receipt"
    return (
        f'<VOUCHER VCHTYPE="{kind}"><DATE>20261230</DATE><VOUCHERNUMBER>{key}</VOUCHERNUMBER>'
        + entry("Synthetic clearing", signed)
        + entry("Practice bank", -signed, detail)
        + "</VOUCHER>"
    )


def statement(events, day, opening, books, closing_books, reverse):
    # Construct the full ledger with Decimal before reversing any physical rows.
    balance = opening
    records = []
    for tid, refs, signed in events:
        balance += signed
        debit, credit = (f"{-signed:.2f}", "") if signed < 0 else ("", f"{signed:.2f}")
        records.append(
            [
                tid,
                day,
                "Practice bank",
                "INR",
                debit,
                credit,
                refs,
                f"{balance:.2f}",
                "",
                "",
                "",
                "",
            ]
        )
    if reverse:
        records.reverse()
    records[0][-4:] = [f"{n:.2f}" for n in (opening, balance, books, closing_books)]
    out = io.StringIO(newline="")
    csv.writer(out).writerows(records)
    header = fixture_files("jan2027")[1].splitlines(keepends=True)[0]
    return (
        header + out.getvalue().encode(),
        balance,
        {r[0]: i for i, r in enumerate(records, 2)},
    )


@pytest.mark.parametrize(
    "reverse", [False, True], ids=["posting_order", "latest_first"]
)
def test_labelled_cross_month_settlements(reverse):
    rng = Random(360)
    vouchers, before, after = [], [], []
    expected = {}
    book_open = Decimal("-1500.01")
    bank_open = Decimal("-1400.00")
    book_close = book_open
    for group in range(BATCHES):
        # Include fractions beyond the exact integer paise range of binary64.
        face = (
            Decimal("90071992547409.93")
            if not group
            else Decimal(rng.randint(100, 99999999)) / 100
        )
        for name, (kind, amount, original, later, label, residual) in scenarios(
            face
        ).items():
            key = f"V-{name}-{group}"
            number = f"{len(vouchers):06d}" if name != "reissued" else "REPEAT"
            vouchers.append(voucher(key, amount, kind, number))
            book_close += amount
            first_id = f"D-{key}"
            if original:
                before.append((first_id, key, original))
            refs = {
                "no_reference": "",
                "near_reference": key + "a",
                "multi_ref": key + "|OTHER",
            }.get(name, key.lower())
            ids = []
            for i, value in enumerate(later):
                tid = first_id if name == "reused_id" else f"J-{key}-{i}"
                after.append((tid, refs, value))
                if label != "open":
                    ids.append(tid)
            expected[key] = (
                label,
                residual,
                amount - original,
                ids,
                first_id if original else None,
            )

    rng.shuffle(before)
    rng.shuffle(after)
    rng.shuffle(vouchers)
    xml = (
        "<ENVELOPE><TALLYMESSAGE>" + "".join(vouchers) + "</TALLYMESSAGE></ENVELOPE>"
    ).encode()
    dec, bank_mid, first_rows = statement(
        before, "2026-12-30", bank_open, book_open, book_close, reverse
    )
    jan_xml, _ = fixture_files("jan2027")
    # One ordinary January payment keeps both sides of that month populated.
    after.append(("J-ordinary", "JAN-10", Decimal("-350.00")))
    jan, bank_close, final_rows = statement(
        after, "2027-01-10", bank_mid, book_close, book_close - 350, reverse
    )
    result = bank_periods.compare(
        [source(*MONTHS[1], (xml, dec)), source(*MONTHS[2], (jan_xml, jan))]
    )
    assert result["continuity"]
    assert result["bridge"]["opening"] == "100.01"
    assert Decimal(result["bridge"]["closing"]) == bank_close - (book_close - 350)
    assert len(result["items"]) == len(expected) == 1000
    used = set()
    for item in result["items"]:
        key = item["voucher"]
        label, residual, outstanding, ids, first_id = expected.pop(key)
        assert item["status"] == label, key
        assert item["candidate_balance"] == (
            None if residual is None else f"{residual:.2f}"
        ), key
        assert item["outstanding"] == f"{outstanding:.2f}", key
        assert [r["row"] for r in item["original_bank"]] == (
            [first_rows[first_id]] if first_id else []
        ), key
        assert sorted((r["id"], r["row"]) for r in item["later"]) == sorted(
            (k, final_rows[k]) for k in ids
        ), key
        assert used.isdisjoint(ids), key
        used.update(ids)
    assert not expected
    assert result["counts"] == Counter(
        candidate=200, open=200, ambiguous=250, conflict=250, partial=100
    )
    assert len(result["repeated_ids"]) == BATCHES
