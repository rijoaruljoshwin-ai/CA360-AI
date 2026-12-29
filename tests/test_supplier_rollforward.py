"""Cross-period labelled scenarios and deterministic randomized regressions."""
from copy import deepcopy
from random import Random
from xml.etree import ElementTree as ET

import pytest

from app.accounting import bank, bank_periods, supplier_rollforward, tally
from tests.test_invoice_trace import SAMPLES


def fixture(month):
    return [(SAMPLES / ("synthetic_rollforward_" + month + suffix)).read_bytes()
            for suffix in ("_register.csv", "_portal.csv", ".xml", "_bank.csv")]


def evaluate(files=None, periods=("2026-11", "2026-12")):
    sources, ranges = [], []
    for period, (register, portal, xml, statement) in zip(
        periods, files or [fixture("nov"), fixture("dec")], strict=True
    ):
        report = bank.reconcile(statement, tally.analyse(xml, period))
        report.update(client_id="c1", status="APPROVED", daybook_status="APPROVED",
                      review_id="r-"+period, fingerprint=period, importer="maker",
                      preparer="maker", daybook_id="d-"+period, statement_id="s-"+period)
        sources.append((register, portal, xml, report))
        ranges.append((report, bank_periods.cheque_evidence(xml, report["ledger"])))
    window = bank_periods.compare(ranges)
    window.update(status="APPROVED", review_id="range", fingerprint="range-hash")
    return supplier_rollforward.compare(sources, window)


def test_partial_payment_and_tds_across_months():
    data = evaluate()
    a,b,c = data["items"]
    assert data["totals"] == {"supplier_debit":"20800.00","bank_debit":"20600.00","tds_credit":"200.00"}
    assert [a["supplier_allocated"],b["supplier_allocated"],c["supplier_allocated"]] == ["11800.00","9000.00",None]
    assert [a["gross_less_allocated"],b["gross_less_allocated"]] == ["0.00","440.00"]
    assert b["tax_difference"] == "90.00"
    assert a["linked_amount"] is None and a["status"] == "review"
    assert [(p["period"],p["row"]) for p in a["payments"]] == [("2026-11",3),("2026-12",2)]
    assert [(p["period"], p["bank"][0]["row"]) for p in data["payments"]] == [("2026-11",2),("2026-12",2)]


@pytest.mark.parametrize("date_replace", [False, True])
def test_cross_financial_year(date_replace):
    files = [fixture("nov"), fixture("dec")]
    if date_replace:
        files = [[x.replace(b"2026-11",b"2027-03").replace(b"202611",b"202703").replace(b"Nov 2026",b"Mar 2027") for x in files[0]],
                 [x.replace(b"2026-12",b"2027-04").replace(b"202612",b"202704").replace(b"Dec 2026",b"Apr 2027") for x in files[1]]]
    report = evaluate(files, ("2027-03","2027-04") if date_replace else ("2026-11","2026-12"))
    assert report["items"][1]["gross_less_allocated"] == "440.00"


def test_penny_short_blocks_connected_payments():
    files = [fixture("nov"),fixture("dec")]
    files[1][3] = files[1][3].replace(b"19600,",b"19599.99,").replace(b"19400,39000,19400",b"19400.01,39000,19400.01")
    report = evaluate(files)
    assert not report["payments"] and report["totals"]["supplier_debit"] == "0.00"
    assert all(i["supplier_allocated"] is None for i in report["items"])
    assert report["items"][1]["tax_difference"] == "90.00"


@pytest.mark.parametrize("kind", ["Debit Note", "Credit Note", "Journal"])
def test_adjustment_requires_review_and_blocks_connected_shares(kind):
    files = [fixture("nov"),fixture("dec")]
    xml = ET.fromstring(files[1][2])
    note = deepcopy(xml.find("TALLYMESSAGE")[0])
    note.set("VCHTYPE",kind)
    note.find("VOUCHERNUMBER").text = "NOTE-01"
    note.find("REFERENCE").text = "INV-002"
    note.find(".//BILLALLOCATIONS.LIST/NAME").text = "INV-002"
    xml.find("TALLYMESSAGE").append(note)
    files[1][2] = ET.tostring(xml)
    report = evaluate(files)
    assert not report["payments"]
    assert report["adjustments"][0]["voucher"] == "NOTE-01"
    assert report["items"][1]["tax_difference"] == "90.00"
    assert report["items"][1]["supplier_allocated"] is None


def test_duplicate_bill_across_months_does_not_merge():
    files = [fixture("nov"),fixture("dec")]
    for idx in (0,1,2):
        files[1][idx] = files[1][idx].replace(b"INV-003",b"INV-001")
    report = evaluate(files)
    assert not report["payments"]
    assert len(report["items"][0]["register"]) == 2


