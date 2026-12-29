"""Synthetic cross-month continuity, conservative attribution and cheque extraction."""

from copy import deepcopy
from decimal import Decimal

import pytest

from app.accounting import bank_periods as engine
from tests.test_bank import SAMPLES, bank, tally


def fixture_files(label):
    return (
        (SAMPLES / f"synthetic_daybook_{label}.xml").read_bytes(),
        (SAMPLES / f"synthetic_bank_balances_{label}.csv").read_bytes(),
    )


MONTHS = [("nov2026", "2026-11"), ("dec2026", "2026-12"), ("jan2027", "2027-01")]


def source(label, period, files=None):
    raw, statement = files or fixture_files(label)
    run = bank.reconcile(statement, tally.analyse(raw, period))
    return {
        **run,
        "status": "APPROVED",
        "daybook_status": "APPROVED",
        "client_id": "c1",
        "review_id": "r-" + period,
        "preparer": "maker",
        "importer": "book",
        "daybook_id": "book-" + period,
        "statement_id": "stmt-" + period,
        "fingerprint": period,
    }, engine.cheque_evidence(raw, run["ledger"])


@pytest.fixture
def months():
    return [source(*pair) for pair in MONTHS]


def item(report, key):
    return next(i for i in report["items"] if i["voucher"] == key)


def test_evidence_chain_and_cutoff_across_year_end(months):
    original = deepcopy(months)
    r = engine.compare(months)
    assert r["as_of"] == "2027-01-31" and r["continuity"]
    assert r["counts"] == {"candidate": 2, "partial": 1, "open": 1}
    assert r["cheque_count"] == 2 and r["repeated_ids"] == []
    assert r["months"][0]["bank_gap"] is None
    assert all(m["bank_gap"] == m["books_gap"] == "0.00" for m in r["months"][1:])
    payment = item(r, "C-01")
    assert payment["original_bank"][0]["amount"] == "-2000.00"
    assert (
        payment["outstanding"] == "-500.00" and payment["candidate_balance"] == "0.00"
    )
    receipt = item(r, "R-221")
    assert receipt["candidate_balance"] == "700.00" and receipt["status"] == "partial"
    cheque = item(r, "CH-101")
    assert cheque["status"] == "candidate"
    assert cheque["cheque"] == {"number": "000321", "date": "2026-12-30"}
    assert cheque["later"][0]["row"] == 2 and cheque["later"][0]["amount"] == "-6200.00"
    assert cheque["row"] == 3 and cheque["line"] == 2
    outstanding = item(r, "CH-102")
    assert (
        outstanding["age_days"] == 31
        and outstanding["status"] == "open"
        and outstanding["candidate_balance"] is None
    )
    assert original == months


@pytest.mark.parametrize(
    "indices", [[], [0], [1, 0], [0, 0], [0, 2], [0, 1, 2, 0, 1, 2, 0]]
)
def test_require_ordered_consecutive_months(months, indices):
    with pytest.raises(engine.PeriodError):
        engine.compare([months[i] for i in indices])


@pytest.mark.parametrize(
    "field,value",
    [
        ("status", "PENDING_REVIEW"),
        ("daybook_status", "REJECTED"),
        ("version", 1),
        ("ledger", "Other"),
        ("client_id", "c2"),
        ("bank_rows", 24000),
    ],
)
def test_source_constraints(months, field, value):
    months[1][0][field] = value
    with pytest.raises(engine.PeriodError):
        engine.compare(months)


def test_equal_discontinuities_do_not_cancel(months):
    b = months[2][0]["balances"]
    b.update(bank_opening="13114.61", books_opening="8200.01")
    r = engine.compare(months)
    assert r["months"][-1]["bank_gap"] == r["months"][-1]["books_gap"] == "0.01"
    assert not r["continuity"] and r["counts"] == {"discontinuity": 4}
    assert all(row["candidate_balance"] is None for row in r["items"])


def january_row(months):
    return next(
        c["bank"][0] for c in months[2][0]["cases"] if c["bank"][0]["id"] == "JAN-01"
    )


