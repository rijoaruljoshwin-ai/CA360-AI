"""Read-only classification of single-month INR Day Book XML exports."""

import re
from collections import Counter
from datetime import date
from io import BytesIO
from xml.etree.ElementTree import ParseError

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from app.accounting.financial_intelligence import IDENTIFIER

MAX_BYTES = 5 * 1024 * 1024
MAX_VOUCHERS = 2000
MAX_NODES = 100_000
MAX_DEPTH = 40
MAX_LINES = 500
VERSION = 1

# Exact types only. A firm can give a custom voucher any name.
TYPES = {
    "sales": "Sales",
    "purchase": "Purchase",
    "receipt": "Receipt",
    "payment": "Payment",
    "journal": "Journal",
    "contra": "Contra",
    "credit note": "Credit note",
    "debit note": "Debit note",
}
_PATHS = {
    ("ENVELOPE", "BODY", "IMPORTDATA", "REQUESTDATA", "TALLYMESSAGE", "VOUCHER"),
    ("ENVELOPE", "BODY", "DATA", "TALLYMESSAGE", "VOUCHER"),
    ("ENVELOPE", "BODY", "DATA", "COLLECTION", "VOUCHER"),
    ("ENVELOPE", "TALLYMESSAGE", "VOUCHER"),
}
_LEDGERS = {"ALLLEDGERENTRIES.LIST", "LEDGERENTRIES.LIST"}
_INVENTORY = {"ALLINVENTORYENTRIES.LIST", "INVENTORYENTRIES.LIST"}


class DayBookError(ValueError):
    """Only fixed, non-sensitive errors are safe for the pilot UI."""


def _read_vouchers(raw, companies):
    if not raw or len(raw) > MAX_BYTES:
        raise DayBookError("Choose a non-empty Day Book XML file up to 5 MiB.")
    stack = []
    nodes = count = 0
    try:
        stream = ElementTree.iterparse(
            BytesIO(raw),
            events=("start", "end"),
            forbid_dtd=True,
            forbid_entities=True,
            forbid_external=True,
        )
        for event, element in stream:
            if event == "start":
                nodes += 1
                stack.append(element.tag)
                if len(stack) > MAX_DEPTH or nodes > MAX_NODES:
                    raise DayBookError(
                        "XML structure exceeds the pilot limit. Export a smaller batch."
                    )
                if element.tag.rsplit("}", 1)[-1].upper() == "VOUCHER":
                    if tuple(stack) not in _PATHS:
                        raise DayBookError(
                            "Unsupported voucher layout. Export Day Book as XML (Data Interchange)."
                        )
                    count += 1
                    if count > MAX_VOUCHERS:
                        raise DayBookError("Import at most 2,000 vouchers at once.")
                continue
            if element.tag == "SVCURRENTCOMPANY" and stack[-2:] == [
                "STATICVARIABLES",
                "SVCURRENTCOMPANY",
            ]:
                company = (element.text or "").strip()
                if len(element) or len(company) > 256:
                    raise DayBookError("Invalid company name in this export.")
                if company:
                    companies.add(" ".join(company.casefold().split()))
                if len(companies) > 1:
                    raise DayBookError("Export one company at a time.")
            if element.tag == "VOUCHER":
                yield element
                element.clear()
            elif "VOUCHER" not in stack:
                element.clear()
            stack.pop()
    except DayBookError:
        raise
    except (DefusedXmlException, ParseError, ValueError, LookupError) as exc:
        raise DayBookError(
            "Unreadable or unsafe XML. Export a valid Day Book with no DTD or external entities."
        ) from exc
    if not count:
        raise DayBookError("No supported voucher records found in this XML.")


def _field(element, tag):
    items = element.findall(tag)
    if not items:
        return ""
    if len(items) != 1 or len(items[0]):
        raise DayBookError("Ambiguous voucher field. Check the original XML export.")
    value = (items[0].text or "").strip()
    if len(value) > 256:
        raise DayBookError("A voucher field exceeds 256 characters.")
    return value


def _attribute(element, key):
    # Tally examples use both ACTION and Action.
    values = [v.strip() for name, v in element.attrib.items() if name.upper() == key]
    if len(values) > 1 or (values and len(values[0]) > 256):
        raise DayBookError("Check the voucher attributes in the XML export.")
    return values[0] if values else ""


def _paise(value):
    if not re.fullmatch(r"-?[0-9]{1,16}(?:\.[0-9]{1,2})?", value):
        return None
    whole, _, fraction = value.lstrip("-").partition(".")
    amount = int(whole) * 100 + int(fraction.ljust(2, "0"))
    return -amount if value.startswith("-") else amount


def _money(paise):
    if paise is None:
        return None
    return f"{paise // 100}.{paise % 100:02d}"


