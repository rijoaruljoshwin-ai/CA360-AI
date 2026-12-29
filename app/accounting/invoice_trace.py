"""Trace declared invoice references through four verified monthly originals.

No allocation by proximity, name, amount or tax rate. All amounts in paise.
"""

import csv
import io
import re
from collections import Counter, defaultdict

from app.accounting import bank, reversals, tally
from app.accounting.financial_intelligence import (
    IDENTIFIER,
    MAX_BYTES,
    MAX_ROWS,
    money,
    paise,
    valid_date,
)

VERSION = 3
TDS_LEDGER = "TDS Payable"
GSTIN = re.compile(r"[A-Za-z0-9]{15}")
COLUMNS = {
    "supplier_gstin",
    "invoice_no",
    "invoice_date",
    "taxable_value",
    "tax_amount",
}
EXTRA = {"supplier_name", "gst_rate", "period", "ims_status", "currency", "total_value"}


class TraceError(ValueError):
    """Fixed diagnostics, without submitted identifiers."""


def _key(gstin, invoice):
    if GSTIN.fullmatch(gstin) and IDENTIFIER.fullmatch(invoice):
        return gstin.upper(), invoice.upper()
    return None


def _register(raw, month, label):
    if not 0 < len(raw) <= MAX_BYTES or b"\0" in raw:
        raise TraceError(f"Check the {label} CSV. Maximum size is 2 MiB.")
    year, mm = month.split("-")
    short = [
        "Jan",
        "Feb",
        "Mar",
        "Apr",
        "May",
        "Jun",
        "Jul",
        "Aug",
        "Sep",
        "Oct",
        "Nov",
        "Dec",
    ][int(mm) - 1]
    periods = {month, f"{short} {year}"}
    try:
        reader = csv.reader(
            io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True
        )
        header = [s.strip().lower() for s in next(reader, [])]
        if (
            len(set(header)) != len(header)
            or not COLUMNS <= set(header)
            or set(header) - COLUMNS - EXTRA
            or reader.line_num != 1
        ):
            raise TraceError(f"Use the invoice trace CSV columns for the {label}.")
        count = 0
        for n, values in enumerate(reader, 2):
            if n > MAX_ROWS + 1 or len(values) != len(header) or n != reader.line_num:
                raise TraceError(
                    f"Check {label} CSV row {n}. Use one line per invoice and at most 10,000 rows."
                )
            row = dict(zip(header, (s.strip() for s in values), strict=True))
            key = _key(row["supplier_gstin"], row["invoice_no"])
            day = row["invoice_date"]
            base, tax = paise(row["taxable_value"]), paise(row["tax_amount"])
            if (
                not key
                or not valid_date(day)
                or day[:7] != month
                or row.get("period", month) not in periods
                or row.get("currency", "INR") != "INR"
                or base is None
                or tax is None
                or ("total_value" in row and paise(row["total_value"]) != base + tax)
            ):
                raise TraceError(
                    f"Check {label} CSV row {n}. Verify the supplier GSTIN, invoice number, month and INR amounts."
                )
            count += 1
            yield (
                key,
                {
                    "row": n,
                    "date": day,
                    "invoice": row["invoice_no"],
                    "base": money(base),
                    "tax": money(tax),
                    "gross": money(base + tax),
                },
            )
        if not count:
            raise TraceError(f"The {label} CSV contains no invoices.")
    except (UnicodeError, csv.Error) as exc:
        raise TraceError(f"Check the {label} UTF-8 CSV.") from exc


def _withholding(row, ledger, party):
    """Recognise one explicit credit only. No balancing guesses or tax rates."""
    lines = row["lines"]
    if len(lines) != 3:
        return None
    by_name = {line["ledger"]: (i, line) for i, line in enumerate(lines, 1)}
    if set(by_name) != {party, ledger, TDS_LEDGER}:
        return None
    bank_line, bank_credit = by_name[ledger]
    tds_line, tds_credit = by_name[TDS_LEDGER]
    supplier_line, supplier = by_name[party]
    cash = tally._paise(bank_credit["amount"])
    tds = tally._paise(tds_credit["amount"])
    debit = tally._paise(supplier["amount"])
    if (
        bank_credit["side"] != "Credit"
        or tds_credit["side"] != "Credit"
        or supplier["side"] != "Debit"
        or "cheque" in tds_credit
        or cash is None
        or cash <= 0
        or tds is None
        or tds <= 0
        or debit is None
        or cash + tds != -debit
    ):
        return None
    return {
        "ledger": TDS_LEDGER,
        "bank_credit": money(cash),
        "tds_credit": money(tds),
        "bank_line": bank_line,
        "tds_line": tds_line,
        "supplier_line": supplier_line,
    }