@pytest.mark.parametrize("seed", [101, 289, 640])
def test_shuffled_vouchers_and_invoice_rows(seed):
    rng = Random(seed)
    files = [fixture("nov"),fixture("dec")]
    for month in files:
        for i in (0,1):
            h,*rows = month[i].splitlines()
            rng.shuffle(rows)
            month[i] = b"\n".join([h,*rows])+b"\n"
        root = ET.fromstring(month[2])
        msg = root.find("TALLYMESSAGE")
        entries = list(msg)
        rng.shuffle(entries)
        msg[:] = entries
        month[2] = ET.tostring(root)
    result = evaluate(files)
    assert [i["supplier_allocated"] for i in result["items"]] == ["11800.00","9000.00",None]
    assert result["totals"]["tds_credit"] == "200.00"


@pytest.mark.parametrize("seed", [173, 443])
def test_many_suppliers_same_invoice_numbers_and_one_paise_disputes(seed):
    # 80 independent suppliers, identical invoice IDs and amounts. A short
    # December payment also withholds that supplier's connected November debit.
    rng = Random(seed)
    files = []
    for month in ("nov","dec"):
        original = fixture(month)
        register = original[0].decode().splitlines()
        portal = original[1].decode().splitlines()
        vouchers = [ET.tostring(v,encoding="unicode") for v in ET.fromstring(original[2]).find("TALLYMESSAGE")]
        rows = [[],[],[]]
        statement = []
        for n in range(80):
            gstin = f"33TEST{n:09}"
            def convert(s):
                return (s.replace("33AAACV1234F1Z2",gstin)
                         .replace("Practice supplier 1",f"Supplier {n}")
                         .replace("PART-01",f"P-{n}").replace("PAY-77",f"Q-{n}")
                         .replace("B-01",f"A-{n}").replace("B-02",f"B-{n}").replace("B-03",f"C-{n}"))
            for dest, src in zip(rows, (register[1:],portal[1:],vouchers), strict=True):
                dest.extend(convert(s) for s in src)
            debit = 100000 if month=="nov" else 1960000 - (1 if n%4==0 else 0)
            statement.append((n,debit))
        for r in rows: rng.shuffle(r)
        rng.shuffle(statement)
        opening = 400000000 if month=="nov" else 392000000
        close = opening-sum(d for _,d in statement)
        book_close = opening-(8000000 if month=="nov" else 156800000)
        fmt=lambda n:f"{n//100}.{n%100:02d}"
        csv = ["transaction_id,date,ledger,currency,debit,credit,voucher_refs,running_balance,bank_opening,bank_closing,books_opening,books_closing"]
        running = opening
        for index,(n,debit) in enumerate(statement):
            running -= debit
            controls = ",".join(map(fmt,(opening,close,opening,book_close))) if index==0 else ",,,"
            day = "2026-11-14" if month=="nov" else "2026-12-04"
            ref = f"P-{n}" if month=="nov" else f"Q-{n}"
            csv.append(f"{month}-{n},{day},Practice bank,INR,{fmt(debit)},,{ref},{fmt(running)},{controls}")
        files.append([("\n".join([register[0],*rows[0]])+"\n").encode(),
                      ("\n".join([portal[0],*rows[1]])+"\n").encode(),
                      ("<ENVELOPE><TALLYMESSAGE>"+"".join(rows[2])+"</TALLYMESSAGE></ENVELOPE>").encode(),
                      ("\n".join(csv)+"\n").encode()])
    data = evaluate(files)
    assert len(data["payments"]) == 120 and len(data["unlinked"]) == 40
    assert data["totals"]["supplier_debit"] == "1248000.00"
    assert data["totals"]["tds_credit"] == "12000.00"
    for item in data["items"]:
        n = int(item["gstin"][6:])
        expected = {"INV-001":"11800.00","INV-002":"9000.00","INV-003":None}[item["invoice"]]
        assert item["supplier_allocated"] == (None if n%4==0 else expected)


def test_declared_return_in_later_month_withholds_connected_group():
    files = [fixture("nov"), fixture("dec")]
    for i in (0,1):
        rows = files[i][3].splitlines()
        rows[0] += b",reversal_of"
        rows[1] += b","
        if i == 1:
            rows[1] = rows[1].replace(b"19400,39000,19400",b"19400,39000,20400")
            rows.append(b"RET-PART,2026-12-05,Practice bank,INR,,1000,,20400,,,,,PART-BANK")
        files[i][3] = b"\n".join(rows)+b"\n"
    report = evaluate(files)
    assert not report["payments"] and report["totals"]["bank_debit"] == "0.00"
    assert any(p.get("return_check") for p in report["unlinked"])
    assert report["items"][1]["tax_difference"] == "90.00"
