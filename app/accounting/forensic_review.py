"""Bounded, single-export Day Book checks. Findings never change postings."""
from collections import Counter, defaultdict
from hashlib import sha256
import json

from app.accounting import invoice_trace, tally
from app.accounting.financial_intelligence import money

VERSION = 1
RULES = {
    "repeated_payment_number": (
        "Repeated payment number",
        "Check for a repeated export or reused voucher number. These records are already held for review."),
    "reused_cheque": (
        "Repeated cheque number on one ledger",
        "Check the instrument, cancellation history and statement before treating either posting as settled."),
    "overallocated_bill": (
        "Payment allocations exceed the purchase",
        "Compare declared supplier shares with the original bill, amendments, returns and bank evidence. "
        "Shares may include withholding."),
    "repeated_bill_share": (
        "Equal allocations without a unique purchase",
        "Check opening bills, instalments and prior settlements. No purchase limit was assumed."),
    "offset_journal": (
        "Journal cancels within each ledger",
        "Verify the purpose and supporting documents. Gross turnover increases with no net ledger movement."),
    "opposite_journals": (
        "Opposite journal postings",
        "The same ledger amounts appear in opposite directions. Check scheduled accrual reversals and corrections."),
    "journal_cycle": (
        "Circular journal postings",
        "These two-line journals connect at least three ledgers at the same amount. "
        "Steps follow credit to debit, without assuming a time order. Check reclassifications and supporting entries."),
    "journal_outlier": (
        "High journal amount",
        "Compare the highlighted vouchers with other journals using the same debit and credit ledgers. "
        "The cutoff is the larger of three times Q3 and Q3 plus three interquartile ranges."),
}


def _source(row, role, **extra):
    return dict(position=row["position"], role=role, **extra)


def _bill_parts(xml, row):
    # Reuse the trace engine's exact-reference and whole-party-line checks.
    # Identify a posting counterparty, not a bank settlement.
    party = tally._field(xml, "PARTYLEDGERNAME")
    purchase = row["category"] == "Purchase"
    counter = ""
    if not purchase:
        candidates = [line["ledger"] for line in row["lines"]
                      if line["side"] == "Credit" and line["ledger"] != invoice_trace.TDS_LEDGER]
        if len(candidates) != 1:
            return []
        counter = candidates[0]
    key, valid, parts, _ = invoice_trace._bill(xml, row, counter)
    if not valid:
        return []
    if not parts:
        parts = [dict(gstin=key[0], invoice=key[1], position=1, amount=row["credit"])]
    party_line = next(i for i, line in enumerate(row["lines"], 1) if line["ledger"] == party)
    return [((part["gstin"], party, part["invoice"]),
             _source(row, "purchase" if purchase else "allocation", line=party_line,
                     allocation=part["position"], amount=part["amount"])) for part in parts]


def _units(source):
    return int(source["amount"].replace(".", ""))


def _bill_findings(purchases, payments, uncertain, add):
    # A second supplier ledger must not turn duplicate originals into two
    # apparently unique purchase limits for the same GSTIN and reference.
    purchase_counts = Counter()
    for (gstin, _, invoice), records in purchases.items():
        purchase_counts[gstin, invoice] += len(records)
    for key, shares in sorted(payments.items()):
        gstin, party, invoice = key
        context = dict(gstin=gstin, ledger=party, invoice=invoice)
        originals = purchases.get(key, [])
        count = purchase_counts[gstin, invoice]
        if len(originals) == count == 1 and (gstin, invoice) not in uncertain:
            gross = _units(originals[0])
            allocated = sum(map(_units, shares))
            if allocated > gross:
                add("overallocated_bill", originals + shares, **context, gross=money(gross),
                    allocated=money(allocated), excess=money(allocated-gross))
            continue
        equal = defaultdict(list)
        for share in shares:
            equal[share["amount"]].append(share)
        for amount, repeats in sorted(equal.items()):
            if len(repeats) > 1:
                add("repeated_bill_share", repeats, **context, share=amount,
                    supported_purchases=count)


def _cycles(edges, add):
    """Walk isolated rings only. Never enumerate paths through ambiguous branches."""
    for amount, movements in sorted(edges.items()):
        outgoing = defaultdict(list)
        incoming = Counter()
        for credit, debit, row in movements:
            outgoing[credit].append((debit, row))
            incoming[debit] += 1
        seen = set()
        for start in sorted(outgoing):
            current = start
            path = []
            while current not in seen and len(outgoing.get(current, ())) == incoming[current] == 1:
                seen.add(current)
                current, row = outgoing[current][0]
                path.append(_source(row, "cycle", step=len(path) + 1))
            # One-ledger offsets and two-ledger reversals have their own rules.
            if current == start and len(path) >= 3:
                add("journal_cycle", path, per_voucher=money(amount), ledger_count=len(path))