@pytest.mark.parametrize(
    "change,status",
    [
        ({"amount": "6200.00"}, "conflict"),
        ({"amount": "-6200.01"}, "conflict"),
        ({"amount": "-6199.99"}, "conflict"),
        ({"refs": "CH-101|CH-102"}, "ambiguous"),
        ({"refs": ""}, "open"),
        ({"refs": "CH-10"}, "open"),
        ({"id": "dec-01"}, "ambiguous"),
        ({"refs": "ch-101"}, "candidate"),
    ],
)
def test_linkage_requires_exact_unambiguous_evidence(months, change, status):
    january_row(months).update(change)
    r = engine.compare(months)
    target = item(r, "CH-101")
    assert target["status"] == status
    if status != "candidate":
        assert target["candidate_balance"] is None
    if "id" in change:
        assert [r["period"] for r in r["repeated_ids"][0]] == ["2026-12", "2027-01"]
        assert item(r, "C-01")["status"] == "ambiguous"
    if "|" in change.get("refs", ""):
        assert item(r, "CH-102")["status"] == "ambiguous"


def test_existing_ledger_or_duplicate_instrument_blocks_attribution(months):
    months[1][1][4]["number"] = "000321"
    assert engine.compare(months)["counts"]["ambiguous"] == 2
    months[1][1][4]["number"] = "000322"
    months[2][0]["cases"][-1]["books"][0]["id"] = "CH-101"
    assert item(engine.compare(months), "CH-101")["status"] == "ambiguous"


@pytest.mark.parametrize(
    "old,new",
    [
        (b"Cheque", b"Transfer"),
        (b"000321", b"=123"),
        (b"000321", b""),
        (b"20261230</INSTRUMENTDATE>", b"20260230</INSTRUMENTDATE>"),
        (
            b"<INSTRUMENTNUMBER>000321",
            b"<INSTRUMENTNUMBER>1234</INSTRUMENTNUMBER><INSTRUMENTNUMBER>000321",
        ),
        (
            b"<AMOUNT>6200.00</AMOUNT>\n            </BANKALLOCATIONS.LIST>",
            b"<AMOUNT>6199.99</AMOUNT>\n            </BANKALLOCATIONS.LIST>",
        ),
    ],
)
def test_optional_cheque_requires_strong_metadata(old, new):
    xml, _ = fixture_files("dec2026")
    assert old in xml
    evidence = engine.cheque_evidence(xml.replace(old, new, 1), "Practice bank")
    assert 4 in evidence
    if new == b"Transfer":
        assert 3 not in evidence
    else:
        assert evidence[3]["incomplete"] is True


def test_bridge_and_original_amounts_do_not_treat_proposals_as_clearances(months):
    r = engine.compare(months)
    assert r["bridge"] == {
        "opening": "-200.00",
        "movements": "214.60",
        "net_gaps": "0.00",
        "closing": "14.60",
    }
    assert r["ageing"] == [
        {"days": "0–30", "count": 0, "payments": "0.00", "receipts": "0.00"},
        {"days": "31–60", "count": 3, "payments": "7400.00", "receipts": "2000.00"},
        {"days": "61–90", "count": 1, "payments": "500.00", "receipts": "0.00"},
        {"days": "91+", "count": 0, "payments": "0.00", "receipts": "0.00"},
    ]
    assert item(r, "CH-101")["candidate_balance"] == "0.00"


def test_bank_opening_break_has_the_correct_sign_and_cannot_be_cleared(months):
    months[2][0]["balances"].update(bank_opening="13114.61", bank_closing="7864.61")
    report = engine.compare(months)
    assert report["bridge"]["net_gaps"] == "0.01"
    assert report["bridge"]["closing"] == "14.61"
    assert report["continuity"] is False
    assert all(t["candidate_balance"] is None for t in report["items"])


def test_unsupported_roll_forward_rejected(months):
    months[0][0]["difference"] = "214.61"
    with pytest.raises(engine.PeriodError, match="explain"):
        engine.compare(months)


