"""Offline Indian tax reference. Train a multinomial Naive Bayes topic model
on original examples only. Answers and citations are reviewed independently.
"""

import math
import re
from collections import Counter
from dataclasses import dataclass

ROOT = "https://tutorial.gst.gov.in/"
TWO = ROOT + "downloads/news/updated%20advisory_gstr_2b_12_10_2021.pdf#page=2"
IMS = ROOT + "downloads/news/final_faqs_on_ims_22_09_2024.pdf#page=6"
ONE = ROOT + "userguide/returns/GSTR_1.htm"
THREE = ROOT + "userguide/returns/GSTR3B.htm"
CHECKED = "2026-12-27"


@dataclass(frozen=True)
class Topic:
    title: str
    form: str
    scope: str
    answer: str
    source: str
    url: str
    examples: tuple[str, ...]


AIS = "https://www.incometax.gov.in/iec/foportal/sites/default/files/2022-07/Click%20Here_1.pdf#page=1"
TOPICS = {
    "books": Topic(
        "Reconcile GSTR-2B with books",
        "2b",
        r"reconcil|match|mismatch|compare|books|purchase register|missing invoice",
        "Compare the statement with your books. Check supplier GSTIN, invoice number, date and tax amounts. Investigate differences against the invoice and supplier records. A match alone does not establish ITC eligibility.",
        "GST Portal · GSTR-2B advisory (2021), Q7–8",
        TWO,
        (
            "How to reconcile 2B with books",
            "Compare purchase register and GSTR2B",
            "GSTR-2B invoice mismatch",
            "Missing invoice in 2B",
            "Match books against 2B",
        ),
    ),
    "duplicate": Topic(
        "Duplicate input tax credit",
        "2b|itc|credit",
        r"duplicate|twice|double|claimed again|repeat",
        "Do not take credit twice for one document. Check the earlier period’s claim history and any reversals before acting. A repeated row is a review flag. It does not prove a second claim.",
        "GST Portal · GSTR-2B advisory (2021), Q8",
        TWO,
        (
            "Duplicate ITC claim",
            "Can I take credit twice",
            "GSTR-2B repeated invoice",
            "Double input tax credit",
            "Repeated invoice in 2B duplicate",
            "Duplicate invoice in GSTR2B",
            "ITC already claimed again",
        ),
    ),
    "imports": Topic(
        "Imported services and reverse charge",
        "2b",
        r"import.*service|service.*import",
        "The advisory excludes reverse-charge credit on imported services from GSTR-2B. Review the underlying service invoice and reverse-charge records separately. This guidance does not cover imported goods.",
        "GST Portal · GSTR-2B advisory (2021), imported services",
        TWO,
        (
            "Import of services absent from GSTR2B",
            "Imported services reverse charge 2B",
            "Service imports GSTR-2B",
            "RCM on import of services in 2B",
            "Overseas imported service in 2B",
        ),
    ),
    "ims": Topic(
        "Recompute after IMS changes",
        "ims|invoice management system",
        r"recomput|re comput|regenerat|after draft|changed action",
        "If the recipient changes an IMS action after the draft GSTR-2B is generated, the portal FAQ requires recomputation. Compare the refreshed statement with your working papers before review.",
        "GST Portal · IMS FAQ (September 2024), Q30",
        IMS,
        (
            "IMS change after draft 2B",
            "Recompute GSTR2B after IMS action",
            "IMS regenerate statement",
            "Changed action in invoice management system",
            "When to recompute IMS draft",
        ),
    ),
    "amend": Topic(
        "Correct an outward supply using GSTR-1A",
        "1a",
        r"correct|amend|missed|optional|mandatory|how often|how many|when|what|twice|once|omitted",
        "GSTR-1A is optional and can be filed once for a period to correct or add records. It opens after the later of GSTR-1 filing and its due date. Use it before filing GSTR-3B for that period.",
        "GST Portal · Form GSTR-1A FAQ, Q1",
        ONE,
        (
            "What is GSTR1A",
            "When to file GSTR-1A",
            "Correct missed invoice in GSTR 1A",
            "GSTR 1A optional amendment",
            "How many times can I file GSTR1A",
        ),
    ),
    "revise": Topic(
        "Filed GSTR-3B corrections",
        "3b",
        r"revis|amend|correct|mistake|already filed|after filing",
        "A filed GSTR-3B cannot be revised. The portal describes adjustments in a later return where applicable. Record the error and have a CA check the permitted route and time limits for the relevant period.",
        "GST Portal · GSTR-3B FAQ, revision after filing",
        THREE,
        (
            "Revise filed GSTR3B",
            "GSTR 3B mistake after filing",
            "Can we amend GSTR-3B",
            "Correction to already filed 3B",
            "Revision of 3B return",
        ),
    ),
    "ais": Topic(
        "AIS feedback",
        "ais|annual information statement",
        r"feedback|reported|modified|disagree|wrong|correct",
        "Compare the reported transaction with your records. For an active item, choose its feedback option, provide the relevant explanation and submit. Keep the acknowledgement. Review the reported and modified values separately.",
        "Income Tax Department · AIS FAQ (2022), Q1 and Q9",
        AIS,
        (
            "How to submit AIS feedback",
            "Wrong transaction in AIS",
            "AIS reported and modified value",
            "Disagree with annual information statement",
            "Correct wrong AIS information",
        ),
    ),
    "history": Topic(
        "AIS activity history",
        "ais",
        r"history|activity|track",
        "Open Activity History on the AIS home page. Use the activity ID, date and description to locate a prior action. The activity entry alone does not establish that a correction was accepted.",
        "Income Tax Department · AIS FAQ (2022), activity history",
        AIS,
        (
            "Track AIS activity",
            "Where is AIS history",
            "AIS activity ID",
            "Check history in AIS",
            "AIS previous activity",
        ),
    ),
    "tis": Topic(
        "Taxpayer Information Summary",
        "tis|taxpayer information summary",
        r"what|summary|processed|derived|meaning|prefill",
        "TIS groups information by category. Processed values reflect deduplication rules. Derived values also account for taxpayer feedback and may support prefilling. Check the figures against underlying records.",
        "Income Tax Department · AIS FAQ (2022), Q7",
        AIS,
        (
            "What is TIS",
            "TIS processed value",
            "Derived value in TIS",
            "Taxpayer information summary meaning",
            "TIS prefill details",
        ),
    ),
    "inward": Topic(
        "GSTR-2A inward supplies",
        "2a",
        r"edit|read|change|amend|view|what|modify",
        "GSTR-2A is a read-only view of inward supplies. Use it to inspect entries. A recipient cannot edit a row in that form. Check the source record when something differs.",
        "GST Portal · View of inward supplies",
        ROOT + "userguide/returns/View_of_Inward_Supplies_Returns_1.htm",
        (
            "Can I edit GSTR2A",
            "GSTR-2A read only",
            "What is GSTR 2A",
            "Modify inward supplies in 2A",
            "Change entry in 2A",
        ),
    ),
    "pmt": Topic(
        "Find a filed PMT-09",
        r"pmt *0?9",
        r"download|search|view|find|locate|track",
        "Open Services → Ledgers → Electronic Cash Ledger → View Filed GST PMT-09. Search by ARN or date and select the relevant transfer record.",
        "GST Portal · PMT-09 FAQ",
        ROOT + "userguide/ledgers/faq_pmt09.htm",
        (
            "Find PMT 09",
            "View filed PMT09",
            "Search PMT-09 by ARN",
            "Download PMT09 record",
            "Locate PMT 09 by date",
        ),
    ),
    "annual": Topic(
        "GSTR-9C reconciliation utility",
        r"(?:gstr *)?9 *c",
        r"what|utility|offline|excel|purpose|reconciliation",
        "The portal provides an Excel utility for preparing the GSTR-9C reconciliation statement alongside the GSTR-9 annual return. Confirm the relevant financial year's filing requirements before using it.",
        "GST Portal · GSTR-9C offline utility FAQ",
        ROOT + "downloads/gstr9cofflineutilitynew.pdf#page=15",
        (
            "What is GSTR9C",
            "GSTR-9C offline utility",
            "Purpose of GSTR 9C",
            "9C Excel reconciliation",
            "GSTR9C reconciliation statement",
        ),
    ),
}


