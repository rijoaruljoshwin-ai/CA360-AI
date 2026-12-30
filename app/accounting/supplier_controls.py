"""Independent checks over the selected purchase and payment evidence, in paise."""
from calendar import monthrange
from collections import Counter, defaultdict
from datetime import date

from app.accounting.financial_intelligence import money
from app.accounting.invoice_trace import TraceError, _purchase_problem


def _units(value):
    # Internal, canonical two-decimal text only. Never parse submitted CSV here.
    return int(value.replace(".", ""))


def _require(condition):
    if not condition:
        raise TraceError("Supplier controls do not reconcile. Check the selected evidence.")


def _payments(accepted):
    """Tie each invoice link back to one declared share and each debit to one voucher."""
    shares = {}
    movements = defaultdict(Counter)
    seen_rows = set()
    seen_vouchers = set()
    for voucher in accepted:
        month, row = voucher["period"], voucher["row"]
        _require((month, row) not in seen_vouchers)
        seen_vouchers.add((month, row))
        _require(voucher["date"][:7] == month)
        debit = _units(voucher["amount"])
        withheld = _units(voucher.get("withholding", {}).get("tds_credit", "0.00"))
        cash = 0
        for entry in voucher["bank"]:
            key = (month, entry["row"])
            amount = -_units(entry["amount"])
            _require(key not in seen_rows and amount > 0)
            seen_rows.add(key)
            cash += amount
        _require(cash > 0 and withheld >= 0 and debit == cash + withheld)
        declared = 0
        for part in voucher["allocations"]:
            key = (month, row, part["position"])
            amount = _units(part["amount"])
            _require(key not in shares and amount > 0)
            shares[key] = (part["gstin"], part["invoice"], amount, voucher["date"],
                           voucher["voucher"], "withholding" in voucher)
            declared += amount
        _require(declared == debit)
        movements[month].update(supplier_debit=debit, bank_debit=cash, tds_credit=withheld)
    return shares, movements


def _excess_history(item, gross, expected, increments):
    """Recompute by voucher date. Same-day rows have no implied posting order."""
    grouped = defaultdict(list)
    for link in item["payments"]:
        grouped[link["date"]].append(link)
    running = 0
    events = []
    first = None
    for day, links in sorted(grouped.items()):
        before = max(0, running - gross)
        subtotal = sum(_units(link["amount"]) for link in links)
        running += subtotal
        increase = max(0, running - gross) - before
        if increase:
            first = first or day
            increments[day[:7]] += increase
        # Physical row numbers are qualified by day[:7]. Keep bank and TDS
        # evidence once on the parent payment even for shared batches.
        sources = [
            {k: link[k] for k in ("row", "allocation", "amount", "voucher", "has_withholding")}
            for link in sorted(links, key=lambda x: (x["row"], x["allocation"]))
        ]
        events.append(dict(date=day, subtotal=money(subtotal), cumulative=money(running),
                           increase=money(increase), sources=sources))
    _require(first and running - gross == expected)
    purchase = item["purchases"][0]
    return dict(gstin=item["gstin"], invoice=item["invoice"], gross=money(gross),
                purchase_period=purchase["period"], purchase_row=purchase["row"],
                first_excess_date=first, excess=money(expected), events=events)


def analyse(items, accepted, periods):
    """Roll each bill separately, preserving over-allocations across month ends."""
    shares, movements = _payments(accepted)
    year, month = map(int, periods[-1].split("-"))
    cutoff = date(year, month, monthrange(year, month)[1])
    suppliers = defaultdict(Counter)
    histories, increments = [], Counter()
    excluded = 0
    for item in items:
        supplier = item["gstin"]
        summary = suppliers[supplier]
        if _purchase_problem(item) or item["conflicting_rows"]:
            _require(not item["payments"])
            item["control"] = None
            summary["excluded"] += 1
            excluded += 1
            continue
        source = item["register"][0]
        gross = _units(source["gross"])
        summary["included"] += 1
        summary["gross"] += gross
        movements[source["period"]]["gross"] += gross
        paid = Counter()
        for payment in item["payments"]:
            period = payment["period"]
            key = (period, payment["row"], payment["allocation"])
            amount = _units(payment["amount"])
            identity = (supplier, item["invoice"], amount, payment["date"],
                        payment["voucher"], payment["has_withholding"])
            _require(source["date"] <= payment["date"] and shares.pop(key, None) == identity)
            paid[period] += amount

        remaining = gross
        for period in sorted(paid):
            applied = min(remaining, paid[period])
            movements[period]["applied"] += applied
            movements[period]["excess"] += paid[period] - applied
            remaining -= applied
        excess = sum(paid.values()) - gross + remaining
        if excess:
            histories.append(_excess_history(item, gross, excess, increments))
        age = (cutoff - date.fromisoformat(source["date"])).days
        _require(age >= 0)
        band = "age_0_30" if age <= 30 else "age_31_60" if age <= 60 else "age_61_plus"
        summary[band] += remaining
        summary["uncovered"] += remaining
        summary["excess"] += excess
        item["control"] = dict(age_days=age, uncovered=money(remaining), excess=money(excess),
                               has_payment_evidence=bool(paid))
    _require(not shares and movements.keys() <= set(periods))

    monthly = []
    opening = 0
    totals = Counter()
    for period in periods:
        m = movements[period]
        _require(m["supplier_debit"] == m["applied"] + m["excess"])
        _require(increments[period] == m["excess"])
        closing = opening + m["gross"] - m["applied"]
        _require(closing >= 0)
        monthly.append(dict(period=period, opening=money(opening), closing=money(closing),
                            **{k: money(m[k]) for k in ("gross", "supplier_debit", "bank_debit",
                                                       "tds_credit", "applied", "excess")}))
        totals.update(m)
        opening = closing
    _require(opening == sum(s["uncovered"] for s in suppliers.values()))
    _require(totals["excess"] == sum(s["excess"] for s in suppliers.values()))
    rows = []
    for gstin, amounts in sorted(suppliers.items()):
        count = amounts["included"]
        rows.append(dict(gstin=gstin, included=count, excluded=amounts["excluded"],
                         **{k: money(amounts[k]) if count else None for k in
                            ("gross", "uncovered", "excess", "age_0_30", "age_31_60", "age_61_plus")}))
    included = len(items) - excluded
    return {
        "as_of": cutoff.isoformat(), "included": included, "excluded": excluded,
        "uncovered": money(opening) if included else None,
        "excess": money(totals["excess"]) if included else None,
        "monthly": monthly, "suppliers": rows, "excess_history": histories,
    }