def _bill(xml, row, ledger):
    """Validate the entire party line before using any individual bill."""
    field = tally._field
    purchase = row["category"] == "Purchase"
    bills = list(xml.iter("BILLALLOCATIONS.LIST"))
    reference = field(xml, "REFERENCE") if purchase else ""
    supplier = field(xml, "PARTYGSTIN")
    number = field(bills[0], "NAME") if len(bills) == 1 else ""
    key = _key(supplier, number or reference)
    entries = [e for e in xml if e.tag in tally._LEDGERS]
    party = field(xml, "PARTYLEDGERNAME")
    lines = [e for e in entries if field(e, "LEDGERNAME") == party]
    if (
        row["status"] != "included"
        or not bills
        or len(bills) > tally.MAX_LINES
        or (purchase and len(bills) != 1)
        or not party
        or party == ledger
        or len(lines) != 1
        or lines[0].findall("BILLALLOCATIONS.LIST") != bills
        or len(entries) != len(row["lines"])
        or (reference and _key(supplier, reference) != key)
    ):
        return key, False, [], None
    has_bank = any(field(e, "LEDGERNAME") == ledger for e in entries)
    withholding = None
    if purchase:
        if has_bank:
            return key, False, [], None
    elif not has_bank or len({party.casefold(), ledger.casefold(), TDS_LEDGER.casefold()}) != 3:
        # Never treat the reserved withholding ledger as a bank or supplier.
        return key, False, [], None
    elif len(entries) != 2:
        withholding = _withholding(row, ledger, party)
        if not withholding:
            return key, False, [], None
    parts = []
    seen = set()
    total = 0
    for n, bill in enumerate(bills, 1):
        bill_key = _key(supplier, field(bill, "NAME"))
        amount = tally._paise(field(bill, "AMOUNT"))
        if (
            not bill_key
            or bill_key in seen
            or field(bill, "BILLTYPE") != ("New Ref" if purchase else "Agst Ref")
            or field(bill, "CURRENCYNAME").casefold()
            not in {"", "inr", "₹", "rs", "rs."}
            or not amount
            or (amount > 0) != purchase
        ):
            return key, False, [], None
        seen.add(bill_key)
        total += amount
        parts.append(
            {
                "position": n,
                "gstin": bill_key[0],
                "invoice": bill_key[1],
                "amount": money(abs(amount)),
            }
        )
    if total != tally._paise(field(lines[0], "AMOUNT")) or abs(total) != tally._paise(
        row["credit"]
    ):
        return key, False, [], None
    allocations = parts if withholding or len(parts) > 1 else []
    return key, True, allocations, withholding


def _conflicts(xml):
    """Block affected bills without allocating any part of an ambiguous voucher."""
    try:
        supplier = tally._field(xml, "PARTYGSTIN")
    except tally.DayBookError:
        return set()
    names = xml.findall("REFERENCE") + xml.findall(".//BILLALLOCATIONS.LIST/NAME")
    return {
        key
        for tag in names
        if not len(tag) and (key := _key(supplier, (tag.text or "").strip()))
    }


