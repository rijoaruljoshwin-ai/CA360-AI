"""Public notice index only. Never send questions, credentials or business records."""

import html
import json
import re
import time
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock

import httpx

URL = "https://www.incometax.gov.in/iec/foportal/latest-news"
SNAPSHOT = Path(__file__).with_name("tax_snapshot.json")
LABELS = {
    "167/2026": "Foreign companies and data centres · Forms 173C and 173D",
    "165/2026": "Rescission of S.O. 96(E)",
    "166/2026": "Correction to Form 180A",
    "163/2026": "National Small Savings Fund information sharing",
    "162/2026": "Non-resident status verification · Rule 75",
    "161/2026": "Double taxation relief · Forms 41 and 41A",
    "156/2026": "Non-resident reporting · Form 173B",
    "155/2026": "New Development Bank · Form 180A",
    "153/2026": "Transfer pricing · AY 2026–27",
    "141/2026": "IFSC aircraft leasing · Dividend withholding",
}


def parse(page):
    rows = []
    for chunk in page.split('class="views-row"')[1:31]:
        date = re.search(r'class="up-date">\s*([0-9]{1,2}-[A-Za-z]{3}-[0-9]{4})', chunk)
        body = re.search(r'class="d-flex gry-ft">(.*?)</div>', chunk, re.DOTALL)
        if not date or not body:
            continue
        posted = datetime.strptime(date[1], "%d-%b-%Y").date().isoformat()
        text = " ".join(html.unescape(re.sub("<[^>]*>", " ", body[1])).split())
        refs = re.findall(
            r"Notification\s+No\.?\s*(\d{1,4}/20\d\d)\b", text, re.IGNORECASE
        )
        if not refs:
            continue
        # A corrigendum often also names the earlier notification.
        # Only accept an ambiguous row if one official PDF identifies it.
        identifiers = set(refs)
        if len(identifiers) > 1:
            linked = re.findall(
                r'href="https?://(?:www|wwwnew)\.incometax\.gov\.in/iec/foportal/sites/default/files/'
                r'[0-9]{4}-[0-9]{2}/notification-no-(\d{1,4})-(20\d\d)\.pdf#*"',
                body[1],
                re.IGNORECASE,
            )
            identifiers &= {f"{number}/{year}" for number, year in linked}
            if len(identifiers) != 1:
                continue
        ref = identifiers.pop()
        if any(item["ref"] == ref for item in rows):
            continue
        terms = re.findall(
            r"\b(?:Form|Rule|Section)\s+(?:No\.?\s*)?\d{1,4}[A-Z]?\b",
            text,
            re.IGNORECASE,
        )
        label = (
            LABELS.get(ref)
            or " · ".join(dict.fromkeys(terms[:3]))
            or "CBDT notification"
        )
        rows.append({"posted": posted, "ref": ref, "label": label})
    if not rows:
        raise ValueError("No recognised notifications")
    return sorted(rows, key=lambda row: row["posted"], reverse=True)


def fetch():
    with httpx.stream("GET", URL, timeout=12, follow_redirects=False) as response:
        response.raise_for_status()
        data = bytearray()
        for block in response.iter_bytes():
            if len(data) + len(block) > 1_000_000:
                raise ValueError("Page too large")
            data.extend(block)
    return parse(data.decode("utf-8"))


class NoticeFeed:
    def __init__(self):
        self.lock = Lock()
        self.next_attempt = 0
        self.saved = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
        self.failed = False

    def read(self, refresh=False):
        with self.lock:
            mode = "saved"
            if refresh and time.monotonic() >= self.next_attempt:
                self.next_attempt = time.monotonic() + 300
                try:
                    rows = fetch()
                    if rows[0]["posted"] < self.saved["rows"][0]["posted"]:
                        raise ValueError("Older upstream listing")
                    # Reject partial parses that silently drop most of a known listing.
                    if len(rows) * 2 < len(self.saved["rows"]):
                        raise ValueError("Incomplete upstream listing")
                    self.saved = {
                        "rows": rows,
                        "checked": datetime.now(UTC).isoformat(timespec="seconds"),
                    }
                    self.failed = False
                    mode = "refreshed"
                except (httpx.HTTPError, ValueError, ImportError, OSError):
                    self.failed = True
            return {
                **self.saved,
                "source": URL,
                "mode": "unavailable" if self.failed else mode,
            }
