"""Explicit, read-only mapping of a single INR CSV to the existing bank engine."""

import csv
import hashlib
import io
import json
import re

from app.accounting import bank

VERSION = 1
MEDIA = "application/vnd.ca360.statement"
MAX_OPTIONS = 4096
REQUIRED = ("transaction_id", "date", "debit", "credit")
OPTIONAL = ("voucher_refs", "running_balance", "currency", "reversal_of")
ALIASES = {
    "transaction_id": {
        "transactionid",
        "txnid",
        "transactionno",
        "transactionnumber",
        "utr",
    },
    "date": {"date", "transactiondate", "txndate", "postingdate"},
    "debit": {
        "debit",
        "withdrawal",
        "withdrawalamt",
        "withdrawalamount",
        "debitamount",
        "debitinr",
    },
    "credit": {
        "credit",
        "deposit",
        "depositamt",
        "depositamount",
        "creditamount",
        "creditinr",
    },
    "running_balance": {"balance", "runningbalance", "closingbalance", "balanceinr"},
    "currency": {"currency", "curr", "ccy", "currencycode"},
    "reversal_of": {
        "reversalof",
        "reversaloftransactionid",
        "reversaloftxnid",
        "reversedtransactionid",
    },
    # Never suggest a bank reference, cheque number or narration as a voucher.
    "voucher_refs": {"voucherrefs", "voucherno", "vouchernumber", "tallyvoucher"},
}
NUMBER = re.compile(
    r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,2}(?:,[0-9]{2})+,[0-9]{3})(?:\.[0-9]{1,2})?"
)
DATES = {"YYYY-MM-DD", "DD/MM/YYYY", "DD-MM-YYYY"}
Error = bank.StatementError


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise Error("Repeated import setting.")
    return result


def decode_options(raw):
    if not 0 < len(raw) <= MAX_OPTIONS:
        raise Error("Invalid import settings size.")
    try:
        options = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    except (ValueError, RecursionError) as exc:
        raise Error("Check the statement import settings.") from exc
    if not isinstance(options, dict):
        raise Error("Expected statement import settings.")
    return options


