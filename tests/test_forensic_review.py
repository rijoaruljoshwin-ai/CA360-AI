"""Synthetic, independent checks of Day Book screening and its review boundaries."""
from copy import deepcopy
from decimal import Decimal
from random import Random
from xml.etree import ElementTree as ET

import pytest

from app.accounting import forensic_review, tally
from tests.test_tally import PERIOD, SAMPLE, envelope, posting, voucher
from tests.test_withholding import BOOK as TDS_BOOK
from tests.test_bill_allocations import BOOK

SUPPLIER = "33AAACV1234F1Z2"


def screen(raw, cid="c1"):
    report = forensic_review.analyse(raw, PERIOD, cid)
    result = report.pop("forensics")
    assert report == tally.analyse(raw, PERIOD)
    return result


def journal(number, *legs):
    lines = "".join(posting(name, "Yes" if amount < 0 else "No", amount) for name, amount in legs)
    return (f'<VOUCHER VCHTYPE="Journal"><DATE>20261119</DATE>'
            f'<VOUCHERNUMBER>{number}</VOUCHERNUMBER>{lines}</VOUCHER>')


def repeated_batch(raw=BOOK):
    root = ET.fromstring(raw)
    group = root.find("TALLYMESSAGE")
    payment = deepcopy(group[-1])
    payment.find("VOUCHERNUMBER").text = "PAY-NEW"
    payment.find("DATE").text = "20261124"
    group.append(payment)
    return ET.tostring(root)


def parts(number, amount, supplier=SUPPLIER, bill="INV-001", *, purchase=False, party="Supplier"):
    kind, ref = ("Purchase", "New Ref") if purchase else ("Payment", "Agst Ref")
    signed = amount if purchase else -amount
    line = posting(party, "No" if purchase else "Yes", signed)
    allocation = (f"<BILLALLOCATIONS.LIST><NAME>{bill}</NAME><BILLTYPE>{ref}</BILLTYPE>"
                  f"<AMOUNT>{signed}</AMOUNT></BILLALLOCATIONS.LIST>")
    line = line.replace("</ALLLEDGERENTRIES.LIST>", allocation + "</ALLLEDGERENTRIES.LIST>")
    other = posting("Purchases" if purchase else "Bank", "Yes" if purchase else "No", -signed)
    return (f'<VOUCHER VCHTYPE="{kind}"><DATE>20261115</DATE><VOUCHERNUMBER>{number}</VOUCHERNUMBER>'
            f'<PARTYGSTIN>{supplier}</PARTYGSTIN><PARTYLEDGERNAME>{party}</PARTYLEDGERNAME>'
            f'<REFERENCE>{bill}</REFERENCE>{line}{other}</VOUCHER>')


def test_held_and_excluded_payments_never_inflate_bill_totals():
    result = screen(SAMPLE.read_bytes())
    flag, = result["findings"]
    assert flag["code"] == "repeated_payment_number"
    assert [s["position"] for s in flag["sources"]] == [9, 10]
    assert result["affected_count"] == 2
    assert result["unsupported_bill_positions"] == [1, 3]
    cancelled = parts("P", 500).replace("<DATE>", "<ISCANCELLED>Yes</ISCANCELLED><DATE>")
    assert screen(envelope(parts("P", 500), cancelled))["findings"] == []


@pytest.mark.parametrize("raw", [BOOK, TDS_BOOK])
def test_multibill_payment_uses_shares_never_parent_or_cash_twice(raw):
    assert not screen(raw)["findings"]
    data = screen(repeated_batch(raw))
    assert data["affected_count"] == 2
    a, b = data["findings"]
    assert [f["code"] for f in [a,b]] == ["overallocated_bill"] * 2
    assert [f["detail"]["excess"] for f in [a,b]] == ["11800.00","8560.00"]
    assert [s["amount"] for s in b["sources"]] == ["9440.00","9000.00","9000.00"]
    assert b["sources"][-1]["allocation"] == 2
    assert b["sources"][-1]["position"] == 4


def test_parties_supplier_ids_and_invoice_punctuation_do_not_collide():
    raw = envelope(parts("p",100), parts("q",100,bill="INV/001"),
                   parts("r",100,supplier="33OTHER00000001"), parts("s",100,party="Another"))
    assert screen(raw)["findings"] == []
    flag, = screen(envelope(parts("p",100),parts("q",100,bill="inv-001")))["findings"]
    assert flag["code"] == "repeated_bill_share"
    assert "excess" not in flag["detail"]


