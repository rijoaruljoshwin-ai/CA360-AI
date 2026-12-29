"""Read-only Day Book reconstruction. Internal balances are debit-positive paise."""
import csv
from collections import Counter, defaultdict
from io import StringIO
import re
import unicodedata

from app.accounting import tally
from app.accounting.financial_intelligence import money

VERSION = 1
MAX_BYTES = 2 * 1024 * 1024
MAX_ACCOUNTS = 10000
COLUMNS = ("client_id", "document_id", "period", "ledger", "account_class",
           "opening_dr", "opening_cr", "closing_dr", "closing_cr")
CLASSES = ("asset", "liability", "equity", "income", "expense")


class BalanceError(ValueError):
    """Fixed diagnostics only. Never echo CSV values."""


def _require(condition, message="Voucher controls failed. Recheck the Day Book."):
    if not condition:
        raise BalanceError(message)


def _sides(amount):
    return {"dr": money(max(amount, 0)), "cr": money(max(-amount, 0))}


def _balance(pair):
    _require(all(re.fullmatch(r"[0-9]{1,22}(?:\.[0-9]{1,2})?", x) for x in pair),
             "Enter non-negative INR values with up to two decimal places. Use 0 for the unused side.")
    amounts = []
    for raw in pair:
        whole, _, fraction = raw.partition(".")
        amounts.append(int(whole) * 100 + int(fraction.ljust(2, "0")))
    dr, cr = amounts
    _require(not (dr and cr), "Enter only one non-zero side per ledger balance.")
    return dr - cr


def _controls(raw, report):
    _require(0 < len(raw) <= MAX_BYTES, "Choose a non-empty CSV up to 2 MiB.")
    result, declared = {}, {}
    scope = [report[key] for key in COLUMNS[:3]]
    try:
        reader = csv.reader(StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        _require(next(reader, []) == list(COLUMNS), "Use the original trial balance header.")
        for index, row in enumerate(reader, 2):
            _require(len(row) == len(COLUMNS) and row[:3] == scope,
                     "Check the column count, client, Day Book and period on every row.")
            name, kind = row[3:5]
            if kind == "statement":
                _require(name in CLASSES and name not in declared and _balance(row[5:7]) == 0,
                         "Use each statement class once with zero opening columns.")
                declared[name] = _balance(row[7:9])
                continue
            _require(len(result) < MAX_ACCOUNTS, "Use at most 10,000 ledger rows.")
            _require(0 < len(name) <= 256 and name.strip() == name and name.isprintable()
                     and name not in result, "Check ledger names and duplicate rows.")
            _require(kind in CLASSES, "Classify every ledger as asset, liability, equity, income or expense.")
            result[name] = (kind, _balance(row[5:7]), _balance(row[7:9]), index)
    except (UnicodeError, csv.Error) as exc:
        raise BalanceError("Use a valid UTF-8 trial balance CSV.") from exc
    _require(result, "Supply at least one ledger row.")
    _require(not declared or set(declared) == set(CLASSES), "Supply all five statement totals or omit all five.")
    return result, declared


def _movements(report):
    """Recheck each voucher independently before summing matching ledger names."""
    ledger = defaultdict(Counter)
    evidence = defaultdict(list)
    counts = Counter()
    for position, row in enumerate(report["rows"], 1):
        status = row["status"]
        _require(row["position"] == position and status in {"included", "excluded", "review"})
        counts[status] += 1
        if status != "included":
            continue
        totals = Counter()
        for index, line in enumerate(row["lines"], 1):
            name, side = line["ledger"], line["side"]
            value = tally._paise(line["amount"])
            _require(name and value is not None and side in ("Debit", "Credit")
                     and (not value or (value < 0) == (side == "Debit")))
            amount = abs(value)
            totals[side] += amount
            ledger[name][side] += amount
            evidence[name].append({"voucher": position, "line": index})
        _require(totals["Debit"] == totals["Credit"] > 0 and not row["issues"]
                 and row["debit"] == row["credit"] == money(totals["Debit"]))
    _require(counts == Counter(report["counts"]))
    return ledger, evidence


def movements(report):
    ledger, evidence = _movements(report)
    rows = []
    debit = credit = 0
    for name, entry in sorted(ledger.items()):
        dr, cr = entry["Debit"], entry["Credit"]
        debit += dr
        credit += cr
        rows.append(dict(ledger=name, debit=money(dr), credit=money(cr),
                         movement=_sides(dr-cr), evidence=evidence[name]))
    _require(debit == credit)
    return dict(debit=money(debit), credit=money(credit), rows=rows)


def _totals(balances):
    dr = sum(max(n, 0) for n in balances)
    cr = sum(max(-n, 0) for n in balances)
    return dict(debit=money(dr), credit=money(cr), gap=money(dr-cr))


def _statement(totals):
    # Income and contra balances can be negative. Do not convert them to magnitudes.
    result = -totals["income"] - totals["expense"]
    gap = totals["asset"] + totals["liability"] + totals["equity"] - result
    return dict(assets=money(totals["asset"]), liabilities=money(-totals["liability"]),
                equity=money(-totals["equity"]), income=money(-totals["income"]),
                expense=money(totals["expense"]), result=money(result), equation_gap=money(gap))


def compare(report, raw):
    controls, declared = _controls(raw, report)
    postings, _ = _movements(report)
    _require(postings.keys() <= controls.keys(), "Include every posted ledger using its exact Day Book name.")
    aliases = {" ".join(unicodedata.normalize("NFKC", name).casefold().split()) for name in controls}
    _require(len(aliases) == len(controls), "Resolve ambiguous ledger names before comparison.")
    rows, differences = [], 0
    balances = {key: [] for key in ("opening", "reconstructed", "reported")}
    classes = {key: Counter() for key in balances}
    for name, (kind, opening, reported, index) in sorted(controls.items()):
        entry = postings.get(name, {})
        dr, cr = entry.get("Debit", 0), entry.get("Credit", 0)
        closing = opening + dr - cr
        for key, value in (("opening", opening), ("reconstructed", closing), ("reported", reported)):
            balances[key].append(value)
            classes[key][kind] += value
        differences += closing != reported
        rows.append(dict(ledger=name, account_class=kind, control_row=index, opening=_sides(opening),
                         debit=money(dr), credit=money(cr), reconstructed=_sides(closing),
                         reported=_sides(reported), gap=money(closing-reported)))
    checks = {k: _totals(values) for k, values in balances.items()}
    _require(checks["opening"]["gap"] == checks["reconstructed"]["gap"])
    incomplete = bool(report["counts"]["review"] or not report["counts"]["included"])
    statements = None
    if not incomplete and not sum(balances["opening"]):
        statements = {k: _statement(v) for k, v in classes.items()}
        statements["period_result"] = money(sum(classes["opening"][k] - classes["reconstructed"][k]
                                                for k in ("income", "expense")))
        _require(statements["reconstructed"]["equation_gap"] == "0.00")
    statement_check = "unavailable" if declared else "not_supplied"
    if statements and declared:
        statements["declared"] = _statement(declared)
        statements["class_gaps"] = {
            k: money(classes["reconstructed"][k] - declared[k]) for k in CLASSES
        }
        statement_check = "agrees" if all(g == "0.00" for g in statements["class_gaps"].values()) else "difference"
    status = "agrees"
    if differences or not statements or statement_check == "difference":
        status = "difference"
    if incomplete:
        status = "incomplete"
    return dict(version=VERSION, status=status, counts=report["counts"], differences=differences,
                rows=rows, totals=checks, statements=statements, statement_check=statement_check)
