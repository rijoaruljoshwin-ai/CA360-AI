"""Read-only scenarios for explicit supplier reductions and returned bank debits."""
from collections import Counter, defaultdict

from app.accounting import bank, bank_periods, invoice_trace as trace, tally
from app.accounting.financial_intelligence import money
from app.accounting.supplier_controls import _units


def opening(window, prior):
    """Check both ledgers separately, without assuming a zero opening."""
    first = window["months"][0]
    result = dict(period=first["period"], bank_opening=first["bank_opening"],
                  books_opening=first["books_opening"], status="unverified")
    if prior is None:
        return result
    if (prior["client_id"] != window["client_id"] or prior["ledger"] != window["ledger"]
            or prior["version"] != bank.BALANCE_VERSION
            or prior["status"] != "APPROVED" or prior["daybook_status"] != "APPROVED"
            or prior["balances"]["status"] != "consistent"
            or not prior["updated_by"] or prior["updated_by"] in (prior["preparer"], prior["importer"])
            or bank_periods._period_number(first["period"]) - bank_periods._period_number(prior["period"]) != 1):
        raise trace.TraceError("Select an independently approved preceding month for the same client and ledger.")
    result.update(prior_period=prior["period"], review_id=prior["review_id"],
                  fingerprint=prior["fingerprint"], statement_sha256=prior["statement_sha256"],
                  daybook_sha256=prior["daybook_sha256"], reviewer=prior["updated_by"])
    for name in ("bank", "books"):
        closing = prior["balances"][name + "_closing"]
        result[name + "_closing"] = closing
        result[name + "_gap"] = money(_units(first[name + "_opening"]) - _units(closing))
    result["status"] = "agrees" if result["bank_gap"] == result["books_gap"] == "0.00" else "difference"
    return result


def reduction(xml, row, ledger):
    """Accept only a full supplier debit against one original purchase bill."""
    if row["category"] not in {"Credit note", "Debit note"} or row["status"] != "included":
        return None
    try:
        party = tally._field(xml, "PARTYLEDGERNAME")
        gstin = tally._field(xml, "PARTYGSTIN")
        entries = [e for e in xml if e.tag in tally._LEDGERS]
        bills = list(xml.iter("BILLALLOCATIONS.LIST"))
        if not party or len(entries) != len(row["lines"]) or len(bills) != 1:
            return None
        bill = bills[0]
        key = trace._key(gstin, tally._field(bill, "NAME"))
        amount = _units(row["debit"])
        if (not key or trace._key(gstin, tally._field(xml, "REFERENCE")) != key
                or tally._field(bill, "BILLTYPE") != "Agst Ref"
                or tally._field(bill, "CURRENCYNAME").casefold() not in {"", "inr", "rs", "rs.", "₹"}
                or tally._paise(tally._field(bill, "AMOUNT")) != -amount):
            return None
        supplier_line = None
        for i, (entry, line) in enumerate(zip(entries, row["lines"], strict=True), 1):
            name = line["ledger"]
            if name.casefold() in {ledger.casefold(), trace.TDS_LEDGER.casefold()} or "cheque" in line:
                return None
            if name.casefold() == party.casefold():
                if (name != party or supplier_line or entry.findall("BILLALLOCATIONS.LIST") != bills
                        or tally._paise(line["amount"]) != -amount):
                    return None
                supplier_line = i
            elif tally._paise(line["amount"]) <= 0:
                return None
        if supplier_line:
            return dict(key=key, party=party, line=supplier_line, amount=amount)
    except tally.DayBookError:
        return None
    return None


def _returns(window, standalone):
    result = {}
    for group in window.get("reversal_groups", []):
        if group["status"] not in {"partial", "offset"}:
            continue
        original, = [r for r in group["rows"] if not r.get("reversal_of")]
        credits = [r for r in group["rows"] if r.get("reversal_of")]
        if (original["source_status"] != "matched" or _units(original["amount"]) >= 0
                or any((r["period"], r["row"]) not in standalone or r["refs"] or r["period"] <= original["period"]
                       for r in credits)):
            continue
        result[original["period"], original["row"]] = (original, credits)
    return result