def test_ambiguous_bill_or_invalid_bills_are_never_certified():
    original = parts("B",100,purchase=True)
    payment = parts("P1",100)
    second = parts("P2",100)
    invalid = parts("X",100,purchase=True).replace("New Ref","Agst Ref")
    flag, = screen(envelope(original,invalid,payment,second))["findings"]
    assert flag["code"] == "repeated_bill_share" and "gross" not in flag["detail"]
    bad = second.replace("Agst Ref","New Ref")
    result = screen(envelope(original,payment,bad))
    assert result["findings"] == [] and result["unsupported_bill_positions"] == [3]


@pytest.mark.parametrize("seed", [301, 709, 1031])
def test_random_instalments_and_one_paise_overages(seed):
    rng = Random(seed)
    for n in range(50):
        a, b = (Decimal(rng.randrange(5,10**10))/100 for _ in range(2))
        if n % 5 == 0:
            b = a
        delta = Decimal(rng.choice([-1,0,1,10]))/100
        lines = [parts("B",a+b-delta,purchase=True),parts("P-1",a),parts("P-2",b)]
        rng.shuffle(lines)
        review = screen(envelope(*lines))
        if delta <= 0:
            assert not review["findings"]
        else:
            flag, = review["findings"]
            assert flag["code"] == "overallocated_bill"
            assert Decimal(flag["detail"]["allocated"]) == a+b
            assert Decimal(flag["detail"]["excess"]) == delta
            for entry in flag["sources"]:
                assert f"<AMOUNT>{'-' if entry['role']=='allocation' else ''}" in lines[entry["position"]-1]


def test_opposite_journal_preserves_multiplicity_and_ignores_order():
    a = journal("A",("Bank",-1),("Bank",-2),("Accrual",3))
    b = journal("B",("Accrual",-3),("Bank",2),("Bank",1))
    c = journal("C",("Accrual",-3),("Bank",3))
    d = journal("D",("Suspense",-101),("Suspense",101))
    result = screen(envelope(a,c,b,d))
    offset, pair = result["findings"]
    assert offset["code"]=="offset_journal" and offset["sources"][0]["position"]==4
    assert pair["code"]=="opposite_journals"
    assert [s["position"] for s in pair["sources"]] == [1,3]
    assert result["affected_count"] == 3
    assert not screen(envelope(a,c))["findings"]


def test_journal_peer_group_sample_and_threshold_boundary():
    def records(n,amount):
        lines=[journal(i,("Rent",-100),("Bank",100)) for i in range(n)]
        lines.extend([journal("Other",("Fees",-1),("Bank",1)),
                      journal("Test",("Rent",-amount),("Bank",amount))])
        return screen(envelope(*lines))
    assert not records(6, 9000)["findings"]
    assert not records(7, 300)["findings"]
    result=records(7, Decimal("300.01"))
    flag, = result["findings"]
    assert flag["code"]=="journal_outlier" and result["affected_count"]==1
    assert flag["detail"]==dict(q1="100.00", q3="100.00", cutoff="300.00", peer_count=8)
    assert flag["sources"][-1] == {"position":9,"role":"above_cutoff"}


def test_cheque_reuse_requires_same_ledger_and_complete_instruments():
    def payment(number, ledger):
        tag = ("<BANKALLOCATIONS.LIST><TRANSACTIONTYPE>Cheque</TRANSACTIONTYPE>"
               "<INSTRUMENTNUMBER>001</INSTRUMENTNUMBER><INSTRUMENTDATE>20261105</INSTRUMENTDATE>"
               "<AMOUNT>24.50</AMOUNT></BANKALLOCATIONS.LIST>")
        v = voucher(number, "Payment").replace("Synthetic customer",ledger)
        return v.replace("<AMOUNT>24.50</AMOUNT>","<AMOUNT>24.50</AMOUNT>"+tag)
    a,b=payment("P1","Bank A"),payment("P2","Bank A")
    assert not screen(envelope(a,payment("P2","Bank B")))["findings"]
    assert not screen(envelope(a,b.replace("20261105</INSTRUMENTDATE>","invalid</INSTRUMENTDATE>")))["findings"]
    flag, = screen(envelope(a,b))["findings"]
    assert flag["code"]=="reused_cheque" and flag["sources"][0]["line"]==2


def test_large_reversal_cluster_is_one_linear_size_group():
    rows = [journal(i,("Bank",v),("Accrual",-v)) for i in range(tally.MAX_VOUCHERS)
            for v in [100 if i%2 else -100]]
    flag, = screen(envelope(*rows))["findings"]
    assert len(flag["sources"]) == tally.MAX_VOUCHERS


def test_purchase_limit_ambiguous_even_when_originals_use_different_party_ledgers():
    raw = envelope(parts("B1", 100, purchase=True), parts("B2", 100, purchase=True, party="Alternative"),
                   parts("P1", 100), parts("P2", 100))
    flag, = screen(raw)["findings"]
    assert flag["code"] == "repeated_bill_share"
    assert flag["detail"]["supported_purchases"] == 2
    assert "excess" not in flag["detail"]


