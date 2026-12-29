"""One-month INR reconciliation. Each source row belongs to exactly one case."""

import csv
import io
from collections import Counter, defaultdict
from datetime import date

from app.accounting import reversals
from app.accounting.financial_intelligence import IDENTIFIER as CODE
from app.accounting.financial_intelligence import money, paise, valid_date

VERSION = 1
BALANCE_VERSION = 2
MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 10_000
MAX_REFS = 8
WINDOW = 3
HEADER = [
    "transaction_id",
    "date",
    "ledger",
    "currency",
    "debit",
    "credit",
    "voucher_refs",
]
CONTROL_FIELDS = ["bank_opening", "bank_closing", "books_opening", "books_closing"]
BALANCE_HEADER = [*HEADER, "running_balance", *CONTROL_FIELDS]
REVERSAL_HEADER = [*HEADER, "reversal_of"]
BALANCE_REVERSAL_HEADER = [*BALANCE_HEADER, "reversal_of"]
TEMPLATES = (HEADER, BALANCE_HEADER, REVERSAL_HEADER, BALANCE_REVERSAL_HEADER)
CLOSED = {"matched", "split"}


class StatementError(ValueError):
    """Fixed user-facing diagnostics. Do not echo input fields."""


def voucher_key(identifier):
    """Only fold ASCII references. Distinct Tally numbers must never acquire
    an ASCII identity through Unicode expansion, e.g. Straße versus STRASSE.
    """
    return identifier.casefold() if identifier.isascii() else identifier


def _balance(field, row):
    magnitude = paise(field.removeprefix("-"))
    if magnitude is None:
        raise StatementError(
            f"Enter all required balances as signed INR decimals on CSV row {row}."
        )
    return -magnitude if field.startswith("-") else magnitude


def _check_chain(chronological, controls):
    """Validate one whole ordering without mutating amounts or source rows."""
    previous_date = ""
    running = controls["bank_opening"]
    for row in chronological:
        if row["date"] < previous_date:
            raise StatementError(
                "Sort the complete statement in posting order or reverse posting order."
            )
        previous_date = row["date"]
        running += row["amount"]
        if row["running_balance"] != running:
            raise StatementError(
                f"Running balance does not agree on CSV row {row['row']}. Check opening balance, order and missing or repeated entries."
            )
    if running != controls["bank_closing"]:
        raise StatementError(
            "The last running balance does not agree with the supplied bank closing balance."
        )


def _verify_statement(rows, controls):
    # Dates determine the direction unless every posting falls on the same day.
    # With tied dates, try both complete orders. Never sort individual entries.
    reverse = rows[0]["date"] > rows[-1]["date"]
    same_day = len(rows) > 1 and all(r["date"] == rows[0]["date"] for r in rows)
    if same_day:
        # Start with the more likely direction for useful error row numbers.
        reverse = (
            rows[0]["running_balance"] == controls["bank_closing"]
            and rows[-1]["running_balance"] != controls["bank_closing"]
        )
    try:
        _check_chain(reversed(rows) if reverse else rows, controls)
    except StatementError as first_error:
        if not same_day:
            raise
        try:
            _check_chain(rows if reverse else reversed(rows), controls)
        except StatementError:
            raise first_error from None
    for row in rows:
        row["running_balance"] = money(row["running_balance"])


def _balance_report(controls, book_total, cases):
    # The source balances are declarations, not independent proof of completeness.
    opening = controls["bank_opening"] - controls["books_opening"]
    closing = controls["bank_closing"] - controls["books_closing"]
    positive = negative = expected = residual = None
    status = "incomplete"
    if book_total is not None:
        expected = controls["books_opening"] + book_total
        residual = controls["books_closing"] - expected
        positive = sum(max(c["difference"], 0) for c in cases)
        negative = sum(min(c["difference"], 0) for c in cases)
        if opening + positive + negative - residual != closing:
            raise StatementError(
                "Source amounts and case totals do not agree. Check the comparison."
            )
        status = "books_mismatch" if residual else "consistent"
    return {
        **{field: money(value) for field, value in controls.items()},
        "opening_difference": money(opening),
        "positive_case_total": money(positive),
        "negative_case_total": money(negative),
        "books_expected_closing": money(expected),
        "books_control_difference": money(residual),
        "closing_difference": money(closing),
        "status": status,
    }


