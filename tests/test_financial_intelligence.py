"""Golden and adversarial tests for normalized synthetic financial registers."""

import csv
import io
from decimal import Decimal
from pathlib import Path
from random import Random

import pytest

from app.accounting import financial_intelligence as fi

SAMPLE = (
    Path(__file__).resolve().parents[1]
    / "sample_data/synthetic_financial_register_apr2026.csv"
)
PERIOD = "2026-04"


def row(**changes):
    return {
        "transaction_id": "DEMO-1",
        "date": "2026-04-09",
        "kind": "sale",
        "currency": "INR",
        "base": "100.00",
        "cgst": "9.00",
        "sgst": "9.00",
        "igst": "0",
        "tds": "0",
        "tds_reference": "",
        "tds_event_date": "",
    } | changes


def register(*rows):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=fi.HEADERS)
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode()


def metrics(r):
    return {m["key"]: m["value"] for m in r["metrics"]}


def test_golden():
    r = fi.analyse(SAMPLE.read_bytes(), PERIOD)
    assert r["counts"] == {"included": 6, "review": 2, "excluded": 2}
    assert r["scope"] == "partial"
    assert metrics(r) == {
        "net_sales": "22000.00",
        "net_purchases": "5500.00",
        "expenses": "3500.00",
        "base_difference": "13000.00",
        "out_cgst": "810.00",
        "in_cgst": "720.00",
        "out_sgst": "810.00",
        "in_sgst": "720.00",
        "out_igst": "1440.00",
        "in_igst": "180.00",
        "tds_recorded": "270.00",
    }
    assert set(r["unavailable"]) == {
        "profit",
        "cash_flow",
        "gst_payable",
        "tds_payable",
        "income_tax_payable",
    }
    assert "legacy_tds_reference_after_transition" in r["rows"][6]["warnings"]
    assert "tds_event_date_unverified" in r["rows"][7]["warnings"]
    for metric in r["metrics"]:
        assert sum(Decimal(p["amount"]) for p in metric["contributions"]) == Decimal(
            metric["value"]
        )
        assert all(p["row"] < 10 for p in metric["contributions"])


@pytest.mark.parametrize(
    "field,value,issue",
    [
        ("date", "2026-04-31", "invalid_date"),
        ("date", "2026-05-01", "outside_selected_month"),
        ("date", "20260409", "invalid_date"),
        ("kind", "refund", "unsupported_kind"),
        ("currency", "USD", "unsupported_currency"),
        ("base", "", "invalid_base"),
        ("base", "-10", "invalid_base"),
        ("base", "1.001", "invalid_base"),
        ("base", "1e4", "invalid_base"),
        ("base", "NaN", "invalid_base"),
        ("base", "1,000", "invalid_base"),
        ("base", "12345678901234567", "invalid_base"),
        ("tds", "-1", "invalid_tds"),
        ("cgst", "", "invalid_cgst"),
        ("sgst", "=1+2", "invalid_sgst"),
        ("igst", "Infinity", "invalid_igst"),
        ("transaction_id", "=CMD()", "invalid_transaction_id"),
        ("tds", "10", "unsupported_tds_direction"),
    ],
)
def test_bad_rows_never_contribute(field, value, issue):
    r = fi.analyse(register(row(**{field: value})), PERIOD)
    assert r["scope"] == "no_valid_rows"
    assert issue in r["rows"][0]["problems"]
    assert all(m["value"] is None and not m["contributions"] for m in r["metrics"])
    if field == "currency":
        assert all(v is None for v in r["rows"][0]["amounts"].values())


def test_duplicate_invalid_peer_also_blocks_valid():
    r = fi.analyse(
        register(
            row(),
            row(transaction_id=" demo-1 ", base="oops"),
            row(transaction_id="DEMO-2", base="0", cgst="0", sgst="0"),
        ),
        PERIOD,
    )
    assert r["counts"] == {"included": 0, "review": 1, "excluded": 2}
    assert metrics(r)["net_sales"] == "0.00"
    assert "duplicate_transaction_id" in r["rows"][0]["problems"]


