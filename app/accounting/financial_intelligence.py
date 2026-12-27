"""Bounded, read-only arithmetic over a normalized synthetic invoice register.

Values are integer paise. Tax fields are recorded amounts, never inferred rates,
ITC eligibility, tax liability, profit, or cash flow.
"""

import csv
import hashlib
import io
import re
from collections import Counter
from datetime import date

VERSION = 1
MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 10_000
HEADERS = (
    "transaction_id",
    "date",
    "kind",
    "currency",
    "base",
    "cgst",
    "sgst",
    "igst",
    "tds",
    "tds_reference",
    "tds_event_date",
)
KINDS = {"sale", "sales_return", "purchase", "purchase_return", "expense"}
AMOUNTS = ("base", "cgst", "sgst", "igst", "tds")
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,79}")
MONEY = re.compile(r"[0-9]{1,16}(?:\.[0-9]{1,2})?")
MONTH = re.compile(r"[1-9][0-9]{3}-(?:0[1-9]|1[0-2])")
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
LEGACY_TDS = re.compile(r"\b194[A-Z]{0,3}(?:\b|\()", re.IGNORECASE)

SOURCES = {
    "tds_transition": {
        "authority": "Income Tax Department",
        "title": "Income Tax Act 2025 — TDS Compliance FAQs 1–4",
        "url": "https://www.incometax.gov.in/iec/foportal/help/all-topics/e-filing-services/tds-compliance",
        "checked": "2026-12-27",
        "note": "The relevant earlier credit/payment event determines the governing Act. From 1 April 2026, check the corresponding section 393 table item.",
    },
    "itc_conditions": {
        "authority": "CBIC",
        "title": "CGST Act — section 16 (official historical compilation)",
        "url": "https://cbic-gst.gov.in/pdf/CGST-Act-Updated-01082021.pdf#page=39",
        "checked": "2026-12-27",
        "note": "Recorded purchase tax cannot establish ITC entitlement. Check current legislation, conditions and amendments for the period.",
    },
    "itc_utilization": {
        "authority": "CBIC",
        "title": "Circular 98/17/2019-GST — ITC utilization",
        "url": "https://cbic-gst.gov.in/pdf/Circular-98-17-2019-GST.pdf",
        "checked": "2026-12-27",
        "note": "Tax-head utilization is subject to rules and credit-ledger balances. Recorded input and output amounts alone cannot establish cash payable.",
    },
}


class RegisterError(ValueError):
    """Fixed messages safe to display without exposing raw input."""


def paise(value):
    if not MONEY.fullmatch(value):
        return None
    whole, _, fraction = value.partition(".")
    return int(whole) * 100 + int(fraction.ljust(2, "0"))


def money(value):
    if value is None:
        return None
    sign = "-" if value < 0 else ""
    whole, fraction = divmod(abs(value), 100)
    return f"{sign}{whole}.{fraction:02d}"


def valid_date(value):
    if not DATE.fullmatch(value):
        return False
    try:
        date.fromisoformat(value)
        return True
    except ValueError:
        return False


def parse(raw: bytes, period: str):
    if not isinstance(period, str) or not MONTH.fullmatch(period):
        raise RegisterError("Select a valid month in YYYY-MM format.")
    if not raw or len(raw) > MAX_BYTES:
        raise RegisterError("Select a non-empty CSV up to 2 MiB.")
    try:
        decoded = raw.decode("utf-8-sig")
        if "\x00" in decoded:
            raise RegisterError("CSV contains unsupported control characters.")
        reader = csv.reader(io.StringIO(decoded, newline=""), strict=True)
        header = next(reader, None)
        if header != list(HEADERS):
            raise RegisterError("Use the exact CSV template header and column order.")
        rows = []
        while True:
            line = reader.line_num + 1
            values = next(reader, None)
            if values is None:
                break
            if reader.line_num > MAX_ROWS + 1 or len(rows) >= MAX_ROWS:
                raise RegisterError("The register exceeds 10,000 data rows.")
            if len(values) != len(HEADERS) or reader.line_num != line:
                raise RegisterError(
                    f"CSV row {line} must have exactly 11 single-line fields."
                )
            if any(
                len(v) > 128 or any(ord(c) < 32 or ord(c) == 127 for c in v)
                for v in values
            ):
                raise RegisterError(f"CSV row {line} has an unsupported field.")
            rows.append((line, dict(zip(HEADERS, (v.strip() for v in values)))))
    except (UnicodeError, csv.Error) as exc:
        raise RegisterError("Use a valid UTF-8 CSV in the supplied template.") from exc
    if not rows:
        raise RegisterError("The register contains no data rows.")
    return rows