def _statement(raw, period):
    if not raw or len(raw) > MAX_BYTES:
        raise StatementError("Choose a non-empty CSV up to 2 MiB.")
    records = []
    ledger = None
    controls = None
    try:
        reader = csv.reader(
            io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True
        )
        header = next(reader, None)
        if header not in TEMPLATES:
            raise StatementError("Use the bank template and its exact column order.")
        for n, values in enumerate(reader, 2):
            if n > MAX_ROWS + 1:
                raise StatementError("Limit the statement to 10,000 rows.")
            if (
                len(values) != len(header)
                or reader.line_num != n
                or any(len(v) > 640 or not v.isprintable() for v in values)
            ):
                raise StatementError(f"Check the fields on CSV row {n}.")
            fields = [v.strip() for v in values]
            tid, day, account, currency, debit, credit, refs = fields[: len(HEADER)]
            if not account or len(account) > 256 or (ledger and account != ledger):
                raise StatementError(
                    f"Use one exact Tally bank ledger name throughout the file. Check row {n}."
                )
            ledger = account
            if not valid_date(day) or day[:7] != period:
                raise StatementError(
                    f"CSV row {n} needs a valid YYYY-MM-DD date in the Day Book month."
                )
            if currency != "INR" or not CODE.fullmatch(tid):
                raise StatementError(
                    f"Check INR currency and transaction ID on CSV row {n}."
                )
            dr, cr = paise(debit or "0"), paise(credit or "0")
            if dr is None or cr is None or bool(dr) == bool(cr):
                raise StatementError(
                    f"Enter exactly one positive debit or credit to paise precision on CSV row {n}."
                )
            references = [v.strip() for v in refs.split("|")] if refs else []
            keys = [voucher_key(v) for v in references]
            if (
                len(keys) > MAX_REFS
                or len(set(keys)) != len(keys)
                or any(not CODE.fullmatch(k) for k in references)
            ):
                raise StatementError(
                    f"Check the voucher numbers on CSV row {n}. Use up to eight separated by |."
                )
            records.append(
                {
                    "row": n,
                    "id": tid,
                    "date": day,
                    "refs": refs,
                    "amount": cr - dr,
                    "keys": tuple(sorted(keys)),
                }
            )
            if header[-1] == "reversal_of" and fields[-1]:
                if not CODE.fullmatch(fields[-1]):
                    raise StatementError(
                        f"Use a single original transaction ID for the reversal on CSV row {n}."
                    )
                records[-1]["reversal_of"] = fields[-1]
            if header in (BALANCE_HEADER, BALANCE_REVERSAL_HEADER):
                running, *declared = fields[len(HEADER) : len(BALANCE_HEADER)]
                if n == 2:
                    controls = {
                        k: _balance(v, n)
                        for k, v in zip(CONTROL_FIELDS, declared, strict=True)
                    }
                elif any(declared):
                    raise StatementError(
                        f"Put the four opening and closing balances on CSV row 2 only. Check row {n}."
                    )
                records[-1]["running_balance"] = _balance(running, n)
    except (UnicodeError, csv.Error) as exc:
        raise StatementError("The statement must be well-formed UTF-8 CSV.") from exc
    if not records:
        raise StatementError("The statement has no transactions.")
    if controls is not None:
        _verify_statement(records, controls)
    return ledger, records, controls


def _postings(daybook, ledger):
    # Statement credits increase the bank balance. In the books that is a debit.
    postings = []
    for voucher in daybook["rows"]:
        if voucher["status"] == "excluded":
            continue
        lines = [
            (n, line)
            for n, line in enumerate(voucher["lines"], 1)
            if line["ledger"] == ledger
        ]
        if not lines:
            continue
        amount = None
        if voucher["status"] == "included" and len(lines) == 1:
            entry = lines[0][1]
            value = paise(entry["amount"].removeprefix("-"))
            if value:
                amount = value if entry["side"] == "Debit" else -value
        postings.append(
            {
                "row": voucher["position"],
                "id": voucher["number"],
                "date": voucher["date"],
                "lines": [n for n, _ in lines],
                "_cheque": lines[0][1].get("cheque") if len(lines) == 1 else None,
                "amount": amount,
            }
        )
    if not postings:
        raise StatementError(
            "No active posting for this ledger. Check the exact Tally bank ledger name."
        )
    return postings


