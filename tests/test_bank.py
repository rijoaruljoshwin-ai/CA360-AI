"""Reconciliation examples use synthetic vouchers and statements exclusively."""

from collections import Counter
from decimal import Decimal
from pathlib import Path
from random import Random

import pytest

from app.accounting import bank, tally

SAMPLES = Path(__file__).resolve().parents[1] / "sample_data"
CSV = (SAMPLES / "synthetic_bank_nov2026.csv").read_bytes()
XML = (SAMPLES / "synthetic_daybook_nov2026.xml").read_bytes()
PERIOD = "2026-11"
HEADER = CSV.splitlines()[0] + b"\n"


def record(
    tid="B1",
    day="03",
    debit="11800",
    credit="",
    ref="PV-15",
    ledger="Practice bank",
    currency="INR",
):
    return f"{tid},2026-11-{day},{ledger},{currency},{debit},{credit},{ref}\n".encode()


def run(body, xml=XML):
    return bank.reconcile(HEADER + body, tally.analyse(xml, PERIOD))


def test_golden_and_conservation():
    r = bank.reconcile(CSV, tally.analyse(XML, PERIOD))
    assert r["counts"] == {
        "matched": 1,
        "split": 1,
        "partial": 1,
        "bank_only": 1,
        "duplicate": 2,
    }
    assert r["bank_rows"] == 7 and r["book_rows"] == 3 and r["exceptions"] == 4
    assert (r["bank_net"], r["books_net"], r["difference"]) == (
        "3614.60",
        "3400.00",
        "214.60",
    )
    cases = r["cases"]
    assert sorted(row["row"] for c in cases for row in c["bank"]) == list(range(2, 9))
    assert sorted(row["row"] for c in cases for row in c["books"]) == [3, 4, 5]
    assert cases[0]["books"][0]["lines"] == [2]
    assert cases[0]["bank"][0]["amount"] == "-11800.00"
    assert cases[1]["books"][0]["amount"] == "17700.00"
    assert cases[2]["difference"] == "500.00"
    assert sum(Decimal(c["difference"]) for c in cases) == Decimal("214.60")


@pytest.mark.parametrize(
    "bad",
    [
        b"",
        HEADER,
        b"wrong\n" + record(),
        HEADER + b"\xff",
        HEADER + record(tid="a\x00b"),
        HEADER + record(currency="USD"),
        HEADER + record(day="31"),
        HEADER + record(day="1"),
        HEADER + record().replace(b"2026-11", b"2026-10"),
        HEADER + record(ledger=""),
        HEADER + record(ledger="Another bank"),
        HEADER + record() + record(ledger="Other"),
        HEADER + record(tid="=SUM(A1)"),
        HEADER + record(ref="=SUM(A1)"),
        HEADER + record(ref="pv-15|PV-15"),
        HEADER + record(ref="|X"),
        HEADER + record(ref="|".join(map(str, range(9)))),
        HEADER + record(credit="12"),
        HEADER + record(debit=""),
        HEADER + record(debit="-1"),
        HEADER + record(debit="00"),
        HEADER + record(debit="0.001"),
        HEADER + record(debit="NaN"),
        HEADER + record(debit="1e2"),
        HEADER + record(debit="1,000"),
        HEADER + record(debit="99999999999999999"),
        HEADER + record() + b'"unterminated',
        HEADER + record(ledger='"Practice\nbank"'),
        HEADER + record(tid="x" * 641),
        b"x" * (bank.MAX_BYTES + 1),
    ],
    ids=lambda data: "oversize" if len(data) > 500 else None,
)
def test_bad_statement_fails_whole_batch(bad):
    with pytest.raises(bank.StatementError):
        bank.reconcile(bad, tally.analyse(XML, PERIOD))


@pytest.mark.parametrize(
    "kwargs,status,delta",
    [
        ({"day": "06", "ref": "pv-15"}, "matched", "0.00"),
        ({"day": "07"}, "conflict", "0.00"),
        ({"debit": "0", "credit": "11800"}, "conflict", "23600.00"),
        ({"debit": "11799.99"}, "partial", "0.01"),
        ({"debit": "11800.01"}, "excess", "-0.01"),
        ({"ref": "PV-15|MISSING"}, "conflict", "0.00"),
        ({"ref": "Other"}, "bank_only", "-11800.00"),
        ({"ref": ""}, "candidate", "0.00"),
        ({"ref": "", "day": "04"}, "bank_only", "-11800.00"),
    ],
)
def test_conservative_linkage(kwargs, status, delta):
    r = run(record(**kwargs))
    case = next(c for c in r["cases"] if c["bank"])
    assert (case["status"], case["difference"]) == (status, delta)
    assert r["counts"].get("matched", 0) == int(status == "matched")


def test_single_payment_for_two_vouchers():
    r = run(record(ref="PV-15|C-01", debit="14300"))
    assert r["counts"] == {"split": 1, "books_only": 1}
    assert r["cases"][0]["difference"] == "0.00"


