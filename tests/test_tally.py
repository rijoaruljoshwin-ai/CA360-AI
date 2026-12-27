"""Synthetic XML only. No Tally process, client exports or external calls."""

from pathlib import Path

import pytest

from app.accounting import tally

SAMPLE = (
    Path(__file__).resolve().parents[1]
    / "sample_data"
    / "synthetic_daybook_nov2026.xml"
)
PERIOD = "2026-11"


def envelope(*records):
    return (
        "<ENVELOPE><BODY><DATA><TALLYMESSAGE>"
        + "".join(records)
        + "</TALLYMESSAGE></DATA></BODY></ENVELOPE>"
    ).encode()


def posting(name, direction, amount):
    return (
        f"<ALLLEDGERENTRIES.LIST><LEDGERNAME>{name}</LEDGERNAME>"
        f"<ISDEEMEDPOSITIVE>{direction}</ISDEEMEDPOSITIVE>"
        f"<AMOUNT>{amount}</AMOUNT></ALLLEDGERENTRIES.LIST>"
    )


def voucher(
    number="001",
    kind="Receipt",
    debit="-24.50",
    credit="24.50",
    extra="",
    day="20261105",
):
    return (
        f'<VOUCHER VCHTYPE="{kind}"><DATE>{day}</DATE>'
        f"<VOUCHERNUMBER>{number}</VOUCHERNUMBER>{extra}"
        + posting("Synthetic bank", "Yes", debit)
        + posting("Synthetic customer", "No", credit)
        + "</VOUCHER>"
    )


def test_generated_sample():
    result = tally.analyse(SAMPLE.read_bytes(), PERIOD)
    assert len(result["rows"]) == 14
    assert result["counts"] == {"included": 8, "review": 4, "excluded": 2}
    expected = {
        "Receipt": "17700.00",
        "Sales": "17700.00",
        "Purchase": "11800.00",
        "Payment": "11800.00",
        "Contra": "2500.00",
        "Journal": "475.25",
        "Credit note": "500.00",
        "Debit note": "250.00",
    }
    assert {t["category"]: t["amount"] for t in result["totals"]} == expected
    assert all(t["count"] == 1 for t in result["totals"])
    # The same value appears in bill detail and inventory detail. Neither is double-counted.
    sale = result["rows"][1]
    assert sale["debit"] == sale["credit"] == "17700.00"
    assert len(sale["lines"]) == 3
    assert [r["position"] for r in result["rows"] if r["status"] == "review"] == [
        9,
        10,
        11,
        12,
    ]
    assert result["rows"][10]["credit"] == "599.99"
    assert result["rows"][11]["category"] is None


def test_utf16_and_multiple_messages():
    raw = envelope(voucher("0001"), "</TALLYMESSAGE><TALLYMESSAGE>", voucher("0002"))
    raw = raw.decode().replace("Synthetic bank", "மாதிரி வங்கி").encode("utf-16")
    r = tally.analyse(raw, PERIOD)
    assert r["rows"][0]["number"] == "0001"
    assert r["rows"][0]["lines"][0]["ledger"] == "மாதிரி வங்கி"
    assert r["totals"] == [{"category": "Receipt", "count": 2, "amount": "49.00"}]


def test_large_exact_integer_and_fraction():
    value = "9999999999999999.99"
    a = voucher(debit="-" + value, credit=value)
    b = voucher("2", debit="-0.02", credit="0.02")
    assert (
        tally.analyse(envelope(a, b), PERIOD)["totals"][0]["amount"]
        == "10000000000000000.01"
    )
    # A single voucher can have a total wider than an allowed individual line.
    c = a.replace(
        "</VOUCHER>",
        posting("Bank B", "Yes", "-0.01")
        + posting("Client B", "No", "0.01")
        + "</VOUCHER>",
    )
    assert (
        tally.analyse(envelope(c), PERIOD)["totals"][0]["amount"]
        == "10000000000000000.00"
    )


@pytest.mark.parametrize(
    "raw, reason",
    [
        (voucher(number=""), "Missing voucher number"),
        (voucher(kind="Credit Adjustment"), "Confirm the voucher type"),
        (
            voucher(extra="<VOUCHERTYPENAME>Sales</VOUCHERTYPENAME>"),
            "Conflicting voucher types",
        ),
        (voucher(debit="24.50"), "sign conflicts"),
        (voucher(credit=""), "Missing amount"),
        (voucher(credit="USD 24.50"), "format or currency"),
        (voucher(credit="1e8"), "format or currency"),
        (voucher(credit="NaN"), "format or currency"),
        (voucher(credit="24.501"), "format or currency"),
        (voucher(credit="24.51"), "Debits and credits differ"),
        (voucher(credit="0", debit="0"), "Zero-value voucher"),
        (
            voucher(extra="<ISOPTIONAL>Maybe</ISOPTIONAL>"),
            "Unrecognized voucher status",
        ),
        (voucher().replace("Yes", ""), "posting direction"),
        (voucher().replace("Synthetic bank", ""), "Missing ledger name"),
        (voucher().replace("<VOUCHER ", '<VOUCHER ACTION="Alter" '), "voucher action"),
        (
            voucher(
                extra="<INVENTORYENTRIES.LIST><AMOUNT>5</AMOUNT></INVENTORYENTRIES.LIST>"
            ),
            "inventory amount",
        ),
    ],
)
def test_problem_posts_do_not_count(raw, reason):
    r = tally.analyse(envelope(raw), PERIOD)
    assert r["totals"] == []
    assert r["rows"][0]["status"] == "review"
    assert reason in " ".join(r["rows"][0]["issues"])