def _display(row):
    return {
        **{k: v for k, v in row.items() if k not in {"keys", "_cheque"}},
        "amount": money(row["amount"]),
    }


def _cheque_exception(bank, books):
    """Only a single debit may corroborate an issued cheque in this pilot."""
    instruments = [(book, book["_cheque"]) for book in books if book.get("_cheque")]
    if not instruments:
        return None
    if any(c.get("incomplete") for _, c in instruments):
        return (
            "ambiguous",
            "Cheque details are incomplete or inconsistent. Check the original allocation.",
        )
    if any(c.get("reused") for _, c in instruments):
        return (
            "ambiguous",
            "Cheque number reused on this ledger. Check every declaration.",
        )
    if len(bank) != 1 or len(books) != 1:
        return (
            "conflict",
            "A cheque needs a single debit for one voucher. Check the allocation even when the totals agree.",
        )
    book, cheque = instruments[0]
    if cheque["date"] > min(book["date"], bank[0]["date"]):
        return (
            "conflict",
            "Cheque date is later than the voucher or bank debit. Inspect the instrument and posting dates.",
        )
    return None


def _case(status, reason, bank, books):
    # Preserve more specific duplicate, partial, excess and missing-source
    # findings. Guard both explicit matches and amount-only suggestions.
    if status in CLOSED or status == "candidate":
        problem = _cheque_exception(bank, books)
        if problem:
            status, reason = problem
    bank_total = sum(b["amount"] for b in bank)
    book_total = sum(b["amount"] or 0 for b in books)
    return {
        "status": status,
        "reason": reason,
        "bank": [_display(b) for b in bank],
        "books": [_display(b) for b in books],
        "difference": None
        if any(b["amount"] is None for b in books)
        else bank_total - book_total,
    }


def _classify(bank, books):
    if any(p["amount"] is None for p in books):
        return (
            "book_review",
            "Review flagged vouchers, multiple ledger lines or zero postings in the Day Book.",
        )
    if not bank:
        return "books_only", "No corresponding bank transaction."
    if not books:
        return "bank_only", "No corresponding posting in this ledger."
    if len(bank) > 1 and len(books) > 1:
        return "ambiguous", "Overlapping references require manual allocation."
    if len({voucher_key(p["id"]) for p in books}) < len(books):
        return "ambiguous", "The voucher number identifies multiple postings."
    if {key for r in bank for key in r["keys"]} != {
        voucher_key(p["id"]) for p in books
    }:
        return "conflict", "One or more voucher numbers are missing from this ledger."
    if len({r["amount"] > 0 for r in bank + books}) != 1:
        return "conflict", "Bank and ledger directions disagree."
    if any(
        abs((date.fromisoformat(r["date"]) - date.fromisoformat(p["date"])).days)
        > WINDOW
        for r in bank
        for p in books
    ):
        return "conflict", "Posting dates fall outside the three-day matching window."
    total = abs(sum(b["amount"] for b in bank))
    expected = abs(sum(p["amount"] for p in books))
    if total < expected:
        return "partial", "Possible part payment. Verify the remaining amount."
    if total > expected:
        return "excess", "The bank amount exceeds the referenced postings."
    if len(bank) + len(books) > 2:
        return "split", "Referenced amounts agree across one split or combined payment."
    return "matched", "Reference, amount, direction and date window agree."


