"""Follow outstanding book postings across approved, consecutive INR comparisons."""

from calendar import monthrange
from collections import Counter, defaultdict
from datetime import date

from app.accounting import reversals, tally
from app.accounting.bank import BALANCE_VERSION, CLOSED, voucher_key
from app.accounting.financial_intelligence import money

VERSION = 1
MAX_MONTHS = 6
MAX_RECORDS = 24000


class PeriodError(ValueError):
    """Fixed pilot diagnostics only."""


def _units(value):
    # Internal, fixed-scale values from the versioned bank engine, including large totals.
    return int(value.replace(".", ""))


def cheque_evidence(raw, ledger):
    """A narrow optional XML layout. Never infer a cheque from a voucher name."""
    instruments = {}
    for position, voucher in enumerate(tally._read_vouchers(raw, set()), 1):
        # Excluded entries can have unsupported structures. They never become items.
        allocations = []
        for child in voucher:
            if child.tag in tally._LEDGERS:
                entries = [child]
            elif child.tag in tally._INVENTORY:
                entries = child.findall("ACCOUNTINGALLOCATIONS.LIST")
            else:
                continue
            allocations.extend(
                e for e in entries if e.findtext("LEDGERNAME", "").strip() == ledger
            )
        if len(allocations) != 1:
            continue
        cheque = tally.cheque_allocation(allocations[0])
        if cheque:
            instruments[position] = cheque
    return instruments


def _period_number(period):
    year, month = map(int, period.split("-"))
    return year * 12 + month


def _month(run, previous):
    balances = run["balances"]
    result = {
        key: run[key]
        for key in (
            "period",
            "review_id",
            "fingerprint",
            "importer",
            "preparer",
            "daybook_id",
            "statement_id",
            "exceptions",
            "bank_rows",
            "book_rows",
        )
    }
    for kind in ("bank", "books"):
        opening = balances[kind + "_opening"]
        result[kind + "_opening"] = opening
        result[kind + "_closing"] = balances[kind + "_closing"]
        result[kind + "_gap"] = (
            None
            if previous is None
            else money(_units(opening) - _units(previous[kind + "_closing"]))
        )
    result["movement_difference"] = run["difference"]
    return result


def _bridge(months):
    opening = _units(months[0]["bank_opening"]) - _units(months[0]["books_opening"])
    closing = _units(months[-1]["bank_closing"]) - _units(months[-1]["books_closing"])
    movements = sum(_units(m["movement_difference"]) for m in months)
    gaps = sum(_units(m["bank_gap"]) - _units(m["books_gap"]) for m in months[1:])
    if opening + movements + gaps != closing:
        raise PeriodError(
            "The opening gap, movements and continuity differences do not explain the final closing gap."
        )
    return {
        "opening": money(opening),
        "movements": money(movements),
        "net_gaps": money(gaps),
        "closing": money(closing),
    }


def _ageing(targets):
    # Audit workload by original outstanding amounts. Never deduct an unconfirmed settlement.
    buckets = {
        label: {"count": 0, "payments": 0, "receipts": 0}
        for label in ("0–30", "31–60", "61–90", "91+")
    }
    for item in targets:
        days = item["age_days"]
        label = (
            "0–30"
            if days <= 30
            else "31–60"
            if days <= 60
            else "61–90"
            if days <= 90
            else "91+"
        )
        item["age_band"] = label
        bucket = buckets[label]
        amount = _units(item["outstanding"])
        bucket["count"] += 1
        bucket["payments" if amount < 0 else "receipts"] += abs(amount)
    return [
        {
            "days": k,
            "count": v["count"],
            "payments": money(v["payments"]),
            "receipts": money(v["receipts"]),
        }
        for k, v in buckets.items()
    ]


