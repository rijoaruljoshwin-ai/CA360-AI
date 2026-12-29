"""Synthetic ledgers with an independent Decimal oracle for all five classes."""
from copy import deepcopy
import csv
from decimal import Decimal
from io import StringIO
from random import Random

import pytest

from app.accounting import tally, trial_balance as tb
from tests.test_tally import envelope, posting, voucher, PERIOD, SAMPLE


def book(raw=None):
    return dict(tally.analyse(raw or envelope(voucher()), PERIOD), client_id="c1", document_id="doc-1")


def sheet(rows, doc="doc-1", period=PERIOD, client="c1"):
    out = StringIO()
    writer = csv.writer(out)
    writer.writerow(tb.COLUMNS)
    for row in rows:
        writer.writerow([client, doc, period, *row])
    return out.getvalue().encode()


BASE = [
    ("Synthetic bank", "asset", 0, 0, "24.50", 0),
    ("Synthetic customer", "income", 0, 0, 0, "24.50"),
]
STATEMENTS = [(k, "statement", 0, 0, "24.50" if k=="asset" else 0, "24.50" if k=="income" else 0)
              for k in tb.CLASSES]


def test_independently_balanced_statements_can_still_disagree():
    good = tb.compare(book(), sheet(BASE + STATEMENTS))
    assert good["status"] == good["statement_check"] == "agrees"
    changed = sheet(BASE + STATEMENTS).replace(b"statement,0,0,24.50", b"statement,0,0,24.51")
    changed = changed.replace(b"statement,0,0,0,24.50", b"statement,0,0,0,24.51")
    result = tb.compare(book(), changed)
    assert result["differences"] == 0
    assert result["statements"]["declared"]["equation_gap"] == "0.00"
    assert result["statement_check"] == result["status"] == "difference"
    assert result["statements"]["class_gaps"]["asset"] == "-0.01"
    assert result["statements"]["class_gaps"]["income"] == "0.01"


def test_offsetting_one_paise_differences_and_invalid_opening():
    check = tb.compare(book(), sheet(BASE).replace(b"24.50", b"24.51"))
    assert check["differences"] == 2 and check["status"] == "difference"
    assert check["totals"]["reported"]["gap"] == "0.00"
    check = tb.compare(book(), sheet(BASE).replace(b"asset,0,0",b"asset,0.01,0"))
    assert check["totals"]["opening"]["gap"] == "0.01"
    assert check["statements"] is None and check["status"]=="difference"


def test_excluded_duplicates_and_evidence_line_numbers():
    report = book(SAMPLE.read_bytes())
    move = tb.movements(report)
    assert move["debit"] == move["credit"] == "62725.25"
    rows = {r["ledger"]:r for r in move["rows"]}
    assert "Stationery" not in rows and "Payable" not in rows
    assert rows["Components"]["evidence"] == [{"voucher":1, "line":1}]
    controls = [(k,"asset",0,0,r["movement"]["dr"],r["movement"]["cr"]) for k,r in rows.items()]
    result = tb.compare(report, sheet(controls))
    assert result["differences"] == 0 and result["status"]=="incomplete" and not result["statements"]


def test_huge_amount_and_opposite_side_carry():
    huge="9999999999999999.99"
    report=book(envelope(voucher(debit="-"+huge,credit=huge)))
    result=tb.compare(report,sheet([
        ("Synthetic bank","asset",0,"0.01","9999999999999999.98",0),
        ("Synthetic customer","liability","0.01",0,0,"9999999999999999.98")]))
    assert result["status"]=="agrees" and result["statements"]["period_result"]=="0.00"


@pytest.mark.parametrize("invalid", [
    BASE[:1], BASE+BASE, BASE+[("SYNTHETIC BANK","asset",0,0,0,0)],
    BASE+STATEMENTS[:2], BASE+STATEMENTS*2, BASE+[("x","other",0,0,0,0)],
    BASE+[("x","income",1,1,0,0)], BASE+[("x","equity",0,0,1,1)],
    *[BASE+[("x","expense",0,0,x,0)] for x in ("", "0.001", "NaN", "1e2", "-1", "=A1", "0"*23)],
])
def test_invalid_controls(invalid):
    with pytest.raises(tb.BalanceError):
        tb.compare(book(),sheet(invalid))


@pytest.mark.parametrize("change", ["side","amount","position","debit","counts"])
def test_inconsistent_derived_vouchers_rejected(change):
    report=deepcopy(book())
    v=report["rows"][0]
    if change=="counts":
        report["counts"]["included"]+=1
    elif change in ("side","amount"):
        v["lines"][0][change]="Credit" if change=="side" else "-24.51"
    else:
        v[change] = 2 if change=="position" else "24.51"
    with pytest.raises(tb.BalanceError):
        tb.movements(report)


def sides(value):
    return max(0,value),max(0,-value)


@pytest.mark.parametrize("seed", [41, 192, 866])
def test_randomized_journals_with_opening_profit_losses_and_contra_entries(seed):
    rng = Random(seed)
    kinds = dict(zip("ABCDE",tb.CLASSES,strict=True))
    for _ in range(50):
        opening = {k:Decimal(rng.randint(-100000,100000))/100 for k in "ABDE"}
        opening["C"] = -sum(opening.values())
        closing = opening.copy()
        records = []
        for n in range(12):
            a,b,c=rng.sample(list(kinds),3)
            first,second = (Decimal(rng.randint(1,100000))/100 for _ in range(2))
            closing[a]+=first
            closing[b]+=second
            closing[c]-=first+second
            lines=[posting(a,"Yes",-first),posting(b,"Yes",-second),posting(c,"No",first+second)]
            rng.shuffle(lines)
            records.append(f'<VOUCHER VCHTYPE="Journal"><DATE>20261112</DATE><VOUCHERNUMBER>{n}</VOUCHERNUMBER>'
                           + "".join(lines) + "</VOUCHER>")
        controls=[(k,kind,*sides(opening[k]),*sides(closing[k])) for k,kind in kinds.items()]
        controls.extend((kind,"statement",0,0,*sides(closing[k])) for k,kind in kinds.items())
        rng.shuffle(controls)
        rng.shuffle(records)
        result=tb.compare(book(envelope(*records)),sheet(controls))
        assert result["status"] == "agrees"
        values=result["statements"]
        assert Decimal(values["period_result"]) == opening["D"]+opening["E"]-closing["D"]-closing["E"]
        assert Decimal(values["reconstructed"]["assets"]) == closing["A"]
        assert Decimal(values["reconstructed"]["equity"]) == -closing["C"]
        assert values["reconstructed"]["equation_gap"] == "0.00"