def normalize(text):
    text = re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()
    return re.sub(r"\b(?:gstr *)?([123]) *([ab])\b", r"\1\2", text)


def features(text):
    return [
        word
        for word in normalize(text).split()
        if word
        not in [
            "a",
            "is",
            "the",
            "how",
            "can",
            "i",
            "we",
            "in",
            "on",
            "to",
            "it",
            "for",
            "do",
            "of",
            "what",
            "with",
        ]
    ]


COUNTS = {
    key: Counter(word for example in topic.examples for word in features(example))
    for key, topic in TOPICS.items()
}
VOCAB = set().union(*COUNTS.values())


def classify(question):
    tokens = [word for word in features(question) if word in VOCAB]
    scores = {
        key: sum(
            math.log((counts[word] + 1) / (counts.total() + len(VOCAB)))
            for word in tokens
        )
        for key, counts in COUNTS.items()
    }
    return max(scores, key=scores.get) if tokens else None


def answer(question):
    q = normalize(question)
    fallback = {
        "topic": None,
        "answer": "No reviewed answer for this question. Try one tax topic at a time or refer the matter to a CA.",
        "sources": [],
    }
    if re.search(
        r"\b(rates?|penalt(?:y|ies)|interest|deadlines?|eligible|eligibility|refunds?|notifications?|sections?|gstin|amount|today|latest|fy|fees?|thresholds?|turnover|limits?|slabs?|compulsory|applicability|exemptions?|20\d\d)\b|due date",
        q,
    ):
        return fallback
    forms = set(re.findall(r"\b(?:[123][ab]|(?:gstr *)?9 *c|ais|tis|pmt *0?9)\b", q))
    if len(forms) > 1:
        return fallback
    candidates = [
        k
        for k, t in TOPICS.items()
        if re.search(r"\b(?:" + t.form + r")\b", q)
        and re.search(r"\b(?:" + t.scope + r")", q)
    ]
    key = classify(q)
    if candidates != [key]:
        return fallback
    topic = TOPICS[key]
    return {
        "topic": key,
        "title": topic.title,
        "answer": topic.answer,
        "sources": [{"label": topic.source, "url": topic.url, "checked": CHECKED}],
    }