def test_both_repeated_records_flagged_within_type_only():
    r = tally.analyse(
        envelope(
            voucher("V-1"),
            voucher(" v-1 ", day="20261106"),
            voucher("V-1", kind="Payment"),
            voucher("V-1", extra="<ISCANCELLED>Yes</ISCANCELLED>"),
        ),
        PERIOD,
    )
    assert [row["status"] for row in r["rows"]] == [
        "review",
        "review",
        "included",
        "excluded",
    ]
    assert r["totals"] == [{"category": "Payment", "count": 1, "amount": "24.50"}]


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"<html/>",
        b"<ENVELOPE>",
        b"<ENVELOPE><VOUCHER/></ENVELOPE>",
        b'<!DOCTYPE root [<!ENTITY note "test">]><root>&note;</root>',
        b'<!DOCTYPE root SYSTEM "file:///no-such-fixture"><root/>',
        b"<!DOCTYPE ENVELOPE>" + envelope(voucher()),
        envelope(voucher(), voucher(day="20261031")),
        envelope(voucher(day="20261131")),
        envelope(voucher(day="Nov")),
        envelope(voucher(extra="<VOUCHERNUMBER>1</VOUCHERNUMBER>")),
        envelope(
            voucher(extra="<VOUCHERTYPENAME><part>Sales</part></VOUCHERTYPENAME>")
        ),
        envelope(voucher(), "<nested><VOUCHER/></nested>"),
        envelope(voucher(number="z" * 257)),
        b"x" * (tally.MAX_BYTES + 1),
    ],
    ids=lambda b: "oversize" if len(b) > tally.MAX_BYTES else None,
)
def test_reject_whole_input(raw):
    with pytest.raises(tally.DayBookError):
        tally.analyse(raw, PERIOD)


@pytest.mark.parametrize(
    "limit,value",
    [("MAX_VOUCHERS", 1), ("MAX_LINES", 1), ("MAX_NODES", 5), ("MAX_DEPTH", 4)],
)
def test_structure_limits(monkeypatch, limit, value):
    monkeypatch.setattr(tally, limit, value)
    with pytest.raises(tally.DayBookError):
        tally.analyse(envelope(voucher(), voucher("2")), PERIOD)


@pytest.mark.parametrize("month", ["", "2026-13", "2026-1", "2026-00", "2026-11-01"])
def test_invalid_period(month):
    with pytest.raises(tally.DayBookError):
        tally.analyse(envelope(voucher()), month)


def test_duplicate_source_ids_and_mixed_layouts():
    one = voucher("01", extra="<GUID>sample-guid</GUID>")
    two = voucher("02", extra="<GUID>Sample-Guid</GUID>")
    mixed = voucher(
        "03",
        extra=(posting("P", "Yes", "-30") + posting("Q", "No", "30")).replace(
            "ALLLEDGERENTRIES", "LEDGERENTRIES"
        ),
    )
    result = tally.analyse(envelope(one, two, mixed), PERIOD)
    assert result["counts"]["review"] == 3 and not result["totals"]
    assert "Repeated voucher identifier" in result["rows"][0]["issues"][0]
    assert "sample-guid" not in str(result)
    assert "Mixed posting layouts" in result["rows"][2]["issues"][0]


def test_status_currency_and_one_paise():
    result = tally.analyse(
        envelope(
            voucher("1").replace("<VOUCHER ", '<VOUCHER Action="Cancel" '),
            voucher("2", extra="<CURRENCYNAME>USD</CURRENCYNAME>"),
            voucher("3", credit="24.49"),
        ),
        PERIOD,
    )
    assert result["rows"][0]["status"] == "excluded"
    assert result["rows"][1]["debit"] is None
    assert result["rows"][2]["imbalance"] == "0.01"
    assert result["totals"] == []


def test_company_selection_and_multiple_company_rejection():
    def header(name):
        return f"<STATICVARIABLES><SVCURRENTCOMPANY>{name}</SVCURRENTCOMPANY></STATICVARIABLES>"

    raw = envelope(header("Demo   workshop"), voucher())
    assert tally.analyse(raw, PERIOD, client_name="Demo Workshop")["has_company_header"]
    with pytest.raises(tally.DayBookError, match="differs"):
        tally.analyse(raw, PERIOD, client_name="Another client")
    with pytest.raises(tally.DayBookError, match="one company"):
        tally.analyse(envelope(header("One"), voucher(), header("Two")), PERIOD)
