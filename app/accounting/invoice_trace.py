"""Trace declared invoice references through four verified monthly originals.

No allocation by proximity, name, amount or tax rate. All amounts in paise.
"""

import csv
import io
import re
from collections import Counter, defaultdict

from app.accounting import bank, tally
from app.accounting.financial_intelligence import (
    IDENTIFIER,
    MAX_BYTES,
    MAX_ROWS,
    money,
    paise,
    valid_date,
)

VERSION = 1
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


def _bill(xml, row, ledger):
    """Accept one party bill allocation, never an inferred portion of a payment."""
    field = tally._field
    purchase = row["category"] == "Purchase"
    allocations = list(xml.iter("BILLALLOCATIONS.LIST"))
    reference = field(xml, "REFERENCE") if purchase else ""
    number = field(allocations[0], "NAME") if len(allocations) == 1 else ""
    key = _key(field(xml, "PARTYGSTIN"), number or reference)
    if not key:
        return None, False
    entries = [e for e in xml if e.tag in tally._LEDGERS]
    party = field(xml, "PARTYLEDGERNAME")
    lines = [e for e in entries if field(e, "LEDGERNAME") == party]
    if (
        row["status"] != "included"
        or len(allocations) != 1
        or not number
        or not party
        or party == ledger
        or len(lines) != 1
        or allocations[0] not in lines[0]
        or len(entries) != len(row["lines"])
        or (reference and _key(key[0], reference) != key)
    ):
        return key, False
    bill = allocations[0]
    amount = tally._paise(field(bill, "AMOUNT"))
    if (
        field(bill, "BILLTYPE") != ("New Ref" if purchase else "Agst Ref")
        or field(bill, "CURRENCYNAME").casefold() not in {"", "inr", "₹", "rs", "rs."}
        or not amount
        or amount != tally._paise(field(lines[0], "AMOUNT"))
        or abs(amount) != tally._paise(row["credit"])
        or (amount > 0) != purchase
    ):
        return key, False
    has_bank = any(field(e, "LEDGERNAME") == ledger for e in entries)
    return key, (not has_bank if purchase else has_bank and len(entries) == 2)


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


def _postings(raw, monthly, book):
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
            key, supported = _bill(xml, row, monthly["ledger"])
        except tally.DayBookError:
            key, supported = None, False
        entry["supported"] = supported
        if supported:
            entry["party"] = tally._field(xml, "PARTYLEDGERNAME")
        if payment:
            i, case = by_position.get(row["position"], (None, None))
            entry.update(
                case=i,
                bank_status=case["status"] if case else "outside_ledger",
                bank=[],
            )
            # Do not repeat or assign shared bank rows to individual bills.
            if case and len(case["books"]) == 1:
                entry["bank"] = case["bank"]
        yield key, entry, (_conflicts(xml) - {key} if not supported else set())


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
    if not payments:
        issues.append(
            "No payment with this supplier and bill reference in the selected Day Book."
        )
    if item["conflicting_rows"]:
        issues.append(
            "A conflicting or shared bill allocation also references this invoice. Inspect the Day Book before allocating any amount."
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
    if any(not p["supported"] or p["party"] != purchase["party"] for p in payments):
        issues.append("Verify the payment allocation, party ledger and bank account.")
        return
    if any(p["bank_status"] not in bank.CLOSED or not p["bank"] for p in payments):
        issues.append(
            "A payment has unresolved or shared bank evidence. Inspect the bank case."
        )
        return
    if any(
        p["date"] < invoice["date"]
        or any(b["date"] < invoice["date"] for b in p["bank"])
        for p in payments
    ):
        issues.append(
            "Payment evidence predates the invoice. Check advances and dates."
        )
        return
    amount = sum(tally._paise(p["amount"]) for p in payments)
    gap = tally._paise(invoice["gross"]) - amount
    item.update(linked_amount=money(amount), gross_less_linked=money(gap))
    if gap:
        issues.append(
            "Linked debits fall short of invoice gross."
            if gap > 0
            else "Linked debits exceed invoice gross."
        )


def trace(register, portal, daybook, monthly):
    """Keep tax discrepancies independent of the strength of payment evidence."""
    month = monthly["period"]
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
    unlinked = []
    conflicts = defaultdict(list)
    for key, record, uncertain in _postings(daybook, monthly, book):
        for hint in uncertain:
            conflicts[hint].append(record["row"])
        if not key:
            unlinked.append(record)
        else:
            groups[key][
                "purchases" if record["kind"] == "Purchase" else "payments"
            ].append(record)
    items = []
    for (gstin, invoice), group in sorted(groups.items()):
        item = {"gstin": gstin, "invoice": invoice, **group}
        item["conflicting_rows"] = conflicts.get((gstin, invoice), [])
        _assess(item)
        item["status"] = "review" if item["issues"] else "consistent"
        items.append(item)
    return {
        "version": VERSION,
        "period": month,
        "ledger": monthly["ledger"],
        "items": items,
        "counts": dict(Counter(i["status"] for i in items)),
        "unlinked": unlinked,
        "bank_exceptions": monthly["exceptions"],
    }