def _assess(item, later, reused, duplicate, broken):
    remaining = _units(item["outstanding"])
    item["candidate_balance"] = None
    item["later"] = later
    if broken:
        return (
            "discontinuity",
            "Bank or book balances do not continue across the selected months.",
        )
    if item.get("reversal_groups"):
        return (
            "conflict",
            "A declared bank reversal affects the original or later evidence. Inspect the return before allocating any amount.",
        )
    if item.get("instrument_check"):
        return (
            "ambiguous",
            "Cheque details are incomplete or inconsistent. Check the original allocation before assessing settlement.",
        )
    if duplicate:
        return (
            "ambiguous",
            "A voucher, cheque or original transaction ID repeats. Check the sources.",
        )
    if item["cheque"] and (
        item["cheque"]["date"] > item["date"] or item["original_bank"]
    ):
        return (
            "ambiguous",
            "Inspect the cheque date or partial posting against the instrument.",
        )
    if item.get("earlier"):
        return (
            "ambiguous",
            "An earlier statement also references this voucher. Check advances, reversals and number reuse before allocating later entries.",
        )
    if not later:
        return "open", "No later statement row explicitly references this voucher."
    if any(
        r["id"].casefold() in reused
        or r["source_status"] != "bank_only"
        or "|" in r["refs"]
        for r in later
    ):
        return (
            "ambiguous",
            "A later entry shares an ID, references several vouchers or already belongs to another case.",
        )
    transfers = [_units(r["amount"]) for r in later]
    if item["cheque"] and (len(transfers) != 1 or transfers[0] != remaining):
        return (
            "conflict",
            "Check the cheque against a single debit for its full face value.",
        )
    if any((n > 0) != (remaining > 0) for n in transfers):
        return (
            "conflict",
            "A later entry has the opposite direction. Inspect possible reversals.",
        )
    if abs(sum(transfers)) > abs(remaining):
        return "conflict", "Later amounts exceed the unallocated book amount."
    balance = remaining - sum(transfers)
    item["candidate_balance"] = money(balance)
    if balance:
        return (
            "partial",
            "Later references cover only part of the balance. Verify the allocation.",
        )
    return (
        "candidate",
        "Later signed amounts agree. Confirm settlement against the bank evidence.",
    )


def _reference_alerts(closed, counts, by_ref):
    """Warn once per uniquely identifiable matched voucher, never allocate a row.

    Look up only distinct voucher keys. The work and returned links stay bounded
    by the reference limit even for large split payments or colliding numbers.
    """
    alerts = []
    for period, n, status, book in closed:
        key = voucher_key(book["id"])
        if counts[key] != 1:
            continue
        entries = by_ref[key]
        outside = [r for r in entries if r["period"] != period]
        if not outside:
            continue
        alerts.append(
            {
                "voucher": book["id"],
                "period": period,
                "case": n,
                "source_status": status,
                "date": book["date"],
                "amount": book["amount"],
                "row": book["row"],
                "line": book["lines"][0],
                "matched_bank": [r for r in entries if r["period"] == period],
                "outside": outside,
                "reason": "A statement outside the matched month references this voucher. Check for a second payment, reversal or reference error.",
            }
        )
    return alerts


