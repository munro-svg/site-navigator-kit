import json
import unittest
from pathlib import Path
from unittest.mock import patch

from conversation import resolve_query, validate_history
from query_mvp import run_query


def turn(number, query, identity=None, **fields):
    return {"request_id": str(number), "query": query, "identity": identity,
            "answer": "请查看借阅制度。", "titles": ["书刊借阅", "馆藏借阅制度"], **fields}


class ConversationTests(unittest.TestCase):
    def test_only_last_five_distinct_finished_turns(self):
        history = [turn(number, str(number)) for number in range(1, 7)]
        history.extend([history[-1], {"status": "cancelled"}, {"status": "failed"}])
        self.assertEqual([item["query"] for item in validate_history(history)], list("23456"))

    def test_borrowing_followed_by_role_switch_and_topic_change(self):
        history = [turn(1, "我是本科生，想借书", "student"), turn(2, "最多几本？", "student")]
        result = resolve_query("如果我是校友呢？", "student", history)
        self.assertEqual(result.identity, "校友")
        self.assertIn("借书", result.query)
        self.assertIn("最多几本", result.query)
        self.assertNotIn("本科生", result.query)
        history.append(turn(3, "如果我是校友呢？", "student"))
        self.assertEqual(resolve_query("那怎么办理？", "student", history).identity, "校友")
        self.assertEqual(resolve_query("那怎么办理？", "faculty", history).identity, "faculty")
        for query in ("今天有讲座吗？", "这个周末有讲座吗？"):
            resolved = resolve_query(query, "student", history)
            self.assertEqual((resolved.query, resolved.identity), (query, "student"))

    def test_reference_and_missing_context(self):
        result = resolve_query("第二个呢？", None, [turn(1, "借书")])
        self.assertIn("馆藏借阅制度", result.query)
        with patch("query_mvp.rerank") as rank:
            self.assertTrue(run_query("那怎么办理？", None, [])["clarification"])
            self.assertTrue(run_query("第三个呢？", None, [turn(1, "借书")])["clarification"])
            rank.assert_not_called()

    def test_limits_and_invalid_history(self):
        for invalid in (None, "abc", [None], [{}], [turn(1, "借书", titles=[None])]):
            with self.assertRaises(ValueError):
                validate_history(invalid)
        self.assertEqual(len(validate_history([turn(1, "借书", answer="文" * 500)])[0]["answer"]), 320)

    def test_previous_topic_is_excluded_and_time_is_preserved(self):
        history = [turn(1, "我想借书"), turn(2, "周末开放时间？")]
        result = resolve_query("那周日呢？", None, history)
        self.assertIn("开放时间", result.query)
        self.assertIn("周日", result.query)
        self.assertNotIn("周末", result.query)
        self.assertNotIn("借书", result.query)
        history.append(turn(3, "那周日呢？"))
        self.assertEqual(resolve_query("最多能借几本？", None, history).query, "最多能借几本？")

    def test_original_question_reaches_display(self):
        with patch("query_mvp.rerank") as rank:
            rank.return_value = {"query": "补全问题", "identity": None, "fallback_used": False,
                                 "final_results": []}
            result = run_query("最多几本？", None, [turn(1, "我想借书")])
            self.assertEqual(result["query"], "最多几本？")
            self.assertTrue(result["follow_up"])
            self.assertIn("借书", result["resolved_query"])
            rank.assert_called_once_with(result["resolved_query"], None)

    def test_existing_standalone_queries(self):
        cases = json.loads(Path(__file__).with_name("页面检索测试问题集.json").read_text(encoding="utf-8-sig"))
        for case in cases:
            with self.subTest(case_id=case["case_id"]):
                query = case["query"]
                result = resolve_query(query, case.get("identity"), [turn(1, "借书")])
                self.assertEqual(result.query, query)
                self.assertFalse(result.clarification)
