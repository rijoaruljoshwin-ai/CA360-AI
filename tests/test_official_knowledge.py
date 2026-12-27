"""Held-out phrasings, scope boundaries, and public RSS isolation."""
import unittest
from unittest.mock import patch
from xml.sax.saxutils import escape

import httpx
from defusedxml.common import DefusedXmlException

from app.ai.gst_reference import TOPICS, answer, catalog
from app.ai.pib_notices import PressFeed, parse, release_ref, URL

HELD_OUT = {
    'credit_ledger':'How do I download the electronic credit ledger?',
    'liability_ledger':'Where can I view the GST liability register?',
    'gst_registration_status':'How do I track my GST registration?',
    'gst_certificate':'Where do I obtain a GST registration certificate?',
    'gst_challan':'Can I check the history of a GST challan?',
    'gst_filed_returns':'Where can I download copies of filed GST returns?',
    'gst_notice_view':'Where can I find GST demand orders?',
    'itr_filed':'Can I download my filed ITR acknowledgement?',
    'itr_verify':'What methods exist for e-verification?',
    'itr_rectification_status':'How can I inspect the status of a rectification request?',
    'itr_filed_forms':'How do I view my earlier filed income tax forms?',
    'tds_mismatch':'Where should I inspect the tax credit mismatch?',
    'itr_demand':'Where can I view an outstanding demand?',
    'form26as':'What does Form 26AS mean?',
    'new_income_act':'Where can I find the Income-tax Act, 2025?',
    'new_income_rules':'Where can I read the Income-tax Rules, 2026?',
    'mca_spice':'Where can I find the SPICe+ service?',
    'mca_srn':'What is the purpose of an MCA service request number?',
    'mca_application':'How do I check status in MCA My Application?',
    'mca_annual_utility':'Where can I download the MCA annual filing offline utility?',
    'mca_msme':'What is the purpose of the MSME-1 form?',
    'accounting_standards':'Where can I locate the ICAI accounting standards list?',
    'ind_as_index':'Where can I view the Indian Accounting Standards compendium?',
    'sa230':'What does Standard on Auditing 230 cover?',
    'sa500':'Where can I find Standard on Auditing 500?',
}


class KnowledgeTests(unittest.TestCase):
    def test_held_out(self):
        examples = {q.lower() for t in TOPICS.values() for q in t.examples}
        for key, question in HELD_OUT.items():
            with self.subTest(topic=key):
                self.assertNotIn(question.lower(), examples)
                result = answer(question)
                self.assertEqual(result['topic'], key)
                self.assertEqual(result['sources'][0]['checked'], '2026-12-27')
                self.assertTrue(result['sources'][0]['kind'])

    def test_period_and_privacy(self):
        for q in (
            'What is the Income-tax Act 2025 rate?',
            'Where are income tax rules 2026 applicable to FY 2027?',
            'Where is the latest tax credit mismatch?',
            'What is the deadline for e-verification?',
            'What is the MSME-1 turnover threshold?',
            'Where to view accounting standards and Ind AS?',
            'How to check GST registration status and download GST certificate?',
            'Find filed ITR acknowledgement for ABCDE1234F',
            'View GST registration status 1234567890',
            'What is spice used for in cooking?',
        ):
            with self.subTest(q=q):
                self.assertEqual(answer(q)['sources'], [])

    def test_catalog(self):
        c = catalog()
        self.assertEqual(len(c['topics']), 37)
        self.assertEqual(c['training_examples'], 212)
        self.assertEqual(c['source_urls'], 31)
        self.assertEqual(len({t['category'] for t in c['topics']}), 5)
        self.assertTrue(answer('What is Income Tax Act 2025')['effective_note'])


def item(title='GST Council meets', ref='9999999', link=None, date='Sun, 27 Dec 2026 04:00:00 +0000'):
    link = link or f'https://www.pib.gov.in/PressReleasePage.aspx?PRID={ref}&lang=2'
    return f'<item><title>{escape(title)}</title><link>{escape(link)}</link><pubDate>{escape(date)}</pubDate><description>Never ingest this content.</description></item>'


def rss(*items):
    return ('<rss version="2.0"><channel>' + ''.join(items) + '</channel></rss>').encode()


class PressTests(unittest.TestCase):
    def test_parse_and_deduplicate(self):
        rows = parse(rss(item(), item(), item('Sports award', '9999998'), item('CBDT update','9999997')))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0], {'ref':'9999999','posted':'2026-12-27','label':'GST Council · Press release',
                                  'url':'https://www.pib.gov.in/PressReleasePage.aspx?PRID=9999999'})
        self.assertNotIn('Never ingest', str(rows))

    def test_reject_links(self):
        for link in ('https://pib.gov.in.evil.example/PressReleasePage.aspx?PRID=9999999',
                     'https://pib.gov.in@evil.example/PressReleasePage.aspx?PRID=9999999',
                     'http://pib.gov.in/PressReleasePage.aspx?PRID=9999999',
                     'https://pib.gov.in/redirect?PRID=9999999',
                     'https://pib.gov.in/PressReleasePage.aspx?PRID=9999999&prid=9999998',
                     'https://pib.gov.in/PressReleasePage.aspx?PRID=12'):
            self.assertIsNone(release_ref(link), link)
        self.assertEqual(parse(rss(item('Sports award'), item(link='https://evil.example/a'))), [])

    def test_invalid_and_hostile_xml(self):
        for data in (b'<html/>', rss(), rss(item(date='not-date')), b'x'*1000001):
            with self.assertRaises(ValueError):
                parse(data)
        with self.assertRaises(DefusedXmlException):
            parse(b'<!DOCTYPE rss [<!ENTITY x "bad">]><rss><channel>&x;</channel></rss>')

    def test_refresh_and_failure(self):
        feed = PressFeed()
        old = feed.read()
        with patch('app.ai.pib_notices.fetch', return_value=parse(rss(item()))) as fetch:
            new = feed.read(True)
            self.assertEqual(new['mode'], 'refreshed')
            self.assertEqual(len(new['rows']), len(old['rows']) + 1)
            self.assertEqual(feed.read(True)['mode'], 'saved')
            fetch.assert_called_once_with()
        feed.next_attempt = 0
        with patch('app.ai.pib_notices.fetch', side_effect=httpx.ReadTimeout('timeout')) as fetch:
            self.assertEqual(feed.read(True)['mode'], 'unavailable')
            self.assertEqual(feed.read(True)['rows'], new['rows'])
            self.assertEqual(feed.read()['checked'], new['checked'])
            fetch.assert_called_once_with()

    def test_valid_irrelevant_feed(self):
        feed = PressFeed()
        saved = feed.read()
        with patch('app.ai.pib_notices.fetch', return_value=parse(rss(item('Sports award')))):
            new = feed.read(True)
        self.assertEqual(new['mode'], 'no_relevant_items')
        self.assertEqual(new['rows'], saved['rows'])
