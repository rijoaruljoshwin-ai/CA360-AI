import unittest

from app.ai.gst_reference import TOPICS, answer, classify


class ReferenceTests(unittest.TestCase):
    def test_unseen_wording(self):
        for key, question in {
            "books": "Which records should I compare with 2B?",
            "duplicate": "Is a second ITC claim a duplicate?",
            "imports": "Do imported services appear on 2B?",
            "ims": "Should I recompute 2B after IMS changes?",
            "amend": "Is GSTR1A mandatory?",
            "revise": "Is revision of filed GSTR3B allowed?",
        }.items():
            with self.subTest(question=question):
                self.assertEqual(classify(question), key)
                result = answer(question)
                self.assertEqual(result["topic"], key)
                self.assertTrue(
                    result["sources"][0]["url"].startswith(
                        "https://tutorial.gst.gov.in/"
                    )
                )

    def test_examples(self):
        for key, topic in TOPICS.items():
            for question in topic.examples:
                self.assertEqual(answer(question)["topic"], key, question)

    def test_abstain(self):
        for question in (
            "What is my income tax rate?",
            "What is GSTR1A due date?",
            "Calculate penalty on GSTR3B revision",
            "Am I eligible for ITC?",
            "Can I amend GSTR1A and revise GSTR3B?",
            "hello",
            "INV-001",
            "What is the latest GSTR1A amendment in 2026?",
        ):
            self.assertEqual(answer(question)["sources"], [], question)