def encode_options(options):
    return json.dumps(
        options, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode()


def _read(raw, *, replay=False):
    if not 0 < len(raw) <= bank.MAX_BYTES:
        raise Error("Select a non-empty CSV up to 2 MiB.")
    try:
        reader = csv.reader(
            io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True
        )
        header = next(reader, [])
        if not 4 <= len(header) <= 64 or reader.line_num != 1:
            raise Error("Use a single header row with 4 to 64 columns.")
        names = [v.strip() for v in header]
        if any(not v or len(v) > 80 for v in names) or any(
            len(v) > 100 or not v.isprintable() for v in header
        ):
            raise Error("Use short, non-empty printable column headings.")
        if len({v.casefold() for v in names}) != len(names):
            raise Error("Remove duplicate column headings before mapping.")
        # Older importers treated the new eight-column header as a custom
        # layout. On replay only, allow it through the normal mapping checks
        # below. Any previously ignored return value still blocks the review.
        if names in bank.TEMPLATES and not (replay and names == bank.REVERSAL_HEADER):
            raise Error("This is a CA360 template. Use the standard preview.")
        rows = []
        for n, row in enumerate(reader, 2):
            if n > bank.MAX_ROWS + 1:
                raise Error("Limit the statement to 10,000 rows.")
            if (
                reader.line_num != n
                or len(row) != len(names)
                or any(len(v) > 640 or not v.isprintable() for v in row)
            ):
                raise Error(f"Check fields and line breaks on CSV row {n}.")
            rows.append([v.strip() for v in row])
    except (UnicodeError, csv.Error) as exc:
        raise Error("Choose a well-formed UTF-8 CSV.") from exc
    if not rows:
        raise Error("No statement transactions found.")
    return names, rows


def _key(name):
    return re.sub(r"[\s._()/-]", "", name.casefold())


def _aliases(names):
    keys = [_key(v) for v in names]
    return {
        key: [i for i, v in enumerate(keys) if v in accepted]
        for key, accepted in ALIASES.items()
    }


def _ledgers(book):
    return sorted(
        {
            line["ledger"]
            for row in book["rows"]
            if row["status"] != "excluded"
            for line in row["lines"]
            if line["ledger"] and line["ledger"].isprintable()
        }
    )


def columns(raw, book):
    names, rows = _read(raw)
    return {
        "version": VERSION,
        "period": book["period"],
        "source_sha256": hashlib.sha256(raw).hexdigest(),
        "columns": names,
        "row_count": len(rows),
        "ledgers": _ledgers(book),
        "suggestions": {k: v[0] for k, v in _aliases(names).items() if len(v) == 1},
    }


def _amount(value, n, *, signed=False):
    if not value and not signed:
        return ""
    digits = value.removeprefix("-") if signed else value
    if not NUMBER.fullmatch(digits):
        raise Error(f"Check decimal amounts and grouping on CSV row {n}.")
    return value.replace(",", "")


def _day(value, fmt, n):
    if fmt == "YYYY-MM-DD":
        return value
    sep = "/" if fmt == "DD/MM/YYYY" else "-"
    parts = value.split(sep)
    if len(parts) != 3:
        raise Error(f"Date does not match the selected format on CSV row {n}.")
    return "-".join(reversed(parts))


def convert(raw, book, options, *, replay=False):
    """Preserve row positions. The bank engine checks dates, signs and controls."""
    names, rows = _read(raw, replay=replay)
    expected = {
        "version",
        "source_sha256",
        "columns",
        "ledger",
        "date_format",
        "currency",
        "balances",
    }
    if (
        set(options) != expected
        or type(options["version"]) is not int
        or options["version"] != VERSION
    ):
        raise Error("Check the import version and settings.")
    if options["source_sha256"] != hashlib.sha256(raw).hexdigest():
        raise Error("The CSV changed. Read the columns again.")
    ledger, fmt, mapping = options["ledger"], options["date_format"], options["columns"]
    if not isinstance(ledger, str) or ledger not in _ledgers(book):
        raise Error("Choose the exact bank ledger from this Day Book.")
    if options["currency"] != "INR" or not isinstance(fmt, str) or fmt not in DATES:
        raise Error("Confirm an INR statement and select one date format.")
    if not isinstance(mapping, dict) or not set(REQUIRED) <= mapping.keys() <= set(
        REQUIRED + OPTIONAL
    ):
        raise Error("Map transaction ID, date, debit and credit columns.")
    if any(
        type(index) is not int or not 0 <= index < len(names)
        for index in mapping.values()
    ) or len(set(mapping.values())) != len(mapping):
        raise Error("Select a different valid column for each field.")
    aliases = _aliases(names)
    # Do not let one manual ledger mask a mixed-account export. Account
    # identifiers and unused narration stay out of the review and audit data.
    for index, heading in enumerate(names):
        key = _key(heading)
        if key in {"bankopening", "bankclosing", "booksopening", "booksclosing"}:
            raise Error("Use the CA360 balance template for embedded control totals.")
        if key in {
            "account",
            "accountno",
            "accountnumber",
            "acno",
            "acnumber",
            "bankaccount",
            "bankaccountnumber",
            "bankaccountno",
        }:
            if not rows[0][index] or any(row[index] != rows[0][index] for row in rows):
                raise Error("Choose one non-empty account throughout the statement.")
            if index in mapping.values():
                raise Error("Do not map an account identifier to a transaction field.")
        if key in {"ledger", "bankledger", "ledgername"} and any(
            row[index] != ledger for row in rows
        ):
            raise Error(
                "The ledger column does not agree with the selected Day Book ledger."
            )
        if (
            key in {"narration", "description", "remarks", "particulars", "details"}
            and index in mapping.values()
        ):
            raise Error("Do not map narration to transaction fields.")
    for key in REQUIRED:
        if aliases[key] and mapping[key] not in aliases[key]:
            raise Error(
                "Selected columns conflict with recognised transaction headings."
            )
    for key in ("currency", "running_balance"):
        if aliases[key] and aliases[key] != [mapping.get(key)]:
            raise Error(
                "Map the statement currency and balance columns when present. Resolve ambiguous headings first."
            )
    if (
        "voucher_refs" in mapping
        and mapping["voucher_refs"] not in aliases["voucher_refs"]
    ):
        raise Error("Only explicit voucher headings can supply voucher numbers.")
    reversal = aliases["reversal_of"]
    # Preserve prior normalization and review fingerprints for unused blank
    # columns. A single nonblank value requires the verified explicit mapping.
    if "reversal_of" not in mapping and not any(
        row[i] for i in reversal for row in rows
    ):
        reversal = []
    if (reversal or "reversal_of" in mapping) and (
        len(reversal) != 1 or reversal[0] != mapping.get("reversal_of")
    ):
        raise Error(
            "Map the explicit Reversal Of heading to its original transaction ID column. Resolve duplicate reversal headings first."
        )
    balances = options["balances"]
    extended = "running_balance" in mapping
    if (
        not isinstance(balances, dict)
        or set(balances) != (set(bank.CONTROL_FIELDS) if extended else set())
        or any(
            not isinstance(v, str) or not v or len(v) > 40 or not v.isprintable()
            for v in balances.values()
        )
    ):
        raise Error(
            "Supply all four opening and closing balances only for files with running balances."
        )
    controls = (
        [_amount(balances[k], 2, signed=True) for k in bank.CONTROL_FIELDS]
        if extended
        else []
    )
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\n")
    header = bank.BALANCE_HEADER if extended else bank.HEADER
    writer.writerow([*header, "reversal_of"] if reversal else header)
    for n, row in enumerate(rows, 2):
        values = {k: row[i] for k, i in mapping.items()}
        if values.get("currency", "INR") != "INR":
            raise Error(f"Expected INR on CSV row {n}.")
        refs = values.get("voucher_refs", "")
        if not refs.isascii():
            raise Error(f"Check voucher references on CSV row {n}.")
        fields = [
            values["transaction_id"],
            _day(values["date"], fmt, n),
            ledger,
            "INR",
            _amount(values["debit"], n),
            _amount(values["credit"], n),
            refs,
        ]
        if extended:
            fields.extend(
                [
                    _amount(values["running_balance"], n, signed=True),
                    *(controls if n == 2 else [""] * 4),
                ]
            )
        if reversal:
            fields.append(values["reversal_of"])
        writer.writerow(fields)
        if out.tell() > bank.MAX_BYTES:
            raise Error("Mapped CSV exceeds 2 MiB. Use a smaller statement.")
    data = out.getvalue().encode()
    return data, {
        "version": VERSION,
        "date_format": fmt,
        "columns": {
            key: {"index": idx + 1, "heading": names[idx]}
            for key, idx in sorted(mapping.items())
        },
        "ignored_columns": len(names) - len(mapping),
        "mapping_sha256": hashlib.sha256(encode_options(options)).hexdigest(),
        "normalized_sha256": hashlib.sha256(data).hexdigest(),
    }
