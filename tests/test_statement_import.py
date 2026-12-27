"""Synthetic original CSVs only. Expectations are independent template results."""

import hashlib
import json
from copy import deepcopy

import pytest

from app.accounting import statement_import as adapter
from tests.test_bank import PERIOD, SAMPLES, XML, bank, tally
from tests.test_bank_balances import BALANCES, compare

ORIGINAL = (SAMPLES / "synthetic_statement_export_nov2026.csv").read_bytes()
BOOK = tally.analyse(XML, PERIOD)
BASIC = b"Date,UTR,Debit,Credit,Remarks\n03/11/2026,000021,11800,,PV-15\n"


def settings(raw=ORIGINAL):
    info = adapter.columns(raw, BOOK)
    return {
        "version": 1,
        "source_sha256": info["source_sha256"],
        "ledger": "Practice bank",
        "currency": "INR",
        "date_format": "DD/MM/YYYY",
        "columns": info["suggestions"],
        "balances": {
            "bank_opening": "10,000",
            "bank_closing": "13614.60",
            "books_opening": "10200.00",
            "books_closing": "13600.00",
        }
        if "running_balance" in info["suggestions"]
        else {},
    }


def imported(raw, opts=None):
    data, proof = adapter.convert(
        raw, BOOK, opts if opts is not None else settings(raw)
    )
    return bank.reconcile(data, BOOK), proof


def test_full_equivalence_and_row_evidence():
    raw = b"\xef\xbb\xbf" + ORIGINAL.replace(b"\n", b"\r\n")
    opts = settings(raw)
    pristine = deepcopy(opts)
    summary = adapter.columns(raw, BOOK)
    assert summary["row_count"] == 7 and "Synthetic fee" not in json.dumps(summary)
    assert summary["source_sha256"] == hashlib.sha256(raw).hexdigest()
    result, proof = imported(raw, opts)
    assert opts == pristine
    assert result == compare(BALANCES)
    assert proof["columns"]["debit"] == {"heading": "Withdrawal Amt.", "index": 4}
    assert proof["ignored_columns"] == 1
    assert (
        proof["mapping_sha256"]
        == hashlib.sha256(adapter.encode_options(opts)).hexdigest()
    )
    assert proof["normalized_sha256"] == imported(ORIGINAL)[1]["normalized_sha256"]


@pytest.mark.parametrize(
    "printed,fmt",
    [
        (b"2026-11-03", "YYYY-MM-DD"),
        (b"03/11/2026", "DD/MM/YYYY"),
        (b"03-11-2026", "DD-MM-YYYY"),
    ],
)
def test_preserve_leading_zeroes_never_match_narration(printed, fmt):
    raw = BASIC.replace(b"03/11/2026", printed)
    opts = settings(raw)
    opts["date_format"] = fmt
    run, proof = imported(raw, opts)
    assert run["version"] == 1 and "balances" not in run
    only = next(c for c in run["cases"] if c["bank"])
    assert only["status"] == "candidate"
    assert only["bank"][0]["id"] == "000021" and only["bank"][0]["refs"] == ""
    assert "voucher_refs" not in proof["columns"]


@pytest.mark.parametrize(
    "amount,expected",
    [
        ("1,23,456.78", "123456.78"),
        ("123,456.78", "123456.78"),
        ("12,34,56,789.01", "123456789.01"),
        ("0.01", "0.01"),
        ("9,00,71,99,25,47,40,991.33", "9007199254740991.33"),
    ],
)
def test_grouping_is_exact(amount, expected):
    raw = BASIC.replace(b"11800", f'"{amount}"'.encode())
    assert imported(raw)[0]["bank_net"] == "-" + expected


@pytest.mark.parametrize(
    "amount",
    [
        "12,34",
        "1,2,345",
        "11,,800",
        "1,23,45",
        "-1",
        "0",
        "2.001",
        "2.",
        "2e3",
        "₹200",
        "NaN",
        "=100",
        "+100",
        "1 000",
        "10000000000000000",
    ],
)
def test_reject_malformed_debits(amount):
    with pytest.raises(bank.StatementError):
        imported(BASIC.replace(b"11800", f'"{amount}"'.encode()))