def test_fingerprint_binds_raw_bytes_scope_and_order():
    raw = repeated_batch()
    data = screen(raw)
    assert screen(raw) == data
    assert len({data["fingerprint"], screen(raw + b" ")["fingerprint"],
                screen(raw, "c2")["fingerprint"]}) == 3


def test_amounts_larger_than_binary_float_exact_range_are_preserved():
    large = Decimal("90071992547409.93")
    raw = envelope(parts("B", large, purchase=True), parts("P1", large), parts("P2", Decimal("0.01")))
    flag, = screen(raw)["findings"]
    assert flag["detail"]["allocated"] == "90071992547409.94"
    assert flag["detail"]["excess"] == "0.01"


def edge(number, source, destination, amount=100):
    return journal(number, (source, amount), (destination, -amount))


def test_simple_cycles_do_not_include_chains_branches_or_reversals():
    group = [edge("1", "B", "C"), edge("2", "A", "B"), edge("3", "C", "A")]
    flag, = screen(envelope(*group))["findings"]
    assert flag["code"] == "journal_cycle"
    assert flag["detail"] == {"per_voucher": "100.00", "ledger_count": 3}
    assert [s["step"] for s in flag["sources"]] == [2, 1, 3]
    for extra in (edge("4", "A", "B"), edge("4", "C", "D"), edge("4", "D", "B")):
        assert not screen(envelope(*group, extra))["findings"]
    assert not screen(envelope(*group[:2], edge("3", "C", "A", Decimal("100.01"))))["findings"]
    assert not screen(envelope(*group[:2]))["findings"]
    assert not screen(envelope(*group[:2], group[2].replace("<DATE>", "<ISOPTIONAL>Yes</ISOPTIONAL><DATE>")))["findings"]
    pair, = screen(envelope(group[0], edge("4", "C", "B")))["findings"]
    assert pair["code"] == "opposite_journals"


@pytest.mark.parametrize("rng_seed", [9941, 3602])
def test_permuted_disjoint_cycles_recover_ledger_sequence(rng_seed):
    rng = Random(rng_seed)
    for _ in range(35):
        movements = []
        expected = []
        for name in ("A", "B", "C"):
            ledgers = [f"{name}-{i:02d}" for i in range(rng.randrange(3, 18))]
            expected.append(ledgers)
            movements.extend((a, b) for a, b in zip(ledgers, ledgers[1:] + ledgers[:1]))
        rng.shuffle(movements)
        raw = envelope(*(edge(i, a, b, Decimal("231.41")) for i, (a, b) in enumerate(movements)))
        data = screen(raw)
        assert data["affected_count"] == len(movements)
        assert [f["code"] for f in data["findings"]] == ["journal_cycle"] * 3
        for f, names in zip(data["findings"], expected, strict=True):
            ordered = sorted(f["sources"], key=lambda s: s["step"])
            assert [movements[s["position"] - 1][0] for s in ordered] == names


def test_long_cycle_is_iterative_and_bounded_by_voucher_count():
    size = tally.MAX_VOUCHERS
    raw = envelope(*(edge(i, f"L{i}", f"L{(i + 1) % size}") for i in range(size)))
    flag, = screen(raw)["findings"]
    assert flag["code"] == "journal_cycle"
    assert flag["detail"]["ledger_count"] == size
    assert len(flag["sources"]) == size


@pytest.mark.parametrize("rng_seed", [113, 3727, 5555])
def test_nearest_rank_cutoff_with_uneven_peer_groups(rng_seed):
    from math import ceil

    rng = Random(rng_seed)
    for n in range(8, 41):
        values = [Decimal(rng.randrange(1, 1000000)) / 100 for _ in range(n - 1)]
        ranked = sorted(values)
        lower, upper = ranked[ceil(n / 4) - 1], ranked[ceil(3 * n / 4) - 1]
        boundary = max(3 * upper, 4 * upper - 3 * lower)
        if boundary <= ranked[-1]:
            continue
        values.append(boundary + (Decimal("0.01") if n % 2 else 0))
        rng.shuffle(values)
        raw = envelope(*(edge(i, "Expenses", "Bank", v) for i, v in enumerate(values)))
        review = screen(raw)
        if n % 2:
            group, = review["findings"]
            assert group["code"] == "journal_outlier"
            assert Decimal(group["detail"]["cutoff"]) == boundary
            assert review["affected_count"] == 1
            item, = [v for v in group["sources"] if v["role"] == "above_cutoff"]
            assert values[item["position"] - 1] == max(values)
        else:
            assert not review["findings"]