@pytest.mark.parametrize(
    "days,band",
    [
        (0, "0–30"),
        (30, "0–30"),
        (31, "31–60"),
        (60, "31–60"),
        (61, "61–90"),
        (90, "61–90"),
        (91, "91+"),
    ],
)
def test_ageing_boundaries_and_signed_amounts(days, band):
    rows = [
        {"age_days": days, "outstanding": "-0.01"},
        {"age_days": days, "outstanding": "0.02"},
    ]
    results = engine._ageing(rows)
    assert [b for b in results if b["count"]] == [
        {"days": band, "count": 2, "payments": "0.01", "receipts": "0.02"}
    ]


def test_leap_day_and_financial_year_rollover(months):
    for (run, _), period in zip(months, ("2023-12", "2024-01", "2024-02"), strict=True):
        run["period"] = period
        for case in run["cases"]:
            for row in case["bank"] + case["books"]:
                row["date"] = period + row["date"][7:]
    report = engine.compare(months)
    assert report["as_of"] == "2024-02-29"
    assert item(report, "CH-102")["age_days"] == 29
    months[1][0]["period"] = "2024-03"
    months[2][0]["period"] = "2024-04"
    assert engine.compare(months[1:])["as_of"] == "2024-04-30"


def test_cheque_cannot_clear_via_multiple_debits(months):
    row = january_row(months)
    row["amount"] = "-2000.00"
    months[2][0]["cases"][0]["bank"].append(
        {**row, "row": 9, "id": "JAN-04", "amount": "-4200.00"}
    )
    target = item(engine.compare(months), "CH-101")
    assert target["status"] == "conflict" and target["candidate_balance"] is None


def test_many_rows_same_reference_does_not_reuse_bank_rows():
    # Use a receipt with 10,000 distinct, explicitly referenced amounts. Import all
    # balances through the monthly engines before cross-month evaluation.
    dec, statement = fixture_files("dec2026")
    december = source(
        *MONTHS[1],
        (
            dec.replace(b"3000.00", b"501050.00"),
            statement.replace(b"8200.00", b"506250.00"),
        ),
    )
    jan, sample = fixture_files("jan2027")
    rows = [sample.splitlines(keepends=True)[0]]
    balance = Decimal("13114.60")
    for i in range(1, 10001):
        amount = Decimal(i) / 100
        balance += amount
        controls = "13114.60,513164.60,506250.00,505900.00" if i == 1 else ",,,"
        rows.append(
            f"S{i},2027-01-15,Practice bank,INR,,{amount:.2f},R-221,{balance:.2f},{controls}\n".encode()
        )
    january = source(*MONTHS[2], (jan, b"".join(rows)))
    report = engine.compare([december, january])
    found = item(report, "R-221")
    assert found["outstanding"] == "500050.00"
    assert found["status"] == "candidate" and found["candidate_balance"] == "0.00"
    assert len({t["row"] for t in found["later"]}) == 10000


@pytest.mark.parametrize(
    "amount,status,possible",
    [
        ("1999.99", "partial", "0.01"),
        ("2000.00", "candidate", "0.00"),
        ("2000.01", "conflict", None),
        ("-2000.00", "conflict", None),
    ],
)
def test_partial_receipt_residual_is_exact_to_a_paise(months, amount, status, possible):
    months[2][0]["cases"][1]["bank"][0]["amount"] = amount
    receipt = item(engine.compare(months), "R-221")
    assert (receipt["status"], receipt["candidate_balance"]) == (status, possible)