def _postings(raw, monthly, book, held, flagged):
    by_position = {
        b["row"]: (i, case)
        for i, case in enumerate(monthly["cases"], 1)
        for b in case["books"]
    }
    for xml, row in zip(tally._read_vouchers(raw, set()), book["rows"], strict=True):
        if row["status"] == "excluded" or row["category"] not in (
            "Purchase",
            "Payment",
        ):
            continue
        payment = row["category"] == "Payment"
        entry = {
            "row": row["position"],
            "voucher": row["number"],
            "date": row["date"],
            "kind": row["category"],
            "amount": row["credit"],
        }
        try:
            key, supported, parts, withholding = _bill(xml, row, monthly["ledger"])
        except tally.DayBookError:
            key, supported, parts, withholding = None, False, [], None
        entry["supported"] = supported
        if withholding:
            entry["withholding"] = withholding
        if parts:
            entry["allocations"] = parts
        elif (
            payment
            and not supported
            and (len(list(xml.iter("BILLALLOCATIONS.LIST"))) > 1 or (not key and len(row["lines"]) > 2))
        ):
            entry["problem"] = (
                "Check bill references, currency and signs against the supplier debit. "
                "Use one bank credit and at most one separate TDS Payable credit."
            )
        if supported:
            entry["party"] = tally._field(xml, "PARTYLEDGERNAME")
        if payment:
            i, case = by_position.get(row["position"], (None, None))
            entry.update(
                case=i,
                bank_status=case["status"] if case else "outside_ledger",
                bank=[],
            )
            if (monthly["period"], i) in held:
                entry["return_check"] = True
            if (monthly["period"], i) in flagged:
                entry["reference_check"] = True
            # Do not repeat or assign shared bank rows to individual bills.
            if case and len(case["books"]) == 1:
                entry["bank"] = case["bank"]
        yield key, entry, (_conflicts(xml) - {key} if not supported else set())


def _bank_warning(payment):
    if payment.get("return_check"):
        return "A declared reversal affects the payment. Check the original and return entries."
    if payment.get("reference_check"):
        return "A transaction ID or voucher reference recurs across months. Verify the other entry before allocating this payment."
    return None


def _payment_problem(payment, purchase):
    warning = _bank_warning(payment)
    if warning:
        return warning
    if not payment["supported"] or payment["party"] != purchase["party"]:
        return "Verify the payment allocation, party ledger and bank account."
    if payment["bank_status"] not in bank.CLOSED or not payment["bank"]:
        return (
            "A payment has unresolved or shared bank evidence. Inspect the bank case."
        )
    if payment["date"] < purchase["date"] or any(
        b["date"] < purchase["date"] for b in payment["bank"]
    ):
        return "Payment evidence predates the invoice. Check advances and dates."
    return None


def _purchase_problem(group):
    if not group or len(group["register"]) != 1 or len(group["purchases"]) != 1:
        return "Each bill needs exactly one register row and one purchase voucher."
    purchase, invoice = group["purchases"][0], group["register"][0]
    if (
        not purchase["supported"]
        or purchase["date"] != invoice["date"]
        or purchase["amount"] != invoice["gross"]
    ):
        return "Check each purchase date, supplier allocation and register gross."
    return None


def _resolve_batches(pending, groups, conflicts, unlinked):
    """Resolve references once, then propagate blocked bills through connected payments.

    Keep each statement record on its parent payment. The invoice links contain
    only the declared portion and its position on that payment's party line.
    """
    by_bill = defaultdict(list)
    keys = {}
    reasons = {}
    for record in pending:
        row = record["row"]
        keys[row] = [(a["gstin"], a["invoice"]) for a in record["allocations"]]
        for key in keys[row]:
            by_bill[key].append(row)
        warning = _bank_warning(record)
        if warning:
            reasons[row] = warning + " All invoice shares are withheld."
            continue
        # Check the bank rows once per payment, even for hundreds of bills.
        if record["bank_status"] not in bank.CLOSED or not record["bank"]:
            reasons[row] = (
                "Check the bank case. A single resolved payment voucher is required."
            )
            continue
        debits = [tally._paise(b["amount"]) for b in record["bank"]]
        expected = record.get("withholding", {}).get("bank_credit", record["amount"])
        if any(d is None or d >= 0 for d in debits) or -sum(debits) != tally._paise(expected):
            reasons[row] = "The linked statement debits do not reproduce the payment."
            continue
        earliest = min([record["date"], *(b["date"] for b in record["bank"])])
        for key in keys[row]:
            group = groups.get(key)
            problem = _purchase_problem(group)
            if problem:
                reasons[row] = problem
                break
            purchase = group["purchases"][0]
            if purchase["party"] != record["party"] or earliest < purchase["date"]:
                reasons[row] = (
                    "Check the supplier ledger and dates against every purchase."
                )
                break
    # An unresolved separate payment must not leave its peers looking complete.
    blocked = set(conflicts)
    for key in by_bill:
        group = groups.get(key)
        if not _purchase_problem(group) and any(
            _payment_problem(p, group["purchases"][0]) for p in group["payments"]
        ):
            blocked.add(key)
    for row in reasons:
        blocked.update(keys[row])
    queue = list(blocked)
    while queue:
        key = queue.pop()
        for row in by_bill.get(key, ()):
            if row in reasons:
                continue
            reasons[row] = (
                "Another unresolved allocation affects a bill in this payment."
            )
            for peer in keys[row]:
                if peer not in blocked:
                    blocked.add(peer)
                    queue.append(peer)

    accepted = []
    for record in pending:
        row = record["row"]
        if row in reasons:
            record.update(supported=False, problem=reasons[row])
            unlinked.append(record)
            for key in keys[row]:
                conflicts[key].append(row)
            continue
        accepted.append(record)
        for key, part in zip(keys[row], record["allocations"], strict=True):
            groups[key]["payments"].append(
                {
                    "row": row,
                    "kind": "Payment",
                    "voucher": record["voucher"],
                    "date": record["date"],
                    "amount": part["amount"],
                    "allocation": part["position"],
                    "has_withholding": "withholding" in record,
                    "case": record["case"],
                    "bank_status": record["bank_status"],
                    "party": record["party"],
                    "supported": True,
                    "bank": [],
                }
            )
    return accepted


