"""Offline, extractive regulatory retrieval over versioned official-source paraphrases.

No remote model, automatic ingestion, client content, or invented legal conclusion.
"""
import math
import re
from collections import Counter
from decimal import Decimal

from app.ai.regulatory_transitions import references
from app.ai.gst_reference import TOPICS, answer, normalize

_STOP = set("""a an and are as at be by can could do does for from had has have how i in
is it me my of on or our please should that the their this to want was were what
when where which who will with would you your need tell see find check view
show help explain purpose meaning details information official portal india
indian tax accounting""".split())

# Deliberately avoid receiving identifying data or URLs in a public-reference query.
_PRIVATE = re.compile(
    r"\b(?:[A-Z]{5}\d{4}[A-Z]|[A-Z]{4}\d{5}[A-Z]|\d{2}[A-Z]{5}\d{4}[A-Z][A-Z0-9]{3}|"
    r"\d{8,}|\d{4}[ -]\d{4}[ -]\d{4})\b|@|https?://|"
    r"\b(?:password|passcode|otp|secret|api[ -]?key|bearer)\b",
    re.I,
)


def tokens(text):
    # A few predictable morphological variants; keep numeric forms and standard IDs.
    words = normalize(text).split()
    return [
        {"invoices": "invoice", "returns": "return", "payments": "payment",
         "notices": "notice", "standards": "standard", "downloads": "download",
         "exports": "export", "files": "file", "ledgers": "ledger",
         "reconciling": "reconcile", "reconciliation": "reconcile",
         "receipts": "receipt", "mismatches": "mismatch"}.get(w, w)
        for w in words if w not in _STOP
    ]


# Index the actual answer passages, titles and example wording, not arbitrary web pages.
_DOCS = {
    key: Counter(tokens((t.title + " ") * 2 + t.answer + " " + " ".join(t.examples)))
    for key, t in TOPICS.items()
}
_DF = Counter(word for doc in _DOCS.values() for word in doc)
_AVG = sum(doc.total() for doc in _DOCS.values()) / len(_DOCS)
_CATEGORIES = frozenset(t.category for t in TOPICS.values())


def valid_period(period):
    if period is None or period == "":
        return True
    return (isinstance(period, str) and re.fullmatch(r"20\d{2}-\d{2}", period)
            is not None and (int(period[:4]) + 1) % 100 == int(period[-2:]))


def evidence(key):
    t = TOPICS[key]
    return {"topic":key, "title":t.title, "category":t.category,
            "passage":t.answer, "effective_note":t.effective_note,
            "source":{"label":t.source,"url":t.url,"checked":t.checked,
                      "kind":t.source_kind}}


def rank(question, category=None):
    """BM25 ranking; a weak overlap is a lead only, never an answer."""
    query = set(tokens(question))
    results = []
    for key, doc in _DOCS.items():
        if category and TOPICS[key].category != category:
            continue
        overlap = query.intersection(doc)
        if len(overlap) < 2:
            continue
        score = sum(
            math.log(1 + (len(_DOCS) - _DF[w] + 0.5) / (_DF[w] + 0.5))
            * doc[w] * 2.2 / (doc[w] + 1.2 * (0.25 + 0.75 * doc.total() / _AVG))
            for w in sorted(overlap)
        )
        results.append((score, key))
    return [key for _, key in sorted(results, key=lambda item:(-item[0],item[1]))[:3]]