@pytest.mark.parametrize(
    "patch",
    [
        {"columns": {}},
        {"columns": []},
        {"version": True},
        {"version": 2},
        {"currency": "USD"},
        {"ledger": "Other bank"},
        {"ledger": []},
        {"date_format": "MM/DD/YYYY"},
        {"balances": {}},
        {"balances": []},
        {"date_format": {}},
        {"additional": "x"},
        {"source_sha256": "0" * 64},
    ],
)
def test_invalid_settings(patch):
    with pytest.raises(bank.StatementError):
        imported(ORIGINAL, {**settings(), **patch})


@pytest.mark.parametrize(
    "key,value",
    [
        ("debit", True),
        ("debit", -1),
        ("credit", 99),
        ("debit", 4),
        ("debit", "3"),
        ("currency", None),
        ("running_balance", None),
        ("voucher_refs", 1),
        ("transaction_id", None),
        ("extra", 1),
        ("date", []),
        ("voucher_refs", {}),
    ],
)
def test_invalid_column_choices(key, value):
    opts = settings()
    if value is None:
        del opts["columns"][key]
    else:
        opts["columns"][key] = value
    with pytest.raises(bank.StatementError):
        imported(ORIGINAL, opts)


def test_reject_swapped_columns_and_wrong_reference():
    opts = settings()
    opts["columns"].update(debit=4, credit=3)
    with pytest.raises(bank.StatementError, match="conflict"):
        imported(ORIGINAL, opts)
    raw = ORIGINAL.replace(b"Voucher No", b"Cheque No")
    opts = settings(raw)
    assert "voucher_refs" not in opts["columns"]
    opts["columns"]["voucher_refs"] = 7
    with pytest.raises(bank.StatementError, match="explicit voucher"):
        imported(raw, opts)


@pytest.mark.parametrize(
    "raw",
    [
        BASIC.replace(b"03/11", b"11/03"),
        BASIC.replace(b"03/11", b"31/11"),
        BASIC.replace(b"03/11", b"03-11"),
        BASIC.replace(b"11800,,", b"11800,1,"),
        BASIC.replace(b"UTR", b" DATE "),
        BASIC.replace(b"UTR", b""),
        BASIC.replace(b"000021", b"=X"),
        BASIC.replace(b"PV-15", b'"a\nb"'),
        BASIC.replace(b"PV-15", b"x" * 641),
        BASIC.replace(b"PV-15", b"\xff"),
        BASIC.replace(b"PV-15", b"X,Y"),
        BASIC.replace(b"PV-15", b"\x00"),
        b"",
        b"a,b,c,d\n",
        b"a,b,c,d\n" + b"a,b,c,d\n" * 10001,
        b"x" * (bank.MAX_BYTES + 1),
        ORIGINAL.replace(b"INR", b"USD", 1),
        ORIGINAL.replace(b"8,200.00", b"8,200.01"),
        ORIGINAL.replace(b"Description", b"Account Number"),
        ORIGINAL.replace(b"Description", b"Ledger"),
        ORIGINAL.replace(b"Description", b"bank_opening"),
        BALANCES,
    ],
    ids=lambda v: f"input-{hashlib.sha256(v).hexdigest()[:6]}",
)
def test_invalid_input_rejects_entire_statement(raw):
    with pytest.raises(bank.StatementError):
        imported(raw)


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"[]",
        b"null",
        b'{"a":1,"a":2}',
        b'{"a":{"b":1,"b":2}}',
        b"\xff",
        b"[" * 1500,
        b" " * 4097,
    ],
    ids=lambda v: str(len(v)),
)
def test_strict_settings_payload(raw):
    with pytest.raises(bank.StatementError):
        adapter.decode_options(raw)