def reconcile(raw: bytes, daybook: dict):
    """Use a server-verified Day Book. No fuzzy allocation or subset searches."""
    ledger, bank, controls = _statement(raw, daybook["period"])
    books = _postings(daybook, ledger)
    cases = []
    ids = Counter(r["id"].casefold() for r in bank)
    counts = Counter((r["date"], r["amount"], r["keys"]) for r in bank)
    # Connect rows via explicit references before matching. Avoid greedy use of
    # a posting by the first row in the file. A duplicate blocks its component.
    by_ref = defaultdict(list)
    free_bank = defaultdict(list)
    free_books = defaultdict(list)
    by_number = defaultdict(list)
    for r in bank:
        for key in r["keys"]:
            by_ref[key].append(r)
    for p in books:
        key = voucher_key(p["id"])
        if key and key in by_ref:
            by_number[key].append(p)
        elif p["amount"] is None:
            cases.append(
                _case(
                    "book_review",
                    "Inspect the original voucher and ledger lines.",
                    [],
                    [p],
                )
            )
        else:
            free_books[p["date"], p["amount"]].append(p)

    def duplicate(r):
        return (
            ids[r["id"].casefold()] > 1 or counts[r["date"], r["amount"], r["keys"]] > 1
        )

    seen_refs = set()
    visited = set()
    for r in bank:
        if not r["keys"]:
            if duplicate(r):
                cases.append(
                    _case(
                        "duplicate",
                        "Repeated transaction ID or identical date, amount and references.",
                        [r],
                        [],
                    )
                )
            else:
                free_bank[r["date"], r["amount"]].append(r)
            continue
        if r["row"] in visited:
            continue
        pending = list(r["keys"])
        group, postings = [], []
        while pending:
            key = pending.pop()
            if key in seen_refs:
                continue
            seen_refs.add(key)
            postings.extend(by_number[key])
            for peer in by_ref[key]:
                if peer["row"] not in visited:
                    visited.add(peer["row"])
                    group.append(peer)
                    pending.extend(peer["keys"])
        group.sort(key=lambda x: x["row"])
        postings.sort(key=lambda x: x["row"])
        if any(duplicate(b) for b in group):
            status, reason = (
                "duplicate",
                "Repeated ID or identical transaction details. Check the entire group.",
            )
        else:
            status, reason = _classify(group, postings)
        cases.append(_case(status, reason, group, postings))

    for key in sorted(free_bank.keys() | free_books.keys()):
        incoming, postings = free_bank[key], free_books[key]
        if not incoming or not postings:
            for row in incoming:
                cases.append(
                    _case(
                        "bank_only",
                        "No same-day posting with this signed amount.",
                        [row],
                        [],
                    )
                )
            for posting in postings:
                cases.append(
                    _case(
                        "books_only",
                        "No corresponding bank transaction.",
                        [],
                        [posting],
                    )
                )
        elif len(incoming) == len(postings) == 1:
            cases.append(
                _case(
                    "candidate",
                    "Same date and amount only. Verify the missing reference.",
                    incoming,
                    postings,
                )
            )
        else:
            cases.append(
                _case(
                    "ambiguous",
                    "Multiple possible postings. Verify the missing reference.",
                    incoming,
                    postings,
                )
            )

    # Control totals include suspected bank duplicates so input rows never disappear.
    raw_total = sum(r["amount"] for r in bank)
    available = [p for p in books if p["amount"] is not None]
    book_total = sum(p["amount"] for p in available)
    groups = reversals.flag_month(cases, daybook["period"])
    summary = Counter(c["status"] for c in cases)
    report = {}
    if controls is not None:
        report["balances"] = _balance_report(
            controls, book_total if len(available) == len(books) else None, cases
        )
    for case in cases:
        case["difference"] = money(case["difference"])
    # Keep v1 evidence byte-for-byte compatible with previously saved comparisons.
    return {
        **report,
        **({"reversal_groups": groups} if groups else {}),
        "version": BALANCE_VERSION if controls is not None else VERSION,
        "period": daybook["period"],
        "ledger": ledger,
        "cases": cases,
        "counts": dict(summary),
        "exceptions": sum(v for k, v in summary.items() if k not in CLOSED),
        "bank_rows": len(bank),
        "book_rows": len(books),
        "unvalued": len(books) - len(available),
        "bank_net": money(raw_total),
        "books_net": money(book_total) if available else None,
        "difference": money(raw_total - book_total)
        if len(available) == len(books)
        else None,
        "daybook_counts": daybook["counts"],
        "has_company_header": daybook["has_company_header"],
    }
