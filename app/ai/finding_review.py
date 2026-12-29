"""Local rendering boundary for GST review. Providers may select findings, never author facts."""
from decimal import Decimal, InvalidOperation, localcontext
import re

from fastapi import HTTPException

# The voice workflow accepts INV-002 and INV002. Punctuation inside a
# reference is significant. Never match INV-002 to INV-002/1 or INV-002-A.
TOKEN = re.compile(r"(?<![\w/-])(?:INV|ADV)(?:[-_/][\w]+|[0-9]+)(?:[./-][\w]+)*(?![\w/-])", re.I)


def invoice_scope(question, evidence):
    """None means no named invoice. Empty means unknown or ambiguous."""
    requested = {m.group().casefold() for m in TOKEN.finditer(question)}
    if not requested:
        return None
    rows = [e for e in evidence if (e.get("invoice_id") or "").casefold() in requested]
    if len(rows) != len(requested) or len({e["invoice_id"].casefold() for e in rows}) != len(rows):
        return []
    return rows


def select(evidence, refs, *, complete):
    allowed = {e["finding_id"] for e in evidence}
    if (not isinstance(refs, list) or len(refs) > len(evidence)
            or any(not isinstance(r, str) or r not in allowed for r in refs)
            or len(set(refs)) != len(refs) or len(allowed) != len(evidence)
            or (complete and (not refs or len(refs) != len(allowed)))):
        raise HTTPException(502, "Incomplete or invalid evidence references.")
    return [e for e in evidence if e["finding_id"] in refs]


def _amount(value):
    if value is None:
        return None
    raw = str(value)
    if not re.fullmatch(r"-?[0-9]{1,20}(?:\.[0-9]{1,2})?", raw):
        raise ValueError
    return Decimal(raw)


def render(rows, *, draft=False):
    lines = ["Dear Team, please verify these records." if draft else "Selected GST findings for CA review"]
    for row in rows:
        invoice = row.get("invoice_id") or ""
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,79}", invoice):
            invoice = "Selected record"
        try:
            books = _amount(row.get("books_value"))
            portal = _amount(row.get("gstr2b_value"))
            status = row.get("status")
            if status == "VALUE_MISMATCH" and books is not None and portal is not None and books != portal:
                with localcontext() as ctx:
                    ctx.prec = 32
                    gap = abs(books-portal)
                detail = (f"Books INR {books:.2f}, GSTR-2B INR {portal:.2f}, absolute difference INR {gap:.2f}. "
                          "Please compare with the original invoice.")
            elif status == "MISSING_IN_2B" and books is not None and portal is None:
                detail = f"Books INR {books:.2f}. Absent from the supplied GSTR-2B. Please check the filing period."
            elif status == "MISSING_IN_BOOKS" and portal is not None and books is None:
                detail = f"GSTR-2B INR {portal:.2f}. Absent from the supplied register. Please check the source entry."
            else:
                detail = "Check the original records manually. No amount inferred."
        except (ValueError, InvalidOperation):
            detail = "Amount unavailable. Verify the original records."
        lines.append(f"{invoice} — {detail}")
    if draft:
        lines.append("Draft pending CA review. No message sent.")
    return "\n".join(lines)
