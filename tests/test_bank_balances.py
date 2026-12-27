"""Synthetic balance controls and independent arithmetic checks."""

import csv
import hashlib
import io
import json
from decimal import Decimal
from random import Random

import pytest

from app.accounting import bank, tally
from tests.test_bank import CSV, PERIOD, SAMPLES, XML

BALANCES = (SAMPLES / "synthetic_bank_balances_nov2026.csv").read_bytes()


def compare(raw=BALANCES, xml=XML):
    return bank.reconcile(raw, tally.analyse(xml, PERIOD))


def test_saved_movement_fingerprint_is_stable():
    # Computed on the November v1 fixtures at commit 4760f7e.
    report = compare(CSV)
    encoded = json.dumps(report, sort_keys=True, separators=(",", ":")).encode()
    assert (
        hashlib.sha256(encoded).hexdigest()
        == "146d038a3d467a5fdfd95653584bc545757bf1578d12116d2a7e4982c92daf16"
    )
    assert "balances" not in report and report["version"] == 1


def test_opening_gap_and_offsetting_differences_remain_visible():
    r = compare()
    assert r["version"] == 2
    assert r["exceptions"] == 4 and r["difference"] == "214.60"
    assert r["balances"] == {
        "status": "consistent",
        "bank_opening": "10000.00",
        "bank_closing": "13614.60",
        "books_opening": "10200.00",
        "books_closing": "13600.00",
        "opening_difference": "-200.00",
        "closing_difference": "14.60",
        "positive_case_total": "500.00",
        "negative_case_total": "-285.40",
        "books_expected_closing": "13600.00",
        "books_control_difference": "0.00",
    }
    assert r["cases"][0]["bank"][0]["running_balance"] == "-1800.00"
    cancelled = compare(BALANCES.replace(b"10200.00,13600.00", b"10214.60,13614.60"))
    assert cancelled["balances"]["closing_difference"] == "0.00"
    assert cancelled["exceptions"] == 4


@pytest.mark.parametrize(
    "value",
    [
        b"",
        b"-",
        b"--1",
        b"+1",
        b"1.234",
        b"NaN",
        b"1e5",
        b"=1+1",
        b"@A1",
        b"99999999999999999",
    ],
)
def test_malformed_balances_reject_the_whole_statement(value):
    with pytest.raises(bank.StatementError, match="signed INR decimals on CSV row 2"):
        compare(BALANCES.replace(b"10200.00", value))


@pytest.mark.parametrize(
    "old,new,reason",
    [
        (b"8200.00", b"8200.01", "row 3"),
        (b"15900.00", b"", "row 4"),
        (b"-1800.00", b"1800.00", "row 2"),
        (b"10000.00,13614.60", b"9999.99,13614.60", "row 2"),
        (b"13614.60,10200.00", b"13614.61,10200.00", "closing balance"),
        (b"8200.00,,,,", b"8200.00,,,0,", "row 3"),
        (b"2026-11-06", b"2026-11-03", "posting order"),
        (b"running_balance", b"closing", "template"),
        (b"balance,bank_opening", b"balance,bank_closing", "template"),
    ],
)
def test_control_failures_identify_bad_records(old, new, reason):
    with pytest.raises(bank.StatementError, match=reason):
        compare(BALANCES.replace(old, new, 1))


def test_repeated_and_missing_postings_cannot_silently_change_the_balance():
    rows = BALANCES.splitlines(keepends=True)
    for changed in [rows[:2] + rows[3:], rows[:3] + rows[2:]]:
        with pytest.raises(bank.StatementError, match="Running balance"):
            compare(b"".join(changed))


def test_reverse_order_preserves_physical_evidence_rows():
    rows = list(csv.reader(io.StringIO(BALANCES.decode())))
    header, *data = rows
    data[0][-4:], data[-1][-4:] = data[-1][-4:], data[0][-4:]
    stream = io.StringIO()
    csv.writer(stream).writerows([header, *reversed(data)])
    r = compare(stream.getvalue().encode("utf-8-sig"))
    assert r["balances"] == compare()["balances"]
    assert r["counts"] == compare()["counts"]
    by_id = {b["id"]: b for c in r["cases"] for b in c["bank"]}
    assert by_id["DEMO-001"]["row"] == 8
    assert by_id["DEMO-002"]["running_balance"] == "8200.00"


