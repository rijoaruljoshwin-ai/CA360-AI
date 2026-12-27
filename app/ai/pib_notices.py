"""Fixed public PIB RSS index. Press releases are discovery, not legal authority."""
import json
import re
import time
from datetime import UTC, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from threading import Lock
from urllib.parse import parse_qs, urlsplit

import httpx
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException
from xml.etree.ElementTree import ParseError

URL = "https://pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=3"
INDEX = "https://www.pib.gov.in/ViewRss.aspx?lang=1&reg=3"
SNAPSHOT = Path(__file__).with_name("pib_snapshot.json")
IST = timezone(timedelta(hours=5, minutes=30))
LIMIT = 1_000_000
TOPICS = (
    (r"\bgst council\b", "GST Council · Press release"),
    (r"\b(?:gst|goods and services tax|cbic)\b", "GST / CBIC · Press release"),
    (r"\b(?:income[ -]tax|cbdt|direct tax)\b", "Income tax / CBDT · Press release"),
    (r"\b(?:mca21|ministry of corporate affairs|corporate affairs)\b", "Corporate affairs · Press release"),
    (r"\b(?:accounting standards|auditing standards|icai)\b", "Accounting / auditing · Press release"),
)


def release_ref(raw):
    try:
        link = urlsplit(raw.strip())
        if (link.scheme != "https" or link.netloc.lower() not in {"pib.gov.in", "www.pib.gov.in"}
            or link.path.lower() not in {"/pressreleasepage.aspx", "/pressrelesedetailm.aspx"}):
            return None
        params = parse_qs(link.query, max_num_fields=12)
        ids = [value for key, values in params.items() if key.lower() == "prid" for value in values]
        return ids[0] if len(ids) == 1 and re.fullmatch(r"[1-9]\d{5,8}", ids[0]) else None
    except ValueError:
        return None


def parse(payload):
    if len(payload) > LIMIT:
        raise ValueError("Oversize RSS")
    tree = ElementTree.fromstring(payload)
    channel = tree.find("channel")
    if tree.tag != "rss" or channel is None:
        raise ValueError("Unexpected RSS format")
    rows = {}
    valid_items = 0
    for item in channel.findall("item")[:500]:
        title = item.findtext("title", "")
        ref = release_ref(item.findtext("link", ""))
        try:
            stamp = parsedate_to_datetime(item.findtext("pubDate", ""))
            if stamp.tzinfo is None:
                continue
            posted = stamp.astimezone(IST).date().isoformat()
        except (ValueError, TypeError, OverflowError, AttributeError):
            continue
        if not ref or not title.strip() or len(title) > 2000:
            continue
        valid_items += 1
        label = next((label for pattern, label in TOPICS if re.search(pattern, title, re.I)), None)
        if label:
            rows[ref] = {"ref": ref, "posted": posted, "label": label,
                         "url": f"https://www.pib.gov.in/PressReleasePage.aspx?PRID={ref}"}
    if not valid_items:
        raise ValueError("No valid RSS items")
    return sorted(rows.values(), key=lambda row: (row["posted"], row["ref"]), reverse=True)


def fetch():
    with httpx.stream("GET", URL, timeout=12, follow_redirects=False, trust_env=False) as response:
        response.raise_for_status()
        data = bytearray()
        for block in response.iter_bytes():
            if len(data) + len(block) > LIMIT:
                raise ValueError("RSS too large")
            data.extend(block)
    return parse(bytes(data))


class PressFeed:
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
                    # Do not overwrite existing reviewed labels or discard saved history.
                    merged = {row["ref"]: row for row in rows}
                    merged.update({row["ref"]: row for row in self.saved["rows"]})
                    self.saved = {
                        "rows": sorted(merged.values(), key=lambda row: (row["posted"], row["ref"]), reverse=True)[:100],
                        "checked": datetime.now(UTC).isoformat(timespec="seconds"),
                    }
                    self.failed = False
                    mode = "refreshed" if rows else "no_relevant_items"
                except (httpx.HTTPError, ValueError, OSError, DefusedXmlException, ParseError):
                    self.failed = True
            return {**self.saved, "source": INDEX,
                    "mode": "unavailable" if self.failed else mode}
