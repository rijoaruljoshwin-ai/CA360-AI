"""Conservative, cross-month supplier bill evidence over approved bank months.

The selected register/portal files cover only invoices dated in the window.
No opening liability, tax entitlement, credit note or advance is inferred.
"""
from collections import Counter, defaultdict

from app.accounting import bank, bank_periods, invoice_trace as trace, supplier_adjustments, supplier_controls, tally
from app.accounting import return_controls
from app.accounting.financial_intelligence import money

VERSION = 4
MAX_LINKS = 24000


def _units(value):
    return int(value.replace(".", ""))


def compare(sources, window, *, prior=None):
    if not 2 <= len(sources) <= bank_periods.MAX_MONTHS:
        raise trace.TraceError("Select two to six consecutive months.")
    if not window["continuity"] or window["status"] != "APPROVED":
        raise trace.TraceError("Use an independently approved continuous bank range.")
    if [s[3]["review_id"] for s in sources] != [m["review_id"] for m in window["months"]]:
        raise trace.TraceError("Use every month in the selected range, in order.")

    return_controls.verify_range(sources, window)
    opening = supplier_adjustments.opening(window, prior)
    candidates = {}
    standalone = set()
    groups = defaultdict(lambda: dict(register=[], gstr2b=[], purchases=[], payments=[]))
    conflicts = defaultdict(list)
    supplier_checks = defaultdict(list)
    global_checks, pending, unlinked, adjustments = [], [], [], []
    unassigned_payments = 0
    positions = {}
    voucher_ids = defaultdict(list)
    links = 0

    for register, portal, raw, monthly in sources:
        month = monthly["period"]
        for case in monthly["cases"]:
            if not case["books"] and len(case["bank"]) == 1 and case["status"] == "reversal":
                standalone.add((month, case["bank"][0]["row"]))
        _, held, flagged = trace._bank_context(monthly, window)
        for kind, data in (("register", register), ("gstr2b", portal)):
            for key, record in trace._register(data, month, kind):
                groups[key][kind].append({**record, "period": month})
                links += 1
                if links > MAX_LINKS:
                    raise trace.TraceError("Use a shorter range or fewer invoice rows.")

        book = tally.analyse(raw, month)
        # Use internal unique row IDs for graph traversal, then return only
        # period-qualified physical positions in every evidence record.
        offset = len(positions)
        for row in book["rows"]:
            positions[offset + row["position"]] = (month, row["position"])
        payment_suppliers = {}
        for xml, row in zip(tally._read_vouchers(raw, set()), book["rows"], strict=True):
            if row["status"] == "excluded":
                continue
            n = offset + row["position"]
            if row["category"] == "Payment":
                voucher_ids[bank.voucher_key(row["number"])].append(n)
                try:
                    supplier = tally._field(xml, "PARTYGSTIN").upper()
                    if trace.GSTIN.fullmatch(supplier):
                        payment_suppliers[n] = supplier
                except tally.DayBookError:
                    pass
            # Notes and explicitly referenced journals require independent
            # adjustment evidence. Never net them against an invoice by amount.
            if row["category"] not in {"Debit note", "Credit note", "Journal"}:
                continue
            keys = trace._conflicts(xml)
            try:
                supplier = tally._field(xml, "PARTYGSTIN").upper()
            except tally.DayBookError:
                supplier = ""
            if row["category"] == "Journal" and not keys and not supplier:
                continue
            candidate = supplier_adjustments.reduction(xml, row, window["ledger"])
            if candidate and keys == {candidate["key"]}:
                candidates[n] = candidate
            adjustments.append({
                "row": n, "voucher": row["number"], "kind": row["category"],
                "date": row["date"], "voucher_credit": row["credit"],
                "reason": "Adjustment requires separate original and professional review.",
                "references": [{"gstin": k[0], "invoice": k[1]} for k in sorted(keys)],
            })
            if keys:
                links += len(keys)
                for key in keys:
                    conflicts[key].append(n)
            elif trace.GSTIN.fullmatch(supplier):
                supplier_checks[supplier].append(n)
            else:
                global_checks.append(n)

        for key, record, uncertain in trace._postings(raw, monthly, book, held, flagged):
            record["row"] += offset
            n = record["row"]
            links += len(uncertain)
            for hint in uncertain:
                conflicts[hint].append(n)
            if links > MAX_LINKS:
                raise trace.TraceError("Use a shorter range or fewer bill references.")
            if record["kind"] == "Purchase":
                if key:
                    groups[key]["purchases"].append(record)
                else:
                    unlinked.append(record)
                continue
            if record["supported"] and not record.get("allocations") and key:
                record["allocations"] = [{
                    "position": 1, "gstin": key[0], "invoice": key[1],
                    "amount": record["amount"],
                }]
            if record.get("allocations"):
                pending.append(record)
                links += len(record["allocations"])
            else:
                if key:
                    conflicts[key].append(n)
                elif not uncertain:
                    if n in payment_suppliers:
                        supplier_checks[payment_suppliers[n]].append(n)
                    else:
                        unassigned_payments += 1
                unlinked.append(record)
            if links > MAX_LINKS:
                raise trace.TraceError("Use a shorter range or fewer bill allocations.")

    # A repeated payment voucher number across the selected window is
    # ambiguous even if the individual bank reviews matched independently.
    duplicate = {n for rows in voucher_ids.values() if len(rows) > 1 for n in rows}
    for record in pending:
        if record["row"] in duplicate:
            record["reference_check"] = True
    for key in groups:
        if key[0] in supplier_checks:
            links += len(supplier_checks[key[0]])
            if links > MAX_LINKS:
                raise trace.TraceError("Too many unresolved supplier references. Use a shorter range.")
            conflicts[key].extend(supplier_checks[key[0]])
    # An unassigned note is displayed as an unresolved adjustment and prevents
    # reporting a complete range-wide balance. Individual allocated amounts
    # still describe corroborated selected evidence.

    cash_reviews, replay = return_controls.analyse(pending, positions, window, standalone)
    scenarios = supplier_adjustments.worksheet(
        groups, pending, conflicts, adjustments, candidates, positions,
        bool(global_checks or unassigned_payments), replay,
    )
    accepted = trace._resolve_batches(pending, groups, conflicts, unlinked)
    items = []
    adjustment_rows = {r["row"] for r in adjustments}
    for (gstin, invoice), group in sorted(groups.items()):
        item = dict(gstin=gstin, invoice=invoice, **group)
        item["conflicting_rows"] = sorted(set(conflicts.get((gstin, invoice), [])))
        trace._assess(item)
        item["supplier_allocated"] = item.get("supplier_allocated", item["linked_amount"])
        item["gross_less_allocated"] = item.get("gross_less_allocated", item["gross_less_linked"])
        if adjustment_rows.intersection(item["conflicting_rows"]):
            item["issues"].append("Referenced adjustment withheld pending independent review.")
        if global_checks:
            item["issues"].append("Unassigned adjustment in selected months; verify scope.")
        if unassigned_payments:
            item["issues"].append("Unassigned payment in selected months; verify scope.")
        item["status"] = "review" if item["issues"] else "selected_evidence_agrees"
        items.append(item)

    def qualify(row):
        month, physical = positions[row["row"]]
        row.update(period=month, row=physical)

    for item in items:
        item["conflicting_rows"] = [
            {"period": positions[n][0], "row": positions[n][1]} for n in item["conflicting_rows"]
        ]
        for record in item["purchases"] + item["payments"]:
            qualify(record)
    totals = {"supplier_debit": 0, "bank_debit": 0, "tds_credit": 0}
    for record in accepted:
        totals["supplier_debit"] += _units(record["amount"])
        totals["bank_debit"] += -sum(_units(b["amount"]) for b in record["bank"])
        totals["tds_credit"] += _units(record.get("withholding", {}).get("tds_credit", "0.00"))
    if totals["supplier_debit"] != totals["bank_debit"] + totals["tds_credit"]:
        raise trace.TraceError("Selected supplier and bank movements do not balance.")
    for row in accepted + unlinked + adjustments:
        qualify(row)
    return {
        "version": VERSION, "scope": "selected_evidence_only",
        "from": window["months"][0]["period"], "through": window["months"][-1]["period"],
        "ledger": window["ledger"], "items": items,
        "return_controls": cash_reviews,
        "opening_check": opening, "adjustment_scenarios": scenarios,
        "counts": dict(Counter(item["status"] for item in items)),
        "controls": supplier_controls.analyse(items, accepted, [m["period"] for m in window["months"]]),
        "payments": accepted, "unlinked": unlinked, "adjustments": adjustments,
        "totals": {key: money(value) for key, value in totals.items()},
        "unassigned_adjustments": len(global_checks),
        "unassigned_payments": unassigned_payments,
        "bank_exceptions": sum(s[3]["exceptions"] for s in sources),
    }
