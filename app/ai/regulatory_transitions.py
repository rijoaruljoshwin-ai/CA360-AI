"""Bounded historical research aids. Inputs are explicit, never inferred from invoices."""
from dataclasses import dataclass
from datetime import date
import re


@dataclass(frozen=True)
class Reference:
    title: str
    category: str
    passage: str
    label: str
    url: str

    def evidence(self, start, end):
        return {
            "title": self.title, "category": self.category, "passage": self.passage,
            "effective_note": f"Research coverage {start} through {end} inclusive.",
            "source": {"label": self.label, "url": self.url, "kind": "Official FAQ",
                       "checked": "2026-12-29"},
        }


_TDS = "https://www.incometax.gov.in/iec/foportal/help/all-topics/e-filing-services/tds-compliance"
_GST = "https://tutorial.gst.gov.in/downloads/news/"
# Application coverage limits are deliberately narrower than the underlying rules.
_WINDOWS = {
    "contractor_tds": (
        ("2025-04-01", "2026-03-31", Reference(
            "Contractor TDS · earlier event before the transition", "Income tax",
            "The earlier credit or payment falls under the Income-tax Act, 1961 for this transition.",
            "Income Tax Department · TDS compliance FAQs 1–5", _TDS)),
        ("2026-04-01", "2026-12-29", Reference(
            "Contractor TDS · earlier event from 1 April 2026", "Income tax",
            "The earlier credit or payment falls under the Income-tax Act, 2025 for this transition.",
            "Income Tax Department · TDS compliance FAQs 1–5", _TDS)),
    ),
    "ims_credit_note": (
        ("2024-11", "2025-09", Reference(
            "IMS · original credit note before the change", "GST",
            "The earlier IMS guidance excluded original credit notes from Pending.",
            "GST Portal · October 2024 IMS FAQ 10, page 2",
            _GST + "additional_faqs_ims_17_10_2024.pdf#page=2")),
        ("2025-10", "2026-11", Reference(
            "IMS · original credit note from October 2025", "GST",
            "Pending became an option for original credit notes prospectively from the October 2025 tax period.",
            "GST Portal · October 2025 IMS FAQs 1–4, pages 1–2",
            _GST + "creative_faq_on_gstr9_for_24_25_dt_15_oct_25_v6_final.pdf#page=2")),
    ),
}


def _day(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise ValueError("Provide valid dates in YYYY-MM-DD format.")


def references(topic):
    return [dict(topic=topic, **ref.evidence(start, end)) for start, end, ref in _WINDOWS[topic]]


def check_transition(payload):
    topic = payload["transition"]
    fields = set(payload) - {"transition", "period"}
    if topic == "contractor_tds" and fields == {"credit_date", "payment_date"}:
        credit, payment = _day(payload["credit_date"]), _day(payload["payment_date"])
        event = min(credit, payment)
        key = event.isoformat()
        basis = "Earlier of credit and payment"
        note = ("Only for contractor payments subject to the earlier-event rule. "
                "Confirm classification, thresholds, rates and amendments separately with a CA.")
    elif topic == "ims_credit_note" and fields == {"gstr2b_period"}:
        key = payload["gstr2b_period"]
        if not isinstance(key, str) or not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", key):
            raise ValueError("Provide the applicable monthly GSTR-2B period in YYYY-MM format.")
        event = _day(key + "-01")
        basis = "Applicable monthly GSTR-2B period"
        note = ("Original credit notes only. Use the applicable GSTR-2B period, independent of issue month. "
                "Check later guidance and the live portal with a CA. No deadline, current action or ITC is determined.")
    else:
        raise ValueError("Choose one supported transition and supply only its required dates.")
    year = event.year - (event.month < 4)
    fy = f"{year:04d}-{(year + 1) % 100:02d}"
    if payload.get("period") not in (None, "", fy):
        raise ValueError("Financial year must match the controlling event or tax period.")
    result = dict(mode="unanswered", answer=None, evidence=[], period=fy, basis=basis, event=key)
    matches = [i for i, (start, end, _) in enumerate(_WINDOWS[topic]) if start <= key <= end]
    if len(matches) != 1:
        return dict(result, note="No unique reviewed period covers this input. Verify official guidance with a CA.")
    evidence = references(topic)
    index = matches[0]
    # Present the change alongside the selected reference, including for historical queries.
    for i, entry in enumerate(evidence):
        entry["selected"] = i == index
    return dict(result, mode="transition", answer=evidence[index]["passage"], note=note,
                evidence=sorted(evidence, key=lambda e: not e["selected"]))