def cheque_allocation(entry):
    """Read only explicit declarations. Never guess from voucher names or amounts."""
    parts = entry.findall("BANKALLOCATIONS.LIST")
    if not any(
        "cheque" in "".join(tag.itertext()).casefold()
        for part in parts
        for tag in part.findall("TRANSACTIONTYPE")
    ):
        return None
    # Unverified numbers can disqualify a reused instrument, but must never
    # appear as verified numbers in a client response.
    numbers = {
        value.casefold()
        for part in parts
        for tag in part.findall("INSTRUMENTNUMBER")
        if IDENTIFIER.fullmatch(value := "".join(tag.itertext()).strip())
    }
    incomplete = {"incomplete": True, "numbers": sorted(numbers)}
    if entry.tag not in _LEDGERS or len(parts) != 1:
        return incomplete
    part = parts[0]
    try:
        number = _field(part, "INSTRUMENTNUMBER")
        day = _field(part, "INSTRUMENTDATE")
        amount = _paise(_field(part, "AMOUNT"))
        if (
            _field(part, "TRANSACTIONTYPE").casefold() == "cheque"
            and _field(part, "CURRENCYNAME").casefold() in {"", "inr", "₹", "rs.", "rs"}
            and IDENTIFIER.fullmatch(number)
            and amount is not None
            and amount > 0
            and amount == _paise(_field(entry, "AMOUNT"))
            and re.fullmatch("[0-9]{8}", day)
            and _field(entry, "ISDEEMEDPOSITIVE").casefold() == "no"
        ):
            return {"number": number, "date": date.fromisoformat(day).isoformat()}
    except ValueError:
        return incomplete
    return incomplete


def _mark_reused_cheques(rows):
    # One ledger at a time, including declarations on otherwise flagged vouchers.
    # Cancelled and excluded vouchers have no active posting lines.
    instruments = [
        (line["ledger"], line["cheque"])
        for row in rows
        if row["status"] != "excluded"
        for line in row["lines"]
        if "cheque" in line
    ]
    counts = Counter()
    for ledger, cheque in instruments:
        if cheque.get("incomplete"):
            counts.update((ledger, key) for key in cheque.pop("numbers"))
        else:
            counts[ledger, cheque["number"].casefold()] += 1
    for ledger, cheque in instruments:
        if (
            not cheque.get("incomplete")
            and counts[ledger, cheque["number"].casefold()] > 1
        ):
            cheque["reused"] = True


def _entries(voucher, issues):
    # Bill and batch values repeat the ledger posting. Never sum descendant AMOUNTs.
    entries = []
    tags = {child.tag for child in voucher}
    if len(tags & _LEDGERS) > 1 or len(tags & _INVENTORY) > 1:
        issues.append("Mixed posting layouts. Check for double counting.")
    for child in voucher:
        if child.tag in _LEDGERS:
            entries.append(child)
        elif child.tag in _INVENTORY:
            allocations = child.findall("ACCOUNTINGALLOCATIONS.LIST")
            amounts = [_paise(_field(line, "AMOUNT")) for line in allocations]
            if (
                not allocations
                or None in amounts
                or sum(amounts) != _paise(_field(child, "AMOUNT"))
            ):
                issues.append(
                    "Check the inventory amount against its ledger allocations."
                )
            entries.extend(allocations)
        elif child.tag in {
            "ACCOUNTINGALLOCATIONS.LIST",
            "INVENTORYENTRIESIN.LIST",
            "INVENTORYENTRIESOUT.LIST",
        }:
            issues.append("Unsupported allocation layout.")
    if len(entries) > MAX_LINES:
        raise DayBookError("A voucher exceeds the 500 posting limit.")
    return entries


