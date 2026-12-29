"""Synthetic cheque evidence must constrain both monthly and multi-month matching."""

from copy import deepcopy
from decimal import Decimal
from random import Random

import pytest

from app.accounting import bank, bank_periods, tally
from tests.test_bank_periods import MONTHS, fixture_files, item, source
from tests.test_bank_periods_evaluation import voucher

XML, _ = fixture_files("dec2026")
HEADER = b"transaction_id,date,ledger,currency,debit,credit,voucher_refs\n"
EXACT = b"TX1,2026-12-30,Practice bank,INR,6200,,CH-101\n"
SPLIT = EXACT.replace(b"6200", b"2000") + EXACT.replace(b"TX1", b"TX2").replace(
    b"6200", b"4200"
)
TOGETHER = EXACT.replace(b"6200", b"7400").replace(b"CH-101", b"CH-101|CH-102")


def run(xml=XML, rows=EXACT):
    daybook = tally.analyse(xml, "2026-12")
    original = deepcopy(daybook)
    report = bank.reconcile(HEADER + rows, daybook)
    assert daybook == original
    case = next(c for c in report["cases"] if c["bank"])
    return report, case


@pytest.mark.parametrize(
    "xml,rows,expected",
    [
        (XML.replace(b"000321", b""), EXACT, "incomplete"),
        (XML.replace(b"000322", b"000321"), EXACT, "reused"),
        (
            XML.replace(b"000322", b"000321").replace(
                b"20261231</INSTRUMENTDATE>", b"invalid</INSTRUMENTDATE>"
            ),
            EXACT,
            "reused",
        ),
        (
            XML.replace(b"20261230</INSTRUMENTDATE>", b"20261231</INSTRUMENTDATE>"),
            EXACT.replace(b"12-30", b"12-31"),
            "date",
        ),
        (XML, EXACT.replace(b"12-30", b"12-29"), "date"),
        (XML, SPLIT, "single debit"),
        (XML, TOGETHER, "single debit"),
        (
            XML.replace(b"000321", b"=000321"),
            EXACT.replace(b"CH-101", b""),
            "incomplete",
        ),
    ],
    ids=[
        "missing",
        "reused",
        "reused-incomplete",
        "postdated",
        "early-debit",
        "split",
        "grouped",
        "unnumbered-debit",
    ],
)
def test_zero_difference_is_not_sufficient_cheque_evidence(xml, rows, expected):
    report, case = run(xml, rows)
    assert case["difference"] == "0.00"
    assert case["status"] in {"conflict", "ambiguous"}
    assert expected in case["reason"].lower() and "cheque" in case["reason"].lower()
    assert report["exceptions"] == len(report["cases"])
    assert sorted(r["row"] for c in report["cases"] for r in c["bank"]) == list(
        range(2, report["bank_rows"] + 2)
    )
    assert sorted(r["row"] for c in report["cases"] for r in c["books"]) == [1, 2, 3, 4]


def test_exact_reference_and_ordinary_splits_are_preserved():
    assert run()[1]["status"] == "matched"
    assert run(rows=EXACT.replace(b"CH-101", b""))[1]["status"] == "candidate"
    ordinary = XML.replace(b"Cheque", b"Transfer")
    assert run(ordinary, SPLIT)[1]["status"] == "split"
    assert run(ordinary, TOGETHER)[1]["status"] == "split"
    assert run(rows=EXACT.replace(b"6200", b"6199.99"))[1]["status"] == "partial"
    assert run(rows=EXACT + EXACT)[1]["status"] == "duplicate"


def test_cheque_number_scope_excludes_other_ledgers_and_cancelled_vouchers():
    same = XML.replace(b"000322", b"000321")
    start = same.index(b"CH-102")
    left, right = same[:start], same[start:]
    assert (
        run(left + right.replace(b"Practice bank", b"Second bank"))[1]["status"]
        == "matched"
    )
    assert (
        run(
            left
            + right.replace(
                b"</VOUCHERNUMBER>",
                b"</VOUCHERNUMBER><ISCANCELLED>Yes</ISCANCELLED>",
                1,
            )
        )[1]["status"]
        == "matched"
    )


def altered(index, old, new):
    raw, statement = fixture_files(MONTHS[index][0])
    assert old in statement
    return source(*MONTHS[index], (raw, statement.replace(old, new, 1)))


def test_an_earlier_reference_prevents_a_false_later_candidate():
    first = altered(0, b"35.40,,,", b"35.40,,CH-101,")
    report = bank_periods.compare([first, source(*MONTHS[1]), source(*MONTHS[2])])
    target = item(report, "CH-101")
    assert target["status"] == "ambiguous" and target["candidate_balance"] is None
    assert target["earlier"][0]["id"] == "DEMO-005"
    assert target["later"][0]["id"] == "JAN-01"
    assert target["outstanding"] == "-6200.00"
    assert target["original_bank"] == []


@pytest.mark.parametrize(
    "ref,period,status,ids",
    [
        (b"pv-15", "2026-11", "matched", ["DEMO-001"]),
        (b"RV-19", "2026-11", "split", ["DEMO-002", "DEMO-003"]),
        (b"JAN-10", "2027-01", "matched", ["JAN-03"]),
    ],
)
def test_referenced_again_outside_matched_month_is_not_an_outstanding_amount(
    ref, period, status, ids
):
    december = altered(1, b",C-01,", b"," + ref + b",")
    months = [source(*MONTHS[0]), december, source(*MONTHS[2])]
    before = deepcopy(months)
    report = bank_periods.compare(months)
    assert months == before
    assert len(report["reference_alerts"]) == 1
    warning = report["reference_alerts"][0]
    assert warning["voucher"].casefold() == ref.decode().casefold()
    assert warning["period"] == period and warning["source_status"] == status
    assert [r["id"] for r in warning["matched_bank"]] == ids
    assert [(r["id"], r["row"]) for r in warning["outside"]] == [("DEC-01", 2)]
    assert warning["voucher"] not in {r["voucher"] for r in report["items"]}
    assert report["bridge"]["closing"] == "14.60"
    assert sum(r["count"] for r in report["ageing"]) == 4