def worksheet(groups, pending, conflicts, adjustments, candidates, positions, window, unassigned, standalone):
    """Replay on separate links. Never upgrade a withheld allocation in the original report."""
    returns = _returns(window, standalone)
    if not adjustments and not returns:
        return []
    notes = defaultdict(list)
    counts = Counter(bank.voucher_key(a["voucher"]) for a in adjustments)
    for a in adjustments:
        candidate = candidates.get(a["row"])
        if not candidate or counts[bank.voucher_key(a["voucher"])] != 1:
            continue
        key = candidate["key"]
        group = groups.get(key)
        if trace._purchase_problem(group):
            continue
        purchase = group["purchases"][0]
        if purchase["party"] == candidate["party"] and purchase["date"] <= a["date"]:
            notes[key].append((a, candidate))
    # One excessive or invalid note blocks the entire affected reference.
    released = set()
    for key, entries in notes.items():
        if sum(c["amount"] for _, c in entries) <= _units(groups[key]["register"][0]["gross"]):
            released.update(a["row"] for a, _ in entries)
    held = defaultdict(list)
    for key, rows in conflicts.items():
        remaining = [n for n in rows if n not in released]
        if remaining:
            held[key] = remaining

    affected = set(notes)
    returned = {}
    replay = []
    for payment in pending:
        p = dict(payment)
        replay.append(p)
        if (not p.get("return_check") or len(p["bank"]) != 1 or len(p["allocations"]) != 1
                or p.get("withholding") or p.get("reference_check")):
            continue
        month, _ = positions[p["row"]]
        entry = p["bank"][0]
        pair = returns.get((month, entry["row"]))
        if not pair:
            continue
        original, credits = pair
        if original["id"] != entry["id"] or original["amount"] != entry["amount"]:
            continue
        del p["return_check"]
        returned[p["row"]] = credits
        part = p["allocations"][0]
        affected.add((part["gstin"], part["invoice"]))

    copies = {k: dict(g, payments=[]) for k, g in groups.items()}
    trace._resolve_batches(replay, copies, held, [])
    output = []
    for key in sorted(affected):
        group = copies.get(key)
        if trace._purchase_problem(group):
            continue
        src = group["register"][0]
        row = dict(gstin=key[0], invoice=key[1], gross=src["gross"], status="withheld", events=[])
        output.append(row)
        if unassigned or held.get(key):
            continue
        events = row["events"]
        for a, c in notes.get(key, []):
            period, n = positions[a["row"]]
            events.append(dict(kind="note_reduction", period=period, date=a["date"], row=n,
                               reference=a["voucher"], line=c["line"], amount=money(c["amount"])))
        for p in group["payments"]:
            period, n = positions[p["row"]]
            events.append(dict(kind="supplier_share", period=period, date=p["date"], row=n,
                               reference=p["voucher"], line=p["allocation"], amount=p["amount"]))
            for r in returned.get(p["row"], []):
                events.append(dict(kind="bank_return", period=r["period"], date=r["date"], row=r["row"],
                                   reference=r["id"], original=r["reversal_of"], amount=r["amount"]))
        events.sort(key=lambda e: (e["date"], e["kind"], e["row"]))
        amounts = Counter()
        for event in events:
            amounts[event["kind"]] += _units(event["amount"])
        net = _units(src["gross"]) - amounts["note_reduction"] - amounts["supplier_share"] + amounts["bank_return"]
        row.update(status="review_scenario", reductions=money(amounts["note_reduction"]),
                   shares=money(amounts["supplier_share"]), returned=money(amounts["bank_return"]),
                   uncovered=money(max(0, net)), excess=money(max(0, -net)))
    return output