def inspect_row(line, raw, period):
    problems, warnings = [], []
    identifier = (
        raw["transaction_id"] if IDENTIFIER.fullmatch(raw["transaction_id"]) else None
    )
    if not identifier:
        problems.append("invalid_transaction_id")
    if not valid_date(raw["date"]):
        problems.append("invalid_date")
    elif raw["date"][:7] != period:
        problems.append("outside_selected_month")
    if raw["kind"] not in KINDS:
        problems.append("unsupported_kind")
    if raw["currency"] != "INR":
        problems.append("unsupported_currency")
    amounts = {field: paise(raw[field]) for field in AMOUNTS}
    for field, amount in amounts.items():
        if amount is None:
            problems.append("invalid_" + field)
    if not problems:
        gst = sum(amounts[h] for h in ("cgst", "sgst", "igst"))
        if amounts["base"] == 0:
            warnings.append("zero_base")
        if amounts["igst"] and (amounts["cgst"] or amounts["sgst"]):
            warnings.append("mixed_gst_heads")
        if amounts["cgst"] != amounts["sgst"]:
            warnings.append("unequal_central_state_tax")
        if amounts["tds"]:
            if raw["kind"] not in {"purchase", "expense"}:
                problems.append("unsupported_tds_direction")
            if amounts["tds"] > amounts["base"] + gst:
                problems.append("tds_exceeds_document_total")
            if not raw["tds_reference"]:
                warnings.append("missing_tds_reference")
            event = raw["tds_event_date"]
            if not valid_date(event):
                warnings.append("tds_event_date_unverified")
            elif event > raw["date"]:
                # This is an invoice register, not an independently established
                # earlier credit/payment date. Later events need review too.
                warnings.append("tds_event_after_document_date")
            if LEGACY_TDS.search(raw["tds_reference"]):
                if not valid_date(event):
                    warnings.append("legacy_tds_reference_check_transition")
                elif event >= "2026-04-01":
                    warnings.append("legacy_tds_reference_after_transition")
        elif raw["tds_reference"] or raw["tds_event_date"]:
            warnings.append("tds_metadata_without_amount")
    return {
        "row": line,
        "id": identifier,
        "date": raw["date"] if valid_date(raw["date"]) else None,
        "kind": raw["kind"] if raw["kind"] in KINDS else None,
        "currency": raw["currency"]
        if re.fullmatch(r"[A-Z]{3}", raw["currency"])
        else None,
        "problems": problems,
        "warnings": warnings,
        "amounts": amounts,
    }


def analyse(raw: bytes, period: str):
    rows = [inspect_row(line, item, period) for line, item in parse(raw, period)]
    ids = Counter(r["id"].casefold() for r in rows if r["id"])
    included = []
    evidence = []
    for row in rows:
        if row["id"] and ids[row["id"].casefold()] > 1:
            row["problems"].append("duplicate_transaction_id")
        status = (
            "excluded"
            if row["problems"]
            else "review"
            if row["warnings"]
            else "included"
        )
        if status != "excluded":
            included.append(row)
            # Whole-register sums include warned rows, transparently.
        evidence.append(
            {
                "row": row["row"],
                "id": row["id"],
                "date": row["date"],
                "kind": row["kind"],
                "currency": row["currency"],
                "status": status,
                "problems": row["problems"],
                "warnings": row["warnings"],
                "amounts": {
                    k: money(v) if row["currency"] == "INR" else None
                    for k, v in row["amounts"].items()
                },
            }
        )

    def metric(key, label, formula, weight):
        # Evidence retains physical source row numbers. An empty contributing
        # set gives zero only when at least one valid record exists.
        parts = [(r["row"], weight(r["kind"], r["amounts"])) for r in included]
        contributions = [
            {"row": line, "amount": money(amount)} for line, amount in parts if amount
        ]
        return {
            "key": key,
            "label": label,
            "formula": formula,
            "value": money(sum(amount for _, amount in parts)) if included else None,
            "contributions": contributions,
        }

    sales = {"sale": 1, "sales_return": -1}
    purchases = {"purchase": 1, "purchase_return": -1}
    costs = {**purchases, "expense": 1}
    metrics = [
        metric(
            "net_sales",
            "Net recorded sales base",
            "Sales − sales returns",
            lambda k, a: sales.get(k, 0) * a["base"],
        ),
        metric(
            "net_purchases",
            "Net recorded purchase base",
            "Purchases − purchase returns",
            lambda k, a: purchases.get(k, 0) * a["base"],
        ),
        metric(
            "expenses",
            "Recorded expense base",
            "Expenses",
            lambda k, a: a["base"] if k == "expense" else 0,
        ),
        metric(
            "base_difference",
            "Difference of supplied bases",
            "Net sales − net purchases − expenses; incomplete P&L",
            lambda k, a: (sales.get(k, 0) - costs.get(k, 0)) * a["base"],
        ),
    ]
    for head in ("cgst", "sgst", "igst"):
        metrics.extend(
            [
                metric(
                    "out_" + head,
                    "Recorded outward " + head.upper(),
                    "Sales tax − sales return tax",
                    lambda k, a, head=head: sales.get(k, 0) * a[head],
                ),
                metric(
                    "in_" + head,
                    "Recorded inward " + head.upper(),
                    "Purchase and expense tax − purchase return tax",
                    lambda k, a, head=head: costs.get(k, 0) * a[head],
                ),
            ]
        )
    metrics.append(
        metric(
            "tds_recorded",
            "Recorded withholding on purchases/expenses",
            "Sum of supplied TDS amounts",
            lambda k, a: a["tds"],
        )
    )
    counts = Counter(r["status"] for r in evidence)
    return {
        "version": VERSION,
        "period": period,
        "currency": "INR",
        "source_sha256": hashlib.sha256(raw).hexdigest(),
        "counts": {k: counts[k] for k in ("included", "review", "excluded")},
        "scope": "no_valid_rows"
        if not included
        else "partial"
        if counts["excluded"]
        else "supplied_rows",
        "metrics": metrics,
        "rows": evidence,
        "unavailable": {
            "profit": "Inventory, depreciation, accruals and other accounts are absent.",
            "cash_flow": "Payment and balance evidence is absent.",
            "gst_payable": "Current eligibility, credit balances, rates and utilization are not established.",
            "tds_payable": "Applicable rates, thresholds, earlier events and remittances are not established.",
            "income_tax_payable": "Complete taxable income, governing regime and adjustments are absent.",
        },
        "sources": SOURCES,
    }


if __name__ == "__main__":
    import argparse
    import json
    from pathlib import Path

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("--month", required=True)
    args = parser.parse_args()
    try:
        with args.csv.open("rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
        print(json.dumps(analyse(raw, args.month), ensure_ascii=False, indent=2))
    except RegisterError as exc:
        parser.exit(2, str(exc) + "\n")
