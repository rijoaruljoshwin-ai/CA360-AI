"""Synthetic return evidence. Every row must survive even when movements cancel."""

from copy import deepcopy
from decimal import Decimal
from random import Random

import pytest

from app.accounting import bank, bank_periods, statement_import, tally
from tests.test_bank_periods import MONTHS, fixture_files, item, source
from tests.test_bill_allocations import BOOK, STATEMENT, run
from tests.test_invoice_trace import SAMPLES
from tests.test_statement_import import settings

MAPPED = (SAMPLES / "synthetic_return_mapped.csv").read_bytes()
NOV = (SAMPLES / "synthetic_return_nov2026.csv").read_bytes()
DEC = (SAMPLES / "synthetic_return_dec2026.csv").read_bytes()
DAYBOOK = tally.analyse(BOOK, "2026-11")
HEADER = (",".join(bank.REVERSAL_HEADER) + "\n").encode()
DEBIT = b"BANK-77,2026-11-14,Practice bank,INR,20800,,PAY-77,\n"
RETURN = b"RET-77,2026-11-15,Practice bank,INR,,20800,,BANK-77\n"


def compare(rows):
    return bank.reconcile(HEADER + rows, DAYBOOK)


def window():
    return [
        source(*MONTHS[0], (BOOK, NOV)),
        source(*MONTHS[1], (fixture_files("dec2026")[0], DEC)),
    ]


def test_declared_return_preserves_each_side_and_withholds_invoice_shares():
    report = compare(DEBIT + RETURN)
    assert report["counts"] == {"reversal": 2} and report["exceptions"] == 2
    assert report["bank_net"] == "0.00" and report["difference"] == "20800.00"
    (issue,) = report["reversal_groups"]
    assert issue["status"] == "offset" and issue["net"] == "0.00"
    assert [r["id"] for r in issue["rows"]] == ["BANK-77", "RET-77"]
    assert [c["reversal_groups"] for c in report["cases"]] == [[1], [1]]
    result = run(statement=HEADER + DEBIT + RETURN)
    assert result["shared_total"] == "0.00" and not result["shared_payments"]
    assert all(i["linked_amount"] is None for i in result["items"])
    assert result["unlinked"][0]["bank_status"] == "reversal"


@pytest.mark.parametrize(
    "row,status,net",
    [
        (RETURN, "offset", "0.00"),
        (RETURN.replace(b"BANK-77", b"bank-77"), "offset", "0.00"),
        (RETURN.replace(b"20800", b"20799.99"), "partial", "-0.01"),
        (RETURN.replace(b"20800", b"20800.01"), "excess", "0.01"),
        (RETURN.replace(b"11-15", b"11-12"), "conflict", "0.00"),
        (RETURN.replace(b"INR,,20800,", b"INR,20800,,"), "conflict", "-41600.00"),
        (RETURN.replace(b"RET-77", b"BANK-77"), "ambiguous", "0.00"),
        (RETURN + RETURN, "ambiguous", "20800.00"),
        (RETURN + RETURN.replace(b"RET-77", b"R2"), "ambiguous", "20800.00"),
        (
            RETURN.replace(b"20800", b"13000")
            + RETURN.replace(b"20800", b"7800").replace(b"RET-77", b"RET-2"),
            "offset",
            "0.00",
        ),
        (
            RETURN + b"Z,2026-11-20,Practice bank,INR,20800,,,RET-77\n",
            "ambiguous",
            "-20800.00",
        ),
    ],
)
def test_explicit_return_states_are_invariant_under_input_reordering(row, status, net):
    for raw in (
        DEBIT + row,
        b"".join(reversed((DEBIT + row).splitlines(keepends=True))),
    ):
        result = compare(raw)
        (group,) = result["reversal_groups"]
        assert (group["status"], group["net"]) == (status, net)
        assert result["exceptions"] == len(result["cases"])
        assert len(group["rows"]) == result["bank_rows"]
        assert sum(len(c["bank"]) for c in result["cases"]) == result["bank_rows"]
        assert sum(len(c["books"]) for c in result["cases"]) == 1


