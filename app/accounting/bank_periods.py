"""Follow outstanding book postings across approved, consecutive INR comparisons."""

from calendar import monthrange
from collections import Counter, defaultdict
from datetime import date

from app.accounting import tally
from app.accounting.bank import BALANCE_VERSION, CODE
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
        entry = allocations[0]
        parts = entry.findall("BANKALLOCATIONS.LIST")
        declared = any(
            "cheque" in "".join(tag.itertext()).casefold()
            for part in parts
            for tag in part.findall("TRANSACTIONTYPE")
        )
        if not declared:
            continue
        # Keep a declaration separate from verified details. A malformed cheque
        # must not fall back to ordinary payment or split-payment rules. Reserve
        # plausible numbers for collision checks without exporting them.
        numbers = {
            value.casefold()
            for part in parts
            for tag in part.findall("INSTRUMENTNUMBER")
            if CODE.fullmatch(value := "".join(tag.itertext()).strip())
        }
        instruments[position] = {"incomplete": True, "numbers": sorted(numbers)}
        if entry.tag not in tally._LEDGERS or len(parts) != 1:
            continue
        part = parts[0]
        try:
            kind = tally._field(part, "TRANSACTIONTYPE")
            number = tally._field(part, "INSTRUMENTNUMBER")
            day = tally._field(part, "INSTRUMENTDATE")
            amount = tally._paise(tally._field(part, "AMOUNT"))
            if (
                kind.casefold() == "cheque"
                and tally._field(part, "CURRENCYNAME").casefold()
                in {"", "inr", "₹", "rs.", "rs"}
                and CODE.fullmatch(number)
                and amount
                and amount > 0
                and amount == tally._paise(tally._field(entry, "AMOUNT"))
                and len(day) == 8
                and day.isascii()
                and day.isdigit()
                and tally._field(entry, "ISDEEMEDPOSITIVE").casefold() == "no"
            ):
                instruments[position] = {
                    "number": number,
                    "date": date.fromisoformat(day).isoformat(),
                }
        except ValueError:
            # Keep the incomplete marker when optional fields conflict.
            continue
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


def _statement_entry(period, number, case, row):
    return {
        "period": period,
        "case": number,
        "source_status": case["status"],
        **{key: row[key] for key in ("row", "date", "amount", "id", "refs")},
    }


def _assess(item, later, reused, duplicate, broken):
    remaining = _units(item["outstanding"])
    item["candidate_balance"] = None
    item["later"] = later
    if broken:
        return (
            "discontinuity",
            "Bank or book balances do not continue across the selected months.",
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


def compare(sources):
    """Sources are (verified bank run, optional instrument mapping), in month order."""
    if not 2 <= len(sources) <= MAX_MONTHS:
        raise PeriodError("Select two to six approved months.")
    first = sources[0][0]
    months, targets = [], []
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
                entry = _statement_entry(period, n, case, row)
                payments[row["id"].casefold()].append(entry)
                for key in row["refs"].split("|"):
                    if key.strip():
                        links += 1
                        if links > MAX_RECORDS:
                            raise PeriodError(
                                "Limit the selection to 24,000 voucher references."
                            )
                        by_ref[key.strip().casefold()].append(entry)
            for book in case["books"]:
                voucher_counts[book["id"].casefold()] += 1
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
                        _statement_entry(period, n, case, r) for r in case["bank"]
                    ],
                }
            )
    repeated = {
        key for key, group in payments.items() if len({r["period"] for r in group}) > 1
    }
    year, month = map(int, months[-1]["period"].split("-"))
    cutoff = date(year, month, monthrange(year, month)[1])
    for item in targets:
        key = item["voucher"].casefold()
        cheque = item["cheque"]
        item["age_days"] = (cutoff - date.fromisoformat(item["date"])).days
        duplicate = voucher_counts[key] != 1 or bool(
            cheque and cheque_counts[cheque["number"].casefold()] != 1
        )
        # A colliding voucher must never cause repeated allocation or quadratic output.
        later = (
            []
            if voucher_counts[key] != 1
            else [r for r in by_ref[key] if r["period"] > item["period"]]
        )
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
    }