def test_overlapping_groups_cannot_reuse_posting():
    lines = [record(tid="B1", ref="PV-15|C-01", debit="14300"), record(tid="B2")]
    for group in (lines, lines[::-1]):
        r = run(b"".join(group))
        assert r["counts"] == {"ambiguous": 1, "books_only": 1}
        assert len(r["cases"][0]["books"]) == 2


def test_same_id_different_refs_and_different_id_same_details():
    rows = record() + record(tid="b1", ref="C-01", debit="2500")
    assert run(rows)["counts"] == {"duplicate": 2, "books_only": 1}
    r = run(record(tid="001", debit="5900") + record(tid="002", debit="5900"))
    assert r["counts"] == {"duplicate": 1, "books_only": 2}
    assert len(r["cases"][0]["bank"]) == 2
    assert r["cases"][0]["difference"] == "0.00" and r["exceptions"] == 3


def test_duplicate_in_books_total_unavailable():
    xml = XML.replace(b"Office cash", b"Practice bank")
    r = run(record(ref="PV-16", debit="340"), xml)
    assert r["unvalued"] == 3 and r["difference"] is None
    assert r["counts"]["book_review"] == 2
    assert all(
        c["difference"] is None for c in r["cases"] if c["status"] == "book_review"
    )


def test_tie_voucher_number_across_types_and_no_reference_collision():
    xml = XML.replace(b"C-01", b"PV-15")
    assert run(record(), xml)["counts"]["ambiguous"] == 1
    xml = XML.replace(b"2500.00", b"11800.00").replace(b"20261105", b"20261103")
    assert run(record(ref=""), xml)["counts"]["ambiguous"] == 1


def test_ledger_line_is_evidence_not_whole_voucher_and_cancelled_are_excluded():
    xml = XML.replace(
        b"<AMOUNT>11800.00</AMOUNT>\n            </ALLLEDGERENTRIES.LIST>\n          </VOUCHER>",
        b"<AMOUNT>10800.00</AMOUNT></ALLLEDGERENTRIES.LIST>"
        b"<ALLLEDGERENTRIES.LIST><LEDGERNAME>Other</LEDGERNAME><ISDEEMEDPOSITIVE>No</ISDEEMEDPOSITIVE>"
        b"<AMOUNT>1000</AMOUNT></ALLLEDGERENTRIES.LIST></VOUCHER>",
    )
    assert run(record(debit="10800"), xml)["counts"]["matched"] == 1
    cancelled = XML.replace(
        b"<VOUCHERNUMBER>PV-15", b"<ISCANCELLED>Yes</ISCANCELLED><VOUCHERNUMBER>PV-15"
    )
    assert run(record(), cancelled)["counts"] == {"bank_only": 1, "books_only": 2}


def test_10000_rows_exact_decimal_control_and_shuffle():
    rng = Random(929)
    amounts = [Decimal(rng.randint(1, 999999999999)) / 100 for _ in range(9999)]
    amounts.append(Decimal("9999999999999999.99"))
    lines = [
        record(tid=f"D-{n}", debit=f"{amt:.2f}", ref="")
        for n, amt in enumerate(amounts)
    ]
    expected = -sum(amounts)
    counts = None
    for _ in range(2):
        rng.shuffle(lines)
        r = bank.reconcile(
            b"\xef\xbb\xbf" + HEADER + b"".join(lines), tally.analyse(XML, PERIOD)
        )
        assert Decimal(r["bank_net"]) == expected
        assert Decimal(r["difference"]) == expected - Decimal(3400)
        assert sum(Decimal(c["difference"]) for c in r["cases"]) == Decimal(
            r["difference"]
        )
        current = Counter(c["status"] for c in r["cases"])
        assert counts is None or counts == current
        counts = current
    with pytest.raises(bank.StatementError, match="10,000"):
        run(b"".join(lines) + record())


def test_zero_net_difference_is_not_proof_of_agreement():
    r = run(
        record(tid="X1", debit="11700")
        + record(tid="X2", day="05", ref="C-01", debit="2600")
        + record(tid="X3", day="04", ref="RV-19", debit="", credit="17700")
    )
    assert r["difference"] == "0.00"
    assert r["exceptions"] == 2
    assert r["counts"] == {"partial": 1, "excess": 1, "matched": 1}


def test_split_receipts_leave_one_paise_and_keep_both_source_rows():
    r = run(
        record(tid="X1", day="04", ref="RV-19", debit="", credit="10000")
        + record(tid="X2", day="05", ref="rv-19", debit="", credit="7699.99")
    )
    assert r["counts"] == {"partial": 1, "books_only": 2}
    partial = next(c for c in r["cases"] if c["status"] == "partial")
    assert partial["difference"] == "-0.01"
    assert [x["row"] for x in partial["bank"]] == [2, 3]
    assert [x["id"] for x in partial["books"]] == ["RV-19"]
