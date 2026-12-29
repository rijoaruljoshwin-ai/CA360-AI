"""Synthetic cross-ledger controls with an independent Decimal oracle."""
from copy import deepcopy
from decimal import Decimal
from random import Random

import pytest

from app.accounting.invoice_trace import TraceError
from app.accounting.supplier_controls import analyse
from tests.test_supplier_rollforward import evaluate, fixture

MONTHS = ["2026-11", "2026-12"]


@pytest.mark.parametrize("seed", [9845, 136, 2739])
def test_generated_splits_cannot_offset_other_bills(seed):
    rng = Random(seed)
    files = [fixture("nov"), fixture("dec")]
    original = files[1][2]
    for _ in range(40):
        first = Decimal(rng.randrange(1, 1980000)) / 100
        second = 19800 - first
        files[1][2] = original.replace(b"-10800<", f"-{first:.2f}<".encode()).replace(
            b"-9000<", f"-{second:.2f}<".encode())
        data = evaluate(files)
        c = data["controls"]
        gaps = (10800 - first, 9440 - second)
        uncovered = sum(max(0, g) for g in gaps)
        excess = sum(max(0, -g) for g in gaps)
        assert Decimal(c["uncovered"]) == 11800 + uncovered
        assert Decimal(c["excess"]) == excess
        assert c["monthly"][0]["closing"] == c["monthly"][1]["opening"] == "20240.00"
        assert Decimal(c["monthly"][1]["applied"]) == 19800 - excess
        assert Decimal(c["suppliers"][0]["age_31_60"]) == uncovered
        assert c["suppliers"][0]["age_0_30"] == "11800.00"
        assert data["items"][2]["supplier_allocated"] is None
        assert data["items"][2]["control"]["has_payment_evidence"] is False
        assert c["monthly"][1]["bank_debit"] == "19600.00"
        assert c["monthly"][1]["tds_credit"] == "200.00"


@pytest.mark.parametrize("damage", ["reuse", "wrong_supplier", "missing", "duplicate", "wrong_amount", "wrong_cash"])
def test_reject_inconsistent_derived_evidence(damage):
    data = evaluate()
    payments = data["payments"]
    parts = payments[1]["allocations"]
    if damage == "reuse":
        payments[0]["period"] = "2026-12"
    elif damage == "wrong_supplier":
        parts[0]["gstin"] = "33TEST012345678"
    elif damage == "missing":
        data["items"][0]["payments"].pop()
    elif damage == "duplicate":
        parts[1]["position"] = parts[0]["position"]
    elif damage == "wrong_amount":
        parts[0]["amount"] = "10799.99"
    else:
        payments[1]["bank"][0]["amount"] = "-19599.99"
    with pytest.raises(TraceError):
        analyse(data["items"], payments, MONTHS)


def test_conflicts_excluded_and_zero_coverage_is_unavailable():
    files = [fixture("nov"), fixture("dec")]
    for group in files:
        group[0] += b"\n".join(group[0].splitlines()[1:]) + b"\n"
    result = evaluate(files)
    assert all(row["control"] is None for row in result["items"])
    assert result["controls"]["excluded"] == 3
    assert result["controls"]["uncovered"] is None
    assert result["controls"]["suppliers"][0]["age_31_60"] is None


@pytest.mark.parametrize(("day", "bucket"), [("2024-01-30", "age_0_30"), ("2024-01-29", "age_31_60"),
                                             ("2023-12-31", "age_31_60"), ("2023-12-30", "age_61_plus")])
def test_leap_year_age_boundaries_and_precision(day, bucket):
    item = deepcopy(evaluate()["items"][2])
    gross = "9007199254740993.99"
    item["register"][0].update(date=day, period=day[:7], gross=gross)
    item["purchases"][0].update(date=day, amount=gross)
    c = analyse([item], [], ["2023-12", "2024-01", "2024-02"])
    assert c["as_of"] == "2024-02-29"
    assert c["suppliers"][0][bucket] == c["uncovered"] == gross