def test_no_inference_from_offsets_or_substrings_and_blank_column_is_compatible():
    legacy = bank.reconcile(STATEMENT, DAYBOOK)
    assert compare(DEBIT) == legacy
    ordinary = compare(DEBIT + RETURN.replace(b"BANK-77", b""))
    assert "reversal_groups" not in ordinary and ordinary["counts"]["matched"] == 1
    unknown = compare(DEBIT + RETURN.replace(b"BANK-77", b"BANK-077"))
    assert unknown["counts"]["matched"] == 1
    (group,) = unknown["reversal_groups"]
    assert group["status"] == "missing" and group["rows"][0]["id"] == "RET-77"


def test_suspicious_return_cannot_itself_match_a_second_voucher():
    # The opposite movement claims a different valid receipt in the same ledger.
    xml, _ = fixture_files("nov2026")
    raw = (SAMPLES / "synthetic_bank_nov2026.csv").read_bytes()
    data = b"\n".join(x + b"," for x in raw.splitlines()[1:]) + b"\n"
    data = data.replace(b"RV-19,\n", b"RV-19,DEMO-001\n", 1)
    result = bank.reconcile(HEADER + data, tally.analyse(xml, "2026-11"))
    affected = [c for c in result["cases"] if c.get("reversal_groups")]
    assert {p["id"] for c in affected for p in c["books"]} == {"PV-15", "RV-19"}
    assert all(c["status"] == "reversal" for c in affected)


@pytest.mark.parametrize("key", [b"A|B", b"=BAD", b"X" * 81, "K1".encode(), b"000 1"])
def test_bad_original_id_does_not_leak_in_diagnostics(key):
    with pytest.raises(bank.StatementError, match="row 3") as err:
        compare(DEBIT + RETURN.replace(b"BANK-77", key))
    assert key.decode() not in str(err.value)


@pytest.mark.parametrize(
    "name",
    [b"Reversal Of", b"Reversal_Of", b"Reversed Transaction ID", b"Reversal Of Txn ID"],
)
def test_mapping_cannot_drop_return_reference(name):
    raw = MAPPED.replace(b"Reversal Of", name)
    options = settings(raw)
    assert options["columns"]["reversal_of"] == 5
    normal, metadata = statement_import.convert(raw, DAYBOOK, options)
    assert normal == HEADER + DEBIT + RETURN and metadata["ignored_columns"] == 0
    assert compare(DEBIT + RETURN) == bank.reconcile(normal, DAYBOOK)
    del options["columns"]["reversal_of"]
    with pytest.raises(bank.StatementError, match="Reversal Of"):
        statement_import.convert(raw, DAYBOOK, options)


def test_no_guessing_from_descriptions_or_arbitrary_columns():
    for heading in (b"Original Transaction ID", b"Bank Reference", b"Narration"):
        raw = MAPPED.replace(b"Reversal Of", heading)
        options = settings(raw)
        assert "reversal_of" not in options["columns"]
        options["columns"]["reversal_of"] = 5
        with pytest.raises(bank.StatementError):
            statement_import.convert(raw, DAYBOOK, options)


def test_return_in_next_month_leaves_approved_month_and_balance_bridge_intact():
    months = window()
    before = deepcopy(months)
    assert months[1][0]["reversal_groups"][0]["status"] == "missing"
    assert months[0][0]["counts"] == {"matched": 1}
    result = bank_periods.compare(months)
    assert result["continuity"] and result["bridge"]["closing"] == "26200.00"
    (group,) = result["reversal_groups"]
    assert group["status"] == "offset"
    assert [(r["period"], r["id"]) for r in group["rows"]] == [
        ("2026-11", "BANK-77"),
        ("2026-12", "RET-77"),
    ]
    assert all(i["voucher"] != "PAY-77" for i in result["items"])
    assert before == months


