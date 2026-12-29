"""Group explicit bank return references without moving or netting source rows."""

from collections import defaultdict

from app.accounting.financial_intelligence import money


def entry(period, number, case, row):
    """A bounded statement reference suitable for both monthly and range reviews."""
    result = {
        "period": period,
        "case": number,
        "source_status": case["status"],
        **{key: row[key] for key in ("row", "date", "amount", "id", "refs")},
    }
    if row.get("reversal_of"):
        result["reversal_of"] = row["reversal_of"]
    return result


def _units(row):
    # Only internal signed, fixed-scale amounts produced by the bank engine.
    return int(row["amount"].replace(".", ""))


def _assess(rows):
    original = [r for r in rows if not r.get("reversal_of")]
    returns = [r for r in rows if r.get("reversal_of")]
    names = {r["id"].casefold() for r in rows}
    targets = {r["reversal_of"].casefold() for r in returns}
    if (
        len(names) != len(rows)
        or len(targets) != 1
        or any(r["source_status"] == "duplicate" for r in rows)
        or any(r["id"].casefold() in targets for r in returns)
    ):
        return (
            "ambiguous",
            "Repeated IDs, possible duplicates or chained references. Check every entry.",
        )
    if not original:
        return (
            "missing",
            "The referenced original is outside the selected data. Check the ID and other months.",
        )
    (source,) = original
    if any(r["date"] < source["date"] for r in returns):
        return (
            "conflict",
            "A declared reversal predates its original. Check dates and ID reuse.",
        )
    amount = _units(source)
    if any((_units(r) > 0) == (amount > 0) for r in returns):
        return "conflict", "A declared reversal has the same direction as its original."
    returned = sum(_units(r) for r in returns)
    if abs(returned) > abs(amount):
        return (
            "excess",
            "Declared reversals exceed the original amount. Check for duplicates or wrong references.",
        )
    if abs(returned) < abs(amount):
        return (
            "partial",
            "Declared reversals offset only part of the original. Verify the remaining movement.",
        )
    return (
        "offset",
        "Opposite amounts offset exactly. Verify the return and any replacement payment.",
    )


def analyse(entries):
    """Resolve connected IDs once. No pairwise expansion, even on cycles.

    Call only on one client's validated INR ledger. Transaction IDs have already
    passed the same ASCII grammar as reversal references. A missing source is a
    graph node too, so multiple requests for it remain in one review group.
    """
    by_id = defaultdict(list)
    peers = defaultdict(set)
    for row in entries:
        key = row["id"].casefold()
        by_id[key].append(row)
        if row.get("reversal_of"):
            target = row["reversal_of"].casefold()
            peers[key].add(target)
            peers[target].add(key)
    seen = set()
    groups = []
    for key in sorted(peers):
        if key in seen:
            continue
        pending = [key]
        members = []
        while pending:
            here = pending.pop()
            if here in seen:
                continue
            seen.add(here)
            members.extend(by_id[here])
            pending.extend(peers[here] - seen)
        members.sort(key=lambda r: (r["date"], r["row"]))
        status, reason = _assess(members)
        groups.append(
            {
                "group": len(groups) + 1,
                "status": status,
                "reason": reason,
                "net": money(sum(map(_units, members))),
                "rows": members,
            }
        )
    return groups


def affected(groups):
    """Link by period and case, never by the untrusted voucher number alone."""
    index = defaultdict(set)
    for group in groups:
        for row in group["rows"]:
            index[row["period"], row["case"]].add(group["group"])
    return {key: sorted(value) for key, value in index.items()}


def flag_month(cases, period):
    """Withhold the whole voucher group, including any other split debits."""
    if not any(row.get("reversal_of") for case in cases for row in case["bank"]):
        return []
    groups = analyse(
        entry(period, n, case, row)
        for n, case in enumerate(cases, 1)
        for row in case["bank"]
    )
    for (_, n), numbers in affected(groups).items():
        case = cases[n - 1]
        case["reversal_groups"] = numbers
        if case["status"] == "partial":
            # The original book gap belongs in ageing even when its bank leg
            # needs review. Never recompute that gap from a possible return.
            case["reason"] = (
                "A declared reversal affects this partial payment. The original difference is for review only."
            )
        elif case["status"] in {"matched", "split", "candidate", "bank_only"}:
            case["status"] = "reversal"
            case["reason"] = (
                "A declared reversal affects this case. Verify the original and return before allocating any amount."
            )
    return groups