def test_shared_external_reference_has_two_warnings_and_no_applied_allocation():
    december = altered(1, b",C-01,", b",PV-15|RV-19,")
    report = bank_periods.compare([source(*MONTHS[0]), december])
    warnings = report["reference_alerts"]
    assert {r["voucher"] for r in warnings} == {"PV-15", "RV-19"}
    assert all(r["outside"][0]["id"] == "DEC-01" for r in warnings)
    assert item(report, "C-01")["status"] == "open"


def test_reference_substrings_and_unrelated_rows_do_not_change_existing_evidence():
    december = altered(1, b",C-01,", b",PV-150,")
    report = bank_periods.compare([source(*MONTHS[0]), december])
    assert "reference_alerts" not in report
    assert all("earlier" not in i for i in report["items"])


@pytest.mark.parametrize(
    "book,ref", [("Straße", "STRASSE"), ("K1", "K1"), ("ﬃ", "FFI")]
)
def test_unicode_expansion_cannot_supply_an_ascii_reference(book, ref):
    xml = XML.replace(b"CH-101", book.encode())
    rows = EXACT.replace(b"CH-101", ref.encode())
    report, case = run(xml, rows)
    assert case["status"] == "bank_only"
    assert any(
        c["status"] == "books_only" and c["books"][0]["id"] == book
        for c in report["cases"]
    )
    with pytest.raises(bank.StatementError, match="voucher numbers"):
        run(
            XML.replace(b"CH-101", ref.encode()),
            EXACT.replace(b"CH-101", book.encode()),
        )
    december = source(*MONTHS[1], (xml, fixture_files("dec2026")[1]))
    january = altered(2, b"CH-101", ref.encode())
    target = item(bank_periods.compare([december, january]), book)
    assert target["status"] == "open" and not target["later"]


def test_ascii_case_variants_still_match_but_leading_zeroes_are_distinct():
    assert run(rows=EXACT.replace(b"CH-101", b"ch-101"))[1]["status"] == "matched"
    assert run(rows=EXACT.replace(b"CH-101", b"ch-0101"))[1]["status"] == "bank_only"


def test_unverified_cheque_hints_never_leave_parser():
    xml = XML.replace(b"000321", b"UNVERIFIED99").replace(
        b"20261230</INSTRUMENTDATE>", b"bad</INSTRUMENTDATE>"
    )
    result = tally.analyse(xml, "2026-12")
    assert "UNVERIFIED99" not in str(result).upper()
    assert result["rows"][2]["lines"][1]["cheque"] == {"incomplete": True}
    assert "_cheque" not in str(run(xml)[0])


@pytest.mark.parametrize("reverse", [False, True])
def test_balanced_month_does_not_hide_individual_exceptions(reverse):
    rng = Random(20261230)
    vouchers, entries, expected = [], [], {}
    penny = Decimal("0.01")
    for group in range(100):
        face = Decimal(rng.randrange(301, 1_000_000)) * penny
        split = (1, face - 1)
        for role, kind, amounts, status, difference in [
            ("exact", "cheque", (face,), "matched", "0.00"),
            ("early", "cheque", (face,), "conflict", "0.00"),
            ("parts", "cheque", split, "conflict", "0.00"),
            ("blank", "invalid", (face,), "ambiguous", "0.00"),
            ("reuseA", "cheque", (face,), "ambiguous", "0.00"),
            ("reuseB", "cheque", (face,), "ambiguous", "0.00"),
            ("transfer", "payment", (face,), "matched", "0.00"),
            ("instalments", "payment", split, "split", "0.00"),
            ("short", "cheque", (face - penny,), "partial", "0.01"),
            ("over", "cheque", (face + penny,), "excess", "-0.01"),
        ]:
            key = f"{role}-{group}"
            number = f"DUPE{group}" if role.startswith("reuse") else f"N{key}"
            vouchers.append(voucher(key, -face, kind, number))
            expected[key] = (status, difference)
            day = 29 if role == "early" else 30
            for index, amount in enumerate(amounts):
                entries.append(
                    f"T{key}-{index},2026-12-{day},Practice bank,INR,{amount:.2f},,{key}\n"
                )

    rng.shuffle(vouchers)
    rng.shuffle(entries)
    if reverse:
        vouchers.reverse()
        entries.reverse()
    xml = "<ENVELOPE><TALLYMESSAGE>" + "".join(vouchers) + "</TALLYMESSAGE></ENVELOPE>"
    daybook = tally.analyse(xml.encode(), "2026-12")
    report = bank.reconcile(HEADER + "".join(entries).encode(), daybook)
    cases = report["cases"]
    assert report["difference"] == "0.00"
    assert report["exceptions"] == 700
    assert len(cases) == len(expected) == 1000
    assert {
        c["books"][0]["id"]: (c["status"], c["difference"]) for c in cases
    } == expected
    assert sorted(r["row"] for c in cases for r in c["bank"]) == list(range(2, 1202))
    assert sorted(r["row"] for c in cases for r in c["books"]) == list(range(1, 1001))
    for case in cases:
        key = case["books"][0]["id"]
        for row in case["bank"]:
            assert entries[row["row"] - 2].rstrip().endswith("," + key)
