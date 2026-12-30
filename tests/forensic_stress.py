"""Deterministic six-month allocation oracle over synthetic accepted links.

Run with python -m tests.forensic_stress --trials 5000. This exercises the
supplier controls directly. XML and bank acceptance have separate tests.
"""
from argparse import ArgumentParser
from collections import defaultdict
from decimal import Decimal
from random import Random

from app.accounting.supplier_controls import analyse

MONTHS = ["2026-11", "2026-12", "2027-01", "2027-02", "2027-03", "2027-04"]


def trial(seed):
    rng = Random(seed)
    items, payments = [], []
    expected = defaultdict(lambda: defaultdict(Decimal))
    gross = {}
    for supplier in range(6):
        gstin = f"33TEST{supplier:09d}"
        invoices = []
        for i in range(6):
            period = rng.choice(MONTHS)
            when = period + "-01"
            bill = f"INV-{i}"
            limit = Decimal(rng.randrange(100, 10**10)) / 100
            gross[gstin, bill] = limit
            item = dict(gstin=gstin, invoice=bill, payments=[], conflicting_rows=[],
                        register=[dict(date=when, period=period, gross=f"{limit:.2f}")],
                        purchases=[dict(date=when, period=period, amount=f"{limit:.2f}",
                                        supported=True, row=1+len(items))])
            invoices.append(item)
            items.append(item)

        for month in MONTHS:
            eligible = [i for i in invoices if i["register"][0]["period"] <= month]
            if not eligible:
                continue
            for _ in range(rng.randint(1, 5)):
                # Deliberately cluster several vouchers on the same date.
                day = month + rng.choice(["-01", "-05", "-28"])
                row = len(payments) + 100
                ref = dict(period=month, date=day, row=row, voucher=f"PAY-{row}")
                selected = rng.sample(eligible, rng.randint(1, len(eligible)))
                use_tds = len(selected) > 1 and rng.choice([True, False])
                total = Decimal(0)
                parts = []
                for n, item in enumerate(selected, 1):
                    key = gstin, item["invoice"]
                    value = rng.choice([gross[key], Decimal("0.01"),
                                        Decimal(rng.randrange(1, 10**10)) / 100])
                    expected[key][day] += value
                    total += value
                    parts.append(dict(gstin=gstin, invoice=key[1], amount=f"{value:.2f}", position=n))
                    item["payments"].append(dict(**ref, allocation=n, amount=f"{value:.2f}",
                                                  has_withholding=use_tds))
                withheld = Decimal("0.01") if use_tds else Decimal(0)
                voucher = dict(**ref, amount=f"{total:.2f}", allocations=parts,
                               bank=[dict(row=row, amount=f"{withheld-total:.2f}")])
                if withheld:
                    voucher["withholding"] = dict(tds_credit=f"{withheld:.2f}")
                payments.append(voucher)

    rng.shuffle(items)
    rng.shuffle(payments)
    for item in items:
        rng.shuffle(item["payments"])
    result = analyse(items, payments, MONTHS)
    histories = {(x["gstin"], x["invoice"]): x for x in result["excess_history"]}
    assert len(histories) == len(result["excess_history"])
    monthly = defaultdict(Decimal)
    uncovered = Decimal(0)
    for key, limit in gross.items():
        days = expected[key]
        allocated = sum(days.values(), Decimal(0))
        uncovered += max(0, limit - allocated)
        if allocated <= limit:
            assert key not in histories
            continue
        check = histories.pop(key)
        assert Decimal(check["excess"]) == allocated - limit
        # Independently calculate each prefix in rupees, without a running accumulator.
        flags = []
        for day, event in zip(sorted(days), check["events"], strict=True):
            before = sum(v for k, v in days.items() if k < day)
            change = max(0, days[day] - max(0, limit - before))
            assert event["date"] == day and Decimal(event["increase"]) == change
            assert Decimal(event["cumulative"]) == before + days[day]
            assert sum(Decimal(a["amount"]) for a in event["sources"]) == days[day]
            monthly[day[:7]] += change
            if change:
                flags.append(day)
        assert check["first_excess_date"] == flags[0]
    assert not histories and Decimal(result["uncovered"]) == uncovered
    for record in result["monthly"]:
        assert Decimal(record["excess"]) == monthly[record["period"]]
    return len(items), len(payments), sum(len(v["allocations"]) for v in payments)


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--trials", type=int, default=30)
    parser.add_argument("--seed", type=int, default=360)
    args = parser.parse_args()
    totals = [0, 0, 0]
    for offset in range(args.trials):
        current = trial(args.seed + offset)
        totals = [a + b for a, b in zip(totals, current, strict=True)]
        if (offset + 1) % 500 == 0 or offset + 1 == args.trials:
            print(f"{offset+1} trials, {totals[0]} bills, {totals[1]} vouchers, {totals[2]} shares", flush=True)