def _journals(rows, add):
    opposite = defaultdict(lambda: [[], []])
    peers = defaultdict(list)
    edges = defaultdict(list)
    for row in rows:
        # Preserve line multiplicity for reversal checks. Ignore XML line order.
        lines = sorted((line["ledger"], amount) for line in row["lines"]
                       if (amount := tally._paise(line["amount"])) != 0)
        net = Counter()
        for name, amount in lines:
            net[name] += amount
        if not any(net.values()):
            add("offset_journal", [_source(row, "offset")])
            continue
        if len(lines) == len(row["lines"]) == 2:
            debit, credit = sorted(lines, key=lambda line: line[1])
            edges[credit[1]].append((credit[0], debit[0], row))
        signature = tuple(lines)
        inverse = tuple(sorted((name, -amount) for name, amount in lines))
        opposite[min(signature, inverse)][int(signature > inverse)].append(row)
        # Compare only journals with identical exact ledger names and directions.
        family = tuple(sorted({(name, amount < 0) for name, amount in lines}))
        peers[family].append(row)
    for _, (left, right) in sorted(opposite.items()):
        if left and right:
            add("opposite_journals", [_source(r, "side_a") for r in left] +
                [_source(r, "side_b") for r in right])
    _cycles(edges, add)
    for _, group in sorted(peers.items()):
        if len(group) < 8:
            continue
        amounts = sorted(int(r["debit"].replace(".", "")) for r in group)
        # Nearest-rank quartiles. Keep integer paise even past the float precision limit.
        q1 = amounts[(len(group)-1)//4]
        q3 = amounts[(3*len(group)-1)//4]
        cutoff = max(3*q3, q3+3*(q3-q1))
        if amounts[-1] > cutoff:
            add("journal_outlier", [
                _source(r, "above_cutoff" if int(r["debit"].replace(".", "")) > cutoff else "peer")
                for r in group
            ], q1=money(q1), q3=money(q3), cutoff=money(cutoff), peer_count=len(group))


def analyse(raw, period, client_id, *, client_name=None, document_id=None, review_id=None):
    """Derive both voucher rows and flags from one immutable export."""
    report = tally.analyse(raw, period, client_name=client_name)
    report["forensics"] = _screen(raw, report, client_id, document_id, review_id)
    return report


def _screen(raw, report, client_id, document_id, review_id):
    findings = []
    numbers, cheques, purchases, payments = (defaultdict(list) for _ in range(4))
    journals, untested = [], []
    uncertain = set()

    def add(code, sources, **detail):
        title, guidance = RULES[code]
        sources.sort(key=lambda s: (s["position"], s.get("line", 0)))
        findings.append(dict(code=code, title=title, guidance=guidance, detail=detail, sources=sources))

    for xml, row in zip(tally._read_vouchers(raw, set()), report["rows"], strict=True):
        if row["status"] == "excluded":
            continue
        kind = row["category"]
        if kind == "Payment":
            if row["number"]:
                numbers[row["number"].casefold()].append(_source(row, "payment"))
            for index, line in enumerate(row["lines"], 1):
                cheque = line.get("cheque") or {}
                if cheque.get("reused") and line["ledger"]:
                    cheques[line["ledger"], cheque["number"].casefold()].append(
                        _source(row, "instrument", line=index))
        if row["status"] != "included":
            if kind == "Purchase":
                uncertain.update(invoice_trace._conflicts(xml))
            continue
        if kind == "Journal":
            journals.append(row)
        if kind not in ("Payment", "Purchase"):
            continue
        try:
            parts = _bill_parts(xml, row)
        except tally.DayBookError:
            parts = []
        if not parts:
            if kind == "Purchase":
                uncertain.update(invoice_trace._conflicts(xml))
            untested.append(row["position"])
        for key, source in parts:
            (purchases if kind == "Purchase" else payments)[key].append(source)

    for _, sources in sorted(numbers.items()):
        if len(sources) > 1:
            add("repeated_payment_number", sources)
    for (ledger, _), sources in sorted(cheques.items()):
        if len(sources) > 1:
            add("reused_cheque", sources, ledger=ledger)
    _bill_findings(purchases, payments, uncertain, add)
    _journals(journals, add)
    affected = {s["position"] for f in findings for s in f["sources"] if s["role"] not in ("peer", "purchase")}
    result = dict(version=VERSION, parser_version=report["version"], period=report["period"],
                  client_id=client_id, document_id=document_id, review_id=review_id,
                  daybook_sha256=sha256(raw).hexdigest(), findings=findings,
                  affected_count=len(affected), unsupported_bill_positions=untested)
    result["fingerprint"] = sha256(json.dumps(result, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return result
