import unittest
from unittest.mock import patch

import httpx

from app.ai.gst_reference import answer
from app.ai.tax_notices import NoticeFeed, parse


class NoticeTests(unittest.TestCase):
    def test_parse(self):
        row = '<div class="views-row"><div class="up-date"> 03-Jan-2026</div><div class="d-flex gry-ft">Rule 75 Notification No. 99/2026 <a href="https://invalid.example">link</a></div></div>'
        self.assertEqual(
            parse(row * 2),
            [{"ref": "99/2026", "posted": "2026-01-03", "label": "Rule 75"}],
        )
        with self.assertRaises(ValueError):
            parse("maintenance page")

    def test_failure(self):
        feed = NoticeFeed()
        saved = feed.read()
        with patch(
            "app.ai.tax_notices.fetch", side_effect=httpx.ReadTimeout("timeout")
        ) as fetch:
            self.assertEqual(feed.read(True)["mode"], "unavailable")
            self.assertEqual(feed.read(True)["rows"], saved["rows"])
            fetch.assert_called_once_with()

    def test_refresh(self):
        feed = NoticeFeed()
        with patch("app.ai.tax_notices.fetch", return_value=feed.read()["rows"]):
            self.assertEqual(feed.read(True)["mode"], "refreshed")
            self.assertEqual(feed.read(True)["mode"], "saved")

    def test_questions(self):
        for q, key in [
            ("How do I submit AIS feedback?", "ais"),
            ("Where is AIS activity history?", "history"),
            ("What is TIS?", "tis"),
            ("Can I edit GSTR-2A?", "inward"),
            ("How to find PMT-09 by date?", "pmt"),
            ("What is GSTR-9C?", "annual"),
        ]:
            self.assertEqual(answer(q)["topic"], key, q)