@pytest.mark.parametrize(
    "event,expected",
    [
        ("2026-03-31", None),
        ("2026-04-01", "legacy_tds_reference_after_transition"),
        ("", "legacy_tds_reference_check_transition"),
        ("2026-04-31", "legacy_tds_reference_check_transition"),
    ],
)
def test_tds_transition(event, expected):
    r = fi.analyse(
        register(
            row(kind="expense", tds="10", tds_reference="194J", tds_event_date=event)
        ),
        PERIOD,
    )
    warnings = r["rows"][0]["warnings"]
    if expected:
        assert expected in warnings
    else:
        assert not warnings
    assert metrics(r)["tds_recorded"] == "10.00"


def test_warnings_and_tds_exceeds_gross():
    r = fi.analyse(
        register(
            row(kind="expense", igst="3", sgst="10", tds="3"),
            row(transaction_id="DEMO-2", kind="expense", tds="119.00"),
        ),
        PERIOD,
    )
    assert set(r["rows"][0]["warnings"]) == {
        "mixed_gst_heads",
        "unequal_central_state_tax",
        "missing_tds_reference",
        "tds_event_date_unverified",
    }
    assert "tds_exceeds_document_total" in r["rows"][1]["problems"]
    assert metrics(r)["tds_recorded"] == "3.00"


def test_signed_returns_large_money_and_paise():
    r = fi.analyse(
        register(
            row(kind="sales_return", base="0.01", cgst="0", sgst="0"),
            row(
                transaction_id="LARGE",
                kind="purchase",
                base="9999999999999999.99",
                cgst="0",
                sgst="0",
            ),
        ),
        PERIOD,
    )
    assert metrics(r)["net_sales"] == "-0.01"
    assert metrics(r)["base_difference"] == "-10000000000000000.00"


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"\xff",
        b"wrong,header\n",
        register(),
        register(row()) + b"bad,extra\n",
        register(row(transaction_id="multiline\ntext")),
        register(row(transaction_id="x" * 129)),
        register(row(transaction_id="x\x00")),
        register(row()).replace(b"transaction_id,date", b"date,date"),
        b"x" * (fi.MAX_BYTES + 1),
    ],
)
def test_unreadable_register(raw):
    with pytest.raises(fi.RegisterError):
        fi.analyse(raw, PERIOD)


@pytest.mark.parametrize(
    "period", ["2026-4", "2026-13", "2026-00", "2026-04-01", "", None]
)
def test_bad_period(period):
    with pytest.raises(fi.RegisterError):
        fi.analyse(register(row()), period)


def test_10000_records_and_limit():
    records = [
        row(transaction_id=f"LIMIT-{i}", base="0.01", cgst="0", sgst="0")
        for i in range(10_000)
    ]
    r = fi.analyse(register(*records), PERIOD)
    assert r["counts"]["included"] == 10_000
    assert metrics(r)["net_sales"] == "100.00"
    with pytest.raises(fi.RegisterError):
        fi.analyse(register(*records, row(transaction_id="EXTRA")), PERIOD)


def test_seeded_independent_decimal_oracle_and_permutation():
    rng = Random(360)
    records = []
    expected = Decimal(0)
    for i in range(500):
        kind = rng.choice(sorted(fi.KINDS))
        amount = Decimal(rng.randint(1, 10_000_000)) / 100
        expected += amount * (1 if kind in ("sale", "purchase_return") else -1)
        records.append(
            row(
                transaction_id=f"R-{i}",
                kind=kind,
                base=f"{amount:.2f}",
                cgst="0",
                sgst="0",
            )
        )
    assert (
        Decimal(metrics(fi.analyse(register(*records), PERIOD))["base_difference"])
        == expected
    )
    rng.shuffle(records)
    assert (
        Decimal(metrics(fi.analyse(register(*records), PERIOD))["base_difference"])
        == expected
    )


def test_legacy_reference_with_prefix_and_leading_zero_id():
    r = fi.analyse(
        register(
            row(
                transaction_id="00001",
                kind="expense",
                tds="10",
                tds_reference="u/s 194J(1)",
                tds_event_date="2026-04-01",
            ),
            row(transaction_id="1"),
        ),
        PERIOD,
    )
    assert r["rows"][0]["id"] == "00001"
    assert "legacy_tds_reference_after_transition" in r["rows"][0]["warnings"]
    assert r["counts"] == {"included": 1, "review": 1, "excluded": 0}
