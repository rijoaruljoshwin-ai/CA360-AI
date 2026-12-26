"""Offline Indian GST reference. Train a multinomial Naive Bayes topic model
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
}


def normalize(text):
    text = re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()
    return re.sub(r"\b(?:gstr *)?([123]) *([ab])\b", r"\1\2", text)


def features(text):
    return [
        word
        for word in normalize(text).split()
        if word not in ["a", "is", "the", "how", "can", "i", "we", "in", "on", "to", "it", "for", "do", "of", "what", "with"]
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
        "answer": "No reviewed answer for this question. Try one GST topic at a time or refer the matter to a CA.",
        "sources": [],
    }
    if re.search(
        r"\b(rate|rates|penalty|interest|deadline|eligible|eligibility|refund|notification|section|gstin|amount|today|latest|fy|20\d\d)\b|due date",
        q,
    ):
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