def add_return(csv, original, credit, previous):
    rows = csv.splitlines()
    rows[0] += b",reversal_of"
    values = rows[1].split(b",")
    closing = Decimal(values[9].decode()) + credit
    values[9] = str(closing).encode()
    rows[1] = b",".join(values)
    extended = [rows[0], *(r + b"," for r in rows[1:])]
    extended.append(
        f"TEST-R,{previous}-28,Practice bank,INR,,{credit},,{closing},,,,,{original}".encode()
    )
    return b"\n".join(extended) + b"\n"


@pytest.mark.parametrize("target", ["DEMO-004", "DEC-01"])
def test_original_partial_or_followup_reversed_in_third_month(target):
    months = [source(*m) for m in MONTHS[:2]]
    xml, csv = fixture_files("jan2027")
    amount = Decimal("2000.00") if target == "DEMO-004" else Decimal("500.00")
    months.append(source(*MONTHS[2], (xml, add_return(csv, target, amount, "2027-01"))))
    report = bank_periods.compare(months)
    partial = item(report, "C-01")
    assert partial["reversal_groups"] == [1] and partial["candidate_balance"] is None
    assert partial["outstanding"] == "-500.00" and partial["status"] == "conflict"
    assert item(report, "CH-101")["status"] == "candidate"


def test_iterative_resolution_handles_long_cycles_without_repeating_rows():
    count = 10000
    data = [
        f"A{i},2026-11-14,Practice bank,INR,1,,,A{(i + 1) % count}\n".encode()
        for i in range(count)
    ]
    Random(22).shuffle(data)
    report = compare(b"".join(data))
    (group,) = report["reversal_groups"]
    assert group["status"] == "ambiguous"
    assert len(group["rows"]) == count
    assert len({r["row"] for r in group["rows"]}) == count


def test_partial_return_of_split_leg_holds_one_invoice_without_affecting_others():
    from tests.test_invoice_trace import STATEMENT as original
    from tests.test_invoice_trace import trace

    raw = HEADER + b"\n".join(row + b"," for row in original.splitlines()[1:])
    report = trace(statement=raw + b"\nRET,2026-11-19,Practice bank,INR,,0.01,,T-02\n")
    first, second, _ = report["items"]
    assert report["reversal_groups"][0]["status"] == "partial"
    assert first["linked_amount"] is None and first["gross_less_linked"] is None
    assert any("reversal" in detail for detail in first["issues"])
    assert first["payments"][0]["return_check"]
    assert second["linked_amount"] == "9000.00"
    assert second["tax_difference"] == "90.00"


def test_held_payment_blocks_connected_batches():
    from xml.etree import ElementTree as ET

    root = ET.fromstring(BOOK)
    message = root.find("TALLYMESSAGE")
    another = deepcopy(message[-1])
    another.find("VOUCHERNUMBER").text = "PAY-88"
    message.insert(0, another)
    raw = HEADER + DEBIT + RETURN + b"X,2026-11-14,Practice bank,INR,20800,,PAY-88,\n"
    report = run(ET.tostring(root), raw)
    assert not report["shared_payments"]
    assert {v["voucher"] for v in report["unlinked"]} == {"PAY-77", "PAY-88"}
    assert all(i["linked_amount"] is None for i in report["items"])


def test_same_month_return_does_not_erase_a_partial_from_ageing():
    normal = bank_periods.compare([source(*m) for m in MONTHS[:2]])
    xml, raw = fixture_files("nov2026")
    november = source(
        *MONTHS[0], (xml, add_return(raw, "DEMO-004", Decimal("2000.00"), "2026-11"))
    )
    xml, raw = fixture_files("dec2026")
    # Carry the additional 2,000 bank credit through the December statement.
    for before, after in [
        (b"13614.60", b"15614.60"),
        (b"13114.60", b"15114.60"),
        (b"12114.60", b"14114.60"),
    ]:
        raw = raw.replace(before, after)
    december = source(*MONTHS[1], (xml, raw))
    review = bank_periods.compare([november, december])
    assert review["continuity"] and review["ageing"] == normal["ageing"]
    affected = item(review, "C-01")
    assert affected["outstanding"] == "-500.00"
    assert affected["candidate_balance"] is None
    assert affected["status"] == "conflict"
    assert affected["reversal_groups"] == [1]
