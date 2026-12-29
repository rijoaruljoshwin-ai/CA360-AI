"""Independent cash evidence for returned supplier vouchers, never a bill allocation."""
from collections import defaultdict
from hashlib import sha256

from app.accounting import bank, bank_periods
from app.accounting.financial_intelligence import money
from app.accounting.invoice_trace import TraceError
from app.accounting.supplier_controls import _units


def verify_range(sources, window):
    """Rebuild row links before any warning can be cleared in scenario replay."""
    for _, _, raw, review in sources:
        if "daybook_sha256" in review and sha256(raw).hexdigest() != review["daybook_sha256"]:
            raise TraceError("The Day Book differs from the reviewed original.")
    try:
        # Cheque instruments affect ageing only, not the controls compared here.
        rebuilt = bank_periods.compare([(source[3], {}) for source in sources])
    except bank_periods.PeriodError as exc:
        raise TraceError("Check the monthly approvals and continuity.") from exc
    for key in ("client_id", "ledger", "months", "continuity", "repeated_ids",
                "reference_alerts", "reversal_groups"):
        if rebuilt.get(key, []) != window.get(key, []):
            raise TraceError("Bank range evidence changed. Reopen the approved comparison.")


def analyse(pending, positions, window, standalone):
    """Check a whole voucher, including untouched split debits and withholding.

    A partial return on a shared voucher cannot establish which invoice it
    belongs to. Keep it at voucher level even when the cash movement is exact.
    """
    affected = defaultdict(set)
    credits = {}
    for group in window.get("reversal_groups", []):
        for entry in group["rows"]:
            affected[entry["period"], entry["case"]].add(group["group"])
        if group["status"] not in {"partial", "offset"}:
            continue
        original, = [r for r in group["rows"] if not r.get("reversal_of")]
        returned = [r for r in group["rows"] if r.get("reversal_of")]
        if (original["source_status"] not in bank.CLOSED or _units(original["amount"]) >= 0
                or any(r["refs"] or r["period"] <= original["period"]
                       or (r["period"], r["row"]) not in standalone for r in returned)):
            continue
        credits[group["group"]] = (original, returned)

    results, replay = [], {}
    used = set()
    for p in pending:
        if not p.get("return_check"):
            continue
        period, row = positions[p["row"]]
        result = dict(period=period, row=row, voucher=p["voucher"], status="withheld",
                      reason="Review the bank references and each return before calculating cash.",
                      events=[])
        results.append(result)
        groups = affected[period, p["case"]]
        if (not groups or p.get("reference_check") or p["bank_status"] not in bank.CLOSED
                or not p["bank"] or not p["supported"] or not groups.issubset(credits)):
            continue
        bank_rows = {(r["row"], r["id"], r["date"], r["amount"]) for r in p["bank"]}
        refunds = []
        for group in sorted(groups):
            original, rows = credits[group]
            if (original["period"] != period or
                    (original["row"], original["id"], original["date"], original["amount"]) not in bank_rows):
                raise TraceError("A returned debit is not on the selected voucher.")
            refunds.extend(rows)
        debits = [dict(period=period, **{k: r[k] for k in ("row", "id", "date", "amount")})
                  for r in p["bank"]]
        cash = -sum(_units(r["amount"]) for r in debits)
        returned = sum(_units(r["amount"]) for r in refunds)
        tds = _units(p.get("withholding", {}).get("tds_credit", "0.00"))
        supplier = _units(p["amount"])
        if (any(_units(r["amount"]) >= 0 for r in debits)
                or not 0 < returned <= cash or supplier != cash + tds
                or cash != _units(p.get("withholding", {}).get("bank_credit", p["amount"]))
                or supplier != sum(_units(a["amount"]) for a in p["allocations"])):
            raise TraceError("Returned voucher does not reconcile to its bank and supplier lines.")
        events = debits + [dict(period=r["period"], row=r["row"], id=r["id"], date=r["date"],
                                amount=r["amount"], reversal_of=r["reversal_of"]) for r in refunds]
        for event in events:
            key = event["period"], event["row"]
            if key in used:
                raise TraceError("Statement row reused across returned vouchers.")
            used.add(key)
        events.sort(key=lambda r: (r["date"], r["row"]))
        result.update(status="cash_only", supplier_debit=money(supplier), bank_debit=money(cash),
                      tds_credit=money(tds), returned=money(returned), net_outflow=money(cash-returned),
                      events=events, reason="Cash movement only. No bill allocation or TDS reversal inferred.")
        if len(p["allocations"]) == 1 and not p.get("withholding"):
            replay[p["row"]] = refunds
    return results, replay