def _assess(item):
    register, portal = item["register"], item["gstr2b"]
    purchases, payments = item["purchases"], item["payments"]
    issues = []
    item.update(
        issues=issues,
        linked_amount=None,
        gross_less_linked=None,
        base_difference=None,
        tax_difference=None,
    )
    if len(register) != 1:
        issues.append(
            "Duplicate purchase register rows."
            if register
            else "Absent from the selected purchase register."
        )
    if len(portal) != 1:
        issues.append(
            "Duplicate GSTR-2B rows." if portal else "Absent from the selected GSTR-2B."
        )
    if len(register) == len(portal) == 1:
        for field, label in (
            ("date", "Invoice date"),
            ("base", "Taxable value"),
            ("tax", "Recorded tax"),
        ):
            if field != "date":
                item[field + "_difference"] = money(
                    paise(register[0][field]) - paise(portal[0][field])
                )
            if register[0][field] != portal[0][field]:
                issues.append(
                    f"{label} differs between the purchase register and GSTR-2B."
                )
    if len(purchases) != 1 or not purchases[0]["supported"]:
        issues.append(
            "Check the purchase voucher and its single supplier bill allocation."
        )
    if not payments and not item["conflicting_rows"]:
        issues.append(
            "No payment with this supplier and bill reference in the selected Day Book."
        )
    if item["conflicting_rows"]:
        issues.append(
            "A payment with unresolved bill details references this invoice. Inspect the Day Book before allocating any amount."
        )
        return
    if len(register) != 1 or len(purchases) != 1 or not purchases[0]["supported"]:
        return
    invoice, purchase = register[0], purchases[0]
    if purchase["date"] != invoice["date"] or purchase["amount"] != invoice["gross"]:
        issues.append(
            "Purchase date or supplier credit disagrees with the register date or gross amount."
        )
        return
    if not payments:
        return
    for payment in payments:
        if "allocation" in payment:
            # The complete batch was validated before invoice links were created.
            continue
        problem = _payment_problem(payment, purchase)
        if problem:
            issues.append(problem)
            return
    amount = sum(tally._paise(p["amount"]) for p in payments)
    gap = tally._paise(invoice["gross"]) - amount
    if any(p.get("has_withholding") for p in payments):
        # A bill reference allocates the supplier debit. It cannot split the
        # bank and TDS credits. Keep cash-only fields unavailable.
        item.update(supplier_allocated=money(amount), gross_less_allocated=money(gap))
        issues.append(
            "Verify the TDS Payable credit against independent evidence. "
            "The supplier allocation includes withholding and does not prove cash paid per bill."
        )
        if gap:
            issues.append(
                "Supplier allocations fall short of invoice gross."
                if gap > 0 else "Supplier allocations exceed invoice gross."
            )
        return
    item.update(linked_amount=money(amount), gross_less_linked=money(gap))
    if gap:
        issues.append(
            "Linked debits fall short of invoice gross."
            if gap > 0
            else "Linked debits exceed invoice gross."
        )