def test_six_month_range_attribution_and_repeated_identifiers():
    dec = source(*MONTHS[1])
    jan = source(*MONTHS[2])
    runs = [dec, jan]
    raw, template = fixture_files("jan2027")
    opening = Decimal("7864.60")
    books = Decimal("7850.00")
    for month in range(2, 6):
        period = f"2027-{month:02d}"
        posted = raw.replace(b"20270110", f"2027{month:02d}10".encode()).replace(
            b"JAN-10", f"V-{month}".encode()
        )
        amount = Decimal("350.00")
        record = f"TR-{month},{period}-10,Practice bank,INR,{amount},,V-{month},{opening - amount},{opening},{opening - amount},{books},{books - amount}\n"
        statement = template.splitlines(keepends=True)[0] + record.encode()
        runs.append(source("demo", period, (posted, statement)))
        opening -= amount
        books -= amount
    r = engine.compare(runs)
    assert r["continuity"] and r["as_of"] == "2027-05-31"
    assert r["bridge"]["closing"] == "14.60"
    assert item(r, "CH-102")["age_band"] == "91+"
    assert item(r, "CH-101")["status"] == "candidate"
    runs[-1][0]["cases"][0]["bank"][0]["id"] = "JAN-01"
    repeated = engine.compare(runs)
    assert len(repeated["repeated_ids"]) == 1
    assert item(repeated, "CH-101")["status"] == "ambiguous"


@pytest.mark.parametrize(
    "old,changed",
    [
        (b"<INSTRUMENTNUMBER>000321</INSTRUMENTNUMBER>", b""),
        (b"20261230</INSTRUMENTDATE>", b"20261330</INSTRUMENTDATE>"),
        (b"Cheque</TRANSACTIONTYPE>", b"Cheque/DD</TRANSACTIONTYPE>"),
        (
            b"Cheque</TRANSACTIONTYPE>",
            b"Cheque</TRANSACTIONTYPE><TRANSACTIONTYPE>Transfer</TRANSACTIONTYPE>",
        ),
        (b"</BANKALLOCATIONS.LIST>", b"</BANKALLOCATIONS.LIST><BANKALLOCATIONS.LIST/>"),
        (b"000321", b"+000321"),
        (
            b"<TRANSACTIONTYPE>Cheque",
            b"<CURRENCYNAME>USD</CURRENCYNAME><TRANSACTIONTYPE>Cheque",
        ),
        (b"<TRANSACTIONTYPE>Cheque", b"<TRANSACTIONTYPE><TYPE>Cheque</TYPE>"),
    ],
)
def test_unreliable_instrument_never_defaults_to_payment_matching(old, changed):
    raw, statement = fixture_files("dec2026")
    assert old in raw
    december = source(*MONTHS[1], (raw.replace(old, changed, 1), statement))
    report = engine.compare([december, source(*MONTHS[2])])
    target = item(report, "CH-101")
    assert target["status"] == "ambiguous"
    assert target["instrument_check"] == "incomplete"
    assert target["candidate_balance"] is None and target["cheque"] is None
    assert target["later"][0]["id"] == "JAN-01"
    assert report["cheque_count"] == 1


def test_incomplete_peer_can_still_disqualify_a_reused_cheque_number():
    raw, statement = fixture_files("dec2026")
    altered = raw.replace(b"000322", b"000321").replace(
        b"20261231</INSTRUMENTDATE>", b"invalid</INSTRUMENTDATE>"
    )
    december = source(*MONTHS[1], (altered, statement))
    report = engine.compare([december, source(*MONTHS[2])])
    assert item(report, "CH-101")["status"] == "ambiguous"
    assert item(report, "CH-102")["instrument_check"] == "incomplete"


def test_inventory_ledger_can_flag_but_never_verify_an_instrument():
    raw, statement = fixture_files("dec2026")
    left = raw.rindex(b"<ALLLEDGERENTRIES.LIST>", 0, raw.index(b"000321"))
    right = raw.index(b"</ALLLEDGERENTRIES.LIST>", left)
    changed = (
        raw[:left]
        + b"<ALLINVENTORYENTRIES.LIST><AMOUNT>6200.00</AMOUNT><ACCOUNTINGALLOCATIONS.LIST>"
        + raw[left + len(b"<ALLLEDGERENTRIES.LIST>") : right]
        + b"</ACCOUNTINGALLOCATIONS.LIST></ALLINVENTORYENTRIES.LIST>"
        + raw[right + len(b"</ALLLEDGERENTRIES.LIST>") :]
    )
    december = source(*MONTHS[1], (changed, statement))
    target = item(engine.compare([december, source(*MONTHS[2])]), "CH-101")
    assert target["instrument_check"] == "incomplete"
    assert target["cheque"] is target["candidate_balance"] is None
