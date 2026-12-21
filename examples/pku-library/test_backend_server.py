import json
import unittest
from unittest.mock import patch

from backend_server import validate_feedback_payload, validate_query_payload


class BackendValidationTests(unittest.TestCase):
    def test_query_payload(self):
        self.assertEqual(validate_query_payload({"query": "  查新  "}), ("查新", None))
        self.assertEqual(validate_query_payload({"query": "问题", "identity": "postdoc"}), ("问题", "postdoc"))

    def test_invalid_query_payload(self):
        with self.assertRaises(ValueError):
            validate_query_payload({"query": ""})

    def test_feedback_payload(self):
        record = validate_feedback_payload({
            "feedback_type": "not_helpful",
            "query": "校外读者怎么入馆",
            "page_id": 75,
        })
        self.assertEqual(record["feedback_type"], "not_helpful")
        self.assertEqual(record["page_id"], 75)
        self.assertTrue(record["feedback_id"])

    def test_round_vote(self):
        record = validate_feedback_payload({
            "feedback_type": "helpful", "request_id": "result", "source_ids": [8, 5, 8],
            "query": "敏感内容", "detail": "不保留",
        })
        self.assertEqual(record["source_ids"], [8, 5])
        self.assertEqual(record["scope"], "round")
        self.assertNotIn("page_id", record)
        self.assertNotIn("query", record)
        self.assertNotIn("detail", record)

    def test_round_downvote_requires_reasons(self):
        payload = {"feedback_type": "not_helpful", "request_id": "result", "source_ids": []}
        for reasons in (None, [], ["其他"], ["不明"], ["页面不相关", "其他"]):
            with self.subTest(reasons=reasons), self.assertRaises(ValueError):
                validate_feedback_payload(dict(payload, reasons=reasons, detail="  "))
        record = validate_feedback_payload(dict(payload, reasons=["回答不准确", "其他"], detail=" 缺少校友说明 "))
        self.assertEqual(record["detail"], "缺少校友说明")
        self.assertEqual(record["reasons"], ["回答不准确", "其他"])

    def test_round_vote_checks_ids(self):
        payload = {"feedback_type": "helpful", "request_id": "result", "source_ids": [2]}
        for invalid in ({"source_ids": [True]}, {"source_ids": "1"}, {"request_id": " "}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_feedback_payload({**payload, **invalid})

    def test_invalid_feedback_type(self):
        with self.assertRaises(ValueError):
            validate_feedback_payload({"feedback_type": "maybe", "query": "问题", "page_id": 1})


if __name__ == "__main__":
    unittest.main()