def _bank_context(monthly, window):
    """Use only verified month sources. Reuse alerts are distinct from reversals."""
    month = monthly["period"]
    context = {}
    checks = []
    returns = monthly.get("reversal_groups", [])
    if window is not None:
        matched = [m for m in window["months"] if m["period"] == month]
        if (
            window["status"] != "APPROVED"
            or not window["continuity"]
            or window["client_id"] != monthly["client_id"]
            or window["ledger"] != monthly["ledger"]
            or len(matched) != 1
            or any(
                matched[0][k] != monthly[k]
                for k in ("review_id", "fingerprint", "daybook_id", "statement_id")
            )
        ):
            raise TraceError(
                "Select an approved range containing this exact monthly bank review."
            )
        context["return_window"] = {
            "review_id": window["review_id"],
            "fingerprint": window["fingerprint"],
            "from": window["months"][0]["period"],
            "through": window["months"][-1]["period"],
        }
        for rows in window["repeated_ids"]:
            if any(r["period"] == month for r in rows):
                checks.append(
                    {
                        "group": len(checks) + 1,
                        "status": "repeated_id",
                        "reason": "This bank transaction ID occurs in more than one month. Verify the account and each original reference.",
                        "rows": rows,
                    }
                )
        for alert in window.get("reference_alerts", []):
            if alert["period"] == month:
                checks.append(
                    {
                        "group": len(checks) + 1,
                        "status": "outside_voucher",
                        "reason": alert["reason"],
                        "rows": [*alert["matched_bank"], *alert["outside"]],
                    }
                )
        returns = [
            g
            for g in window.get("reversal_groups", [])
            if any(r["period"] == month for r in g["rows"])
        ]
    if returns:
        context["reversal_groups"] = returns
    if checks:
        context["reference_checks"] = checks
    return context, reversals.affected(returns), reversals.affected(checks)


def trace(register, portal, daybook, monthly, *, window=None):
    """Keep tax discrepancies independent of the strength of payment evidence."""
    month = monthly["period"]
    context, held, flagged = _bank_context(monthly, window)
    groups = defaultdict(
        lambda: {"register": [], "gstr2b": [], "purchases": [], "payments": []}
    )
    for name, raw, label in (
        ("register", register, "purchase register"),
        ("gstr2b", portal, "GSTR-2B"),
    ):
        for key, record in _register(raw, month, label):
            groups[key][name].append(record)
    book = tally.analyse(daybook, month)
    unlinked, pending = [], []
    conflicts = defaultdict(list)
    for key, record, uncertain in _postings(daybook, monthly, book, held, flagged):
        for hint in uncertain:
            conflicts[hint].append(record["row"])
        if record.get("allocations"):
            pending.append(record)
        elif not key:
            unlinked.append(record)
        else:
            groups[key][
                "purchases" if record["kind"] == "Purchase" else "payments"
            ].append(record)
    accepted = _resolve_batches(pending, groups, conflicts, unlinked)
    batches = [r for r in accepted if "withholding" not in r]
    withheld_tax = [r for r in accepted if "withholding" in r]
    if withheld_tax:
        context["withholding_payments"] = withheld_tax
        context["withholding_totals"] = {
            "supplier_debit": money(sum(paise(r["amount"]) for r in withheld_tax)),
            "bank_credit": money(
                sum(paise(r["withholding"]["bank_credit"]) for r in withheld_tax)
            ),
            "tds_credit": money(
                sum(paise(r["withholding"]["tds_credit"]) for r in withheld_tax)
            ),
        }
    items = []
    for (gstin, invoice), group in sorted(groups.items()):
        item = {"gstin": gstin, "invoice": invoice, **group}
        item["conflicting_rows"] = sorted(conflicts.get((gstin, invoice), []))
        item["payments"].sort(key=lambda payment: payment["row"])
        _assess(item)
        item["status"] = "review" if item["issues"] else "consistent"
        items.append(item)
    return {
        "version": VERSION,
        **context,
        "period": month,
        "ledger": monthly["ledger"],
        "items": items,
        "counts": dict(Counter(i["status"] for i in items)),
        "unlinked": sorted(unlinked, key=lambda r: r["row"]),
        "shared_payments": batches,
        "shared_total": money(sum(tally._paise(b["amount"]) for b in batches)),
        "bank_exceptions": monthly["exceptions"],
    }