def test_mismatch_is_distinct_from_incomplete_books():
    altered = compare(BALANCES.replace(b"13600.00", b"13599.99"))["balances"]
    assert altered["status"] == "books_mismatch"
    assert altered["closing_difference"] == "14.61"
    assert altered["books_control_difference"] == "-0.01"
    assert altered["books_expected_closing"] == "13600.00"
    incomplete = compare(xml=XML.replace(b"Office cash", b"Practice bank"))["balances"]
    assert incomplete["status"] == "incomplete"
    assert incomplete["closing_difference"] == "14.60"
    for key in (
        "books_expected_closing",
        "books_control_difference",
        "positive_case_total",
        "negative_case_total",
    ):
        assert incomplete[key] is None


def test_zero_and_overdraft_balances_are_known():
    header = BALANCES.splitlines(keepends=True)[0]
    row = b"A,2026-11-04,Practice bank,INR,,317.88,,0,-317.88,0,-3400.00,0.00\n"
    b = compare(header + row)["balances"]
    assert b["status"] == "consistent"
    assert b["bank_closing"] == b["books_closing"] == b["closing_difference"] == "0.00"
    assert b["opening_difference"] == "3082.12"


def test_ten_thousand_rows_and_large_signed_balances_match_decimal_oracle():
    rng = Random(310)
    running = initial = Decimal("9007199254740991.33")
    rows = [BALANCES.splitlines(keepends=True)[0]]
    for i in range(10000):
        amount = Decimal(rng.randint(1, 9999999)) / 100
        if i % 2:
            amount = -amount
        running += amount
        debit, credit = (f"{-amount:.2f}", "") if amount < 0 else ("", f"{amount:.2f}")
        rows.append(
            f"X{i},2026-11-10,Practice bank,INR,{debit},{credit},,{running:.2f},,,,\n".encode()
        )
    rows[1] = rows[1].replace(b",,,,", f",{initial},{running},-5000,-1600".encode())
    r = compare(b"".join(rows))
    b = r["balances"]
    assert b["status"] == "consistent"
    assert Decimal(r["bank_net"]) == running - initial
    assert Decimal(b["closing_difference"]) == running + 1600
    deltas = [Decimal(c["difference"]) for c in r["cases"]]
    assert Decimal(b["positive_case_total"]) == sum(d for d in deltas if d > 0)
    assert Decimal(b["negative_case_total"]) == sum(d for d in deltas if d < 0)


def same_day_latest_first():
    return BALANCES.splitlines(keepends=True)[0] + (
        b"LAST,2026-11-04,Practice bank,INR,15.00,,,5.00,-5.00,5.00,-3400.00,0.00\n"
        b"MIDDLE,2026-11-04,Practice bank,INR,,10.00,,20.00,,,,\n"
        b"FIRST,2026-11-04,Practice bank,INR,,15.00,,10.00,,,,\n"
    )


def test_reversed_day_retains_original_csv_evidence():
    report = compare(same_day_latest_first())
    assert report["balances"]["status"] == "consistent"
    assert report["bank_net"] == "10.00"
    entries = {
        b["id"]: (b["row"], b["running_balance"])
        for c in report["cases"]
        for b in c["bank"]
    }
    assert entries == {
        "FIRST": (4, "10.00"),
        "MIDDLE": (3, "20.00"),
        "LAST": (2, "5.00"),
    }


@pytest.mark.parametrize(
    "old,new",
    [
        (b",20.00,", b",20.01,"),
        (b",-5.00,5.00,", b",-5.01,5.00,"),
        (b",-5.00,5.00,", b",-5.00,5.01,"),
        (b"MIDDLE,2026-11-04", b"MIDDLE,2026-11-05"),
    ],
)
def test_reversed_day_still_needs_a_complete_chain(old, new):
    raw = same_day_latest_first()
    assert old in raw
    with pytest.raises(bank.StatementError):
        compare(raw.replace(old, new))


def test_same_day_never_reorders_individual_postings():
    header, last, middle, first = same_day_latest_first().splitlines(keepends=True)
    with pytest.raises(bank.StatementError):
        compare(header + last + first + middle)


def test_equal_end_balances_do_not_hide_a_valid_reverse_chain():
    # First and last physical balances both equal closing. Only the reversed
    # order satisfies every running balance, including the one in the middle.
    raw = BALANCES.splitlines(keepends=True)[0] + (
        b"L,2026-11-04,Practice bank,INR,10.00,,,15.00,0,15.00,-3400,0\n"
        b"M,2026-11-04,Practice bank,INR,,10.00,,25.00,,,,\n"
        b"F,2026-11-04,Practice bank,INR,,15.00,,15.00,,,,\n"
    )
    assert compare(raw)["balances"]["bank_closing"] == "15.00"