def compare(sources):
    """Sources are (verified bank run, optional instrument mapping), in month order."""
    if not 2 <= len(sources) <= MAX_MONTHS:
        raise PeriodError("Select two to six approved months.")
    first = sources[0][0]
    months, targets, closed = [], [], []
    payments, by_ref = defaultdict(list), defaultdict(list)
    voucher_counts, cheque_counts = Counter(), Counter()
    lost_continuity = False
    records = 0
    links = 0
    for run, instruments in sources:
        if run["client_id"] != first["client_id"] or run["ledger"] != first["ledger"]:
            raise PeriodError(
                "Select the same client and exact bank ledger throughout."
            )
        if (
            run["version"] != BALANCE_VERSION
            or run["status"] != "APPROVED"
            or run["daybook_status"] != "APPROVED"
            or run["balances"]["status"] != "consistent"
        ):
            raise PeriodError(
                "Every month needs an approved Day Book and an approved comparison with balance checks."
            )
        period = run["period"]
        if (
            months
            and _period_number(period) != _period_number(months[-1]["period"]) + 1
        ):
            raise PeriodError(
                "Select one comparison per consecutive month, oldest first."
            )
        records += run["bank_rows"] + run["book_rows"]
        if records > MAX_RECORDS:
            raise PeriodError(
                "Select fewer months. The comparison limit is 24,000 source records."
            )
        month = _month(run, months[-1] if months else None)
        months.append(month)
        if any(month[k] not in (None, "0.00") for k in ("bank_gap", "books_gap")):
            lost_continuity = True
        for n, case in enumerate(run["cases"], 1):
            for row in case["bank"]:
                entry = reversals.entry(period, n, case, row)
                payments[row["id"].casefold()].append(entry)
                for key in row["refs"].split("|"):
                    if key.strip():
                        links += 1
                        if links > MAX_RECORDS:
                            raise PeriodError(
                                "Limit the selection to 24,000 voucher references."
                            )
                        by_ref[voucher_key(key.strip())].append(entry)
            for book in case["books"]:
                voucher_counts[voucher_key(book["id"])] += 1
                if case["status"] in CLOSED:
                    closed.append((period, n, case["status"], book))
                instrument = instruments.get(book["row"])
                if instrument:
                    if instrument.get("incomplete"):
                        cheque_counts.update(instrument["numbers"])
                    else:
                        cheque_counts[instrument["number"].casefold()] += 1
            if (
                case["status"] not in {"books_only", "partial"}
                or len(case["books"]) != 1
            ):
                continue
            book = case["books"][0]
            cheque = instruments.get(book["row"])
            incomplete = bool(cheque and cheque.get("incomplete"))
            targets.append(
                {
                    "period": period,
                    "case": n,
                    "source_status": case["status"],
                    "voucher": book["id"],
                    "row": book["row"],
                    "line": book["lines"][0],
                    "date": book["date"],
                    "amount": book["amount"],
                    "cheque": None if incomplete else cheque,
                    **({"instrument_check": "incomplete"} if incomplete else {}),
                    "outstanding": money(-_units(case["difference"])),
                    "original_bank": [
                        reversals.entry(period, n, case, r) for r in case["bank"]
                    ],
                }
            )
    repeated = {
        key for key, group in payments.items() if len({r["period"] for r in group}) > 1
    }
    alerts = _reference_alerts(closed, voucher_counts, by_ref)
    # Re-run against this window. An unmatched return in January can point
    # to a December debit even if neither row carries a voucher reference.
    groups = reversals.analyse(r for rows in payments.values() for r in rows)
    by_row = {(r["period"], r["row"]): g["group"] for g in groups for r in g["rows"]}
    year, month = map(int, months[-1]["period"].split("-"))
    cutoff = date(year, month, monthrange(year, month)[1])
    for item in targets:
        key = voucher_key(item["voucher"])
        cheque = item["cheque"]
        item["age_days"] = (cutoff - date.fromisoformat(item["date"])).days
        duplicate = voucher_counts[key] != 1 or bool(
            cheque and cheque_counts[cheque["number"].casefold()] != 1
        )
        # A colliding voucher must never cause repeated allocation or quadratic output.
        entries = by_ref[key] if voucher_counts[key] == 1 else []
        earlier = [r for r in entries if r["period"] < item["period"]]
        if earlier:
            item["earlier"] = earlier
        later = [r for r in entries if r["period"] > item["period"]]
        links_to_returns = {
            by_row[r["period"], r["row"]]
            for r in [*item["original_bank"], *later]
            if (r["period"], r["row"]) in by_row
        }
        if links_to_returns:
            item["reversal_groups"] = sorted(links_to_returns)
        original_reused = any(
            r["id"].casefold() in repeated for r in item["original_bank"]
        )
        item["status"], item["reason"] = _assess(
            item, later, repeated, duplicate or original_reused, lost_continuity
        )
    targets.sort(key=lambda row: (row["date"], row["row"]))
    return {
        "version": VERSION,
        "client_id": first["client_id"],
        "ledger": first["ledger"],
        "as_of": cutoff.isoformat(),
        "months": months,
        "continuity": not lost_continuity,
        "bridge": _bridge(months),
        "ageing": _ageing(targets),
        "counts": dict(Counter(r["status"] for r in targets)),
        "cheque_count": sum(bool(r["cheque"]) for r in targets),
        "items": targets,
        "repeated_ids": [payments[k] for k in sorted(repeated)],
        # Retain fingerprints of reviews with no new findings.
        **({"reference_alerts": alerts} if alerts else {}),
        **({"reversal_groups": groups} if groups else {}),
    }