def _voucher(voucher, position, period):
    day = _field(voucher, "DATE")
    try:
        if not re.fullmatch("[0-9]{8}", day):
            raise ValueError
        day = date.fromisoformat(day).isoformat()
    except ValueError as exc:
        raise DayBookError(
            f"Voucher {position} requires a valid YYYYMMDD date."
        ) from exc
    if day[:7] != period:
        raise DayBookError(
            f"Voucher {position} falls outside the chosen month. Check the export period."
        )

    issues = []
    number = _field(voucher, "VOUCHERNUMBER")
    declared = _field(voucher, "VOUCHERTYPENAME")
    attribute = _attribute(voucher, "VCHTYPE")
    source_type = declared or attribute
    category = TYPES.get(source_type.casefold())
    if declared and attribute and declared.casefold() != attribute.casefold():
        issues.append("Conflicting voucher types.")
        category = None
    if not category:
        issues.append("Confirm the voucher type manually.")
    if not number:
        issues.append("Missing voucher number.")
    row = {
        "position": position,
        "date": day,
        "number": number,
        "source_type": source_type,
        "_guid": (
            _field(voucher, "GUID") or _attribute(voucher, "REMOTEID")
        ).casefold(),
        "category": category,
        "issues": issues,
        "lines": [],
        "debit": None,
        "credit": None,
        "imbalance": None,
    }

    exclusions = []
    for field, reason in (
        ("ISCANCELLED", "Cancelled"),
        ("ISOPTIONAL", "Optional"),
        ("ISDELETED", "Deleted"),
        ("ISPOSTDATED", "Post-dated"),
    ):
        flag = _field(voucher, field).casefold()
        if flag == "yes":
            exclusions.append(reason)
        elif flag not in ("", "no"):
            issues.append("Unrecognized voucher status.")
    action = _attribute(voucher, "ACTION").casefold()
    if action in {"cancel", "delete"}:
        exclusions.append("Cancelled" if action == "cancel" else "Deleted")
    elif action not in ("", "create"):
        issues.append("Check the voucher action.")
    if exclusions:
        row.update(status="excluded", issues=list(dict.fromkeys(exclusions)))
        return row

    entries = _entries(voucher, issues)
    if len(entries) < 2:
        issues.append("Expected debit and credit postings.")
    debit = credit = 0
    complete = bool(entries)
    currencies = {_field(e, "CURRENCYNAME").casefold() for e in [voucher, *entries]}
    if currencies - {"", "inr", "₹", "rs.", "rs"}:
        issues.append("Only INR postings are supported.")
        complete = False
    for entry in entries:
        name = _field(entry, "LEDGERNAME")
        raw_amount = _field(entry, "AMOUNT")
        amount = _paise(raw_amount)
        flag = _field(entry, "ISDEEMEDPOSITIVE").casefold()
        direction = {"yes": "Debit", "no": "Credit"}.get(flag)
        if not name:
            issues.append("Missing ledger name.")
        if amount is None:
            issues.append(
                "Missing amount."
                if not raw_amount
                else "Check amount format or currency."
            )
        if direction is None:
            issues.append("Missing or unknown posting direction.")
        inconsistent = bool(
            amount and direction and (amount < 0) != (direction == "Debit")
        )
        if inconsistent:
            issues.append("Amount sign conflicts with posting direction.")
        line = {"ledger": name, "side": direction, "amount": raw_amount}
        instrument = cheque_allocation(entry)
        if instrument:
            line["cheque"] = instrument
        row["lines"].append(line)
        if amount is None or direction is None or inconsistent:
            complete = False
        elif direction == "Debit":
            debit += abs(amount)
        else:
            credit += abs(amount)
    if complete:
        row.update(
            debit=_money(debit),
            credit=_money(credit),
            imbalance=_money(abs(debit - credit)),
        )
        if debit != credit:
            issues.append("Debits and credits differ.")
        elif not debit:
            issues.append("Zero-value voucher.")
    row.update(
        status="review" if issues else "included", issues=list(dict.fromkeys(issues))
    )
    return row


def analyse(raw: bytes, period: str, *, client_name: str | None = None) -> dict:
    """Classify one export. Never merge its turnover with another export."""
    if not re.fullmatch(r"[1-9][0-9]{3}-(?:0[1-9]|1[0-2])", period):
        raise DayBookError("Choose a valid month in YYYY-MM format.")
    companies = set()
    rows = [
        _voucher(v, i, period) for i, v in enumerate(_read_vouchers(raw, companies), 1)
    ]
    if (
        companies
        and client_name is not None
        and " ".join(client_name.casefold().split()) not in companies
    ):
        raise DayBookError(
            "The export company differs from the selected client. Check the source and client."
        )

    _mark_reused_cheques(rows)

    def identity(row):
        return (row["source_type"].casefold(), row["number"].casefold())

    seen = Counter(
        identity(r) for r in rows if r["status"] != "excluded" and r["number"]
    )
    guids = Counter(
        r["_guid"] for r in rows if r["status"] != "excluded" and r["_guid"]
    )
    totals = {}
    for row in rows:
        guid = row.pop("_guid")
        if row["status"] == "excluded":
            continue
        if guids[guid] > 1:
            row["status"] = "review"
            row["issues"].append("Repeated voucher identifier in this file.")
        if seen[identity(row)] > 1:
            row["status"] = "review"
            row["issues"].append("Repeated type and voucher number in this month.")
        if row["status"] == "included":
            bucket = totals.setdefault(row["category"], {"count": 0, "paise": 0})
            bucket["count"] += 1
            bucket["paise"] += int(row["debit"].replace(".", ""))
    counts = Counter(row["status"] for row in rows)
    return {
        "version": VERSION,
        "has_company_header": bool(companies),
        "period": period,
        "rows": rows,
        "counts": {k: counts[k] for k in ("included", "review", "excluded")},
        "totals": [
            {"category": key, "count": value["count"], "amount": _money(value["paise"])}
            for key, value in sorted(totals.items())
        ],
    }