def research(question, period=None, category=None):
    if not isinstance(question, str) or not 1 <= len(question.strip()) <= 300:
        raise ValueError("Enter a question of up to 300 characters.")
    if not valid_period(period):
        raise ValueError("Use a consecutive financial year, for example 2026-27.")
    if category is not None and (not isinstance(category, str) or category not in _CATEGORIES):
        raise ValueError("Unknown research category.")
    base = {"mode":"unanswered", "answer":None, "period":period or None,
            "evidence":[], "note":"No sufficiently relevant reviewed passage. Consult an official source or a CA."}
    if _PRIVATE.search(question):
        return {**base, "mode":"private_input",
                "note":"Remove identifiers, links, credentials and contact details before searching."}
    words = set(tokens(question))
    topics = []
    if "ims" in words and "credit" in words and words.intersection({"note", "notes"}):
        topics.append("ims_credit_note")
    if "tds" in words and words.intersection({"contractor", "contractors"}):
        topics.append("contractor_tds")
    if topics:
        leads = [e for topic in topics for e in references(topic)
                 if not category or e["category"] == category]
        if not leads:
            return base
        return {**base, "mode":"research_only", "evidence":leads,
                "note":"Historical guidance differs by period. Use the transition check with explicit dates for the applicable reference."}
    # Never pass arbitrary source text or this question to any external model.
    keys = rank(question, category)
    direct = answer(question)
    key = direct["topic"]
    if key and (not category or TOPICS[key].category == category):
        # The former explicit intent gate is stronger than lexical similarity alone.
        keys = [key] + [k for k in keys if k != key]
        keys = keys[:3]
    if not keys:
        return base
    passages = [evidence(k) for k in keys]
    if period:
        return {**base,"mode":"research_only","evidence":passages,
                "note":"The index does not establish legal applicability to the selected financial year. These are research leads; verify the governing legislation, amendments and effective dates with a CA."}
    if key and keys[0] == key:
        return {**base,"mode":"grounded","answer":direct["answer"],
                "evidence":passages[:1],
                "note":"General procedural reference, not a period-specific or client-specific professional conclusion."}
    return {**base,"mode":"research_only","evidence":passages,
            "note":"Related source passages only; the requested conclusion is outside reviewed coverage. Confirm applicability with a CA."}


# Public synthetic practice cases. Values are deliberately small, exact decimals.
_CASES = (
    ("gst_variance","Purchase register vs GSTR-2B","books","Purchase register","GSTR-2B",
     (("DEMO-A","10000.00","10000.00"),("DEMO-B","8000.00","7500.00"),("DEMO-C","5000.00",None)),
     "Identify value differences and missing documents; check invoices and supplier records. Do not infer ITC eligibility."),
    ("gst_duplicate","Repeated purchase invoice","duplicate","Purchase register","GSTR-2B",
     (("DEMO-D","2400.00","2400.00"),("DEMO-D","2400.00",None)),
     "Repeated rows require review of originals and prior-period claims, not automatic reversal."),
    ("sales_einvoice","Sales register vs e-invoice export","einvoice_export","Sales register","GSTR-1 e-invoice export",
     (("DEMO-E","12500.00","12500.00"),("DEMO-F","6800.00",None)),
     "Investigate the missing export entry and verify the source invoice before concluding that a return is incomplete."),
    ("tds_credit","TDS certificate vs tax-credit record","form26as","Certificate","Tax-credit record",
     (("DEMO-G","3200.00","2800.00"),("DEMO-H","1500.00","1500.00")),
     "Check the deduction certificate and record for the same period; contact the deductor for unresolved differences."),
    ("tds_challan","TDS payment register vs CSI record","csi_export","Payment register","CSI file",
     (("DEMO-I","2500.00","2500.00"),("DEMO-J","2200.00","2000.00")),
     "Check challan identity, period and payment evidence before marking a payment reconciled."),
    ("tax_payment","Income tax bank payment vs portal receipt","tax_payment_history","Bank payment","Portal receipt",
     (("DEMO-K","1000.50","1000.50"),("DEMO-L","755.25",None)),
     "Investigate a missing receipt against payment history and bank evidence; do not initiate another payment automatically."),
)


def scenarios():
    output = []
    for id_, title, topic, left, right, data, action in _CASES:
        counts = Counter(row[0] for row in data)
        rows = []
        for ref, a, b in data:
            delta = None if b is None or counts[ref] > 1 else Decimal(a) - Decimal(b)
            status = ("duplicate" if counts[ref] > 1 else "missing" if b is None
                      else "matched" if delta == 0 else "mismatch")
            rows.append({"ref":ref,"left":a,"right":b,
                         "difference":None if delta is None else format(delta,".2f"),
                         "status":status})
        output.append({"id":id_,"title":title,"left_label":left,"right_label":right,
                       "rows":rows,"review_action":action,"source":evidence(topic)["source"],
                       "synthetic":True})
    return output
