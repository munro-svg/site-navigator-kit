import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from feedback_analysis import FeedbackAnalysis
from feedback_deepseek import AnalysisUnavailable, analyze_feedback
from feedback_report import FIELDS
from feedback_store import FeedbackStore


def example(index):
    return dict(feedback_id=f"example-{index}", request_id=f"private-{index}", scope="round",
                version="0.4.0", feedback_type="not_helpful", reasons=["其他"],
                detail="按钮太小 手机号 13800000000", source_ids=[4], deepseek_consent=True,
                diagnostics=dict(query="科技查新怎么办理？", answer="联系 me@example.org",
                                 history="private text", raw_content="private text",
                                 channels={"title": [{"page_id": 4, "rank": 2, "raw_score": 99}]}))


def finding(numbers):
    return dict(cases=numbers, stage="界面", priority="P2", location="fake.js",
                **{key: "建议复核" for key in FIELDS})


class DeepSeekFeedbackTests(unittest.TestCase):
    @patch("feedback_deepseek.request_deepseek")
    def test_no_consent(self, request):
        first, second = example(1), example(2)
        del first["deepseek_consent"]
        second["deepseek_consent"] = "true"
        report = analyze_feedback("demo", [first, second], 1)
        self.assertNotIn("ai_cases", report)
        request.assert_not_called()

    @patch("feedback_deepseek.request_deepseek")
    def test_mixed_batch(self, request):
        entries = [example(index) for index in range(8)]
        for entry in entries[2:]:
            entry.update(deepseek_consent=False, detail="private text")
        request.return_value = dict(findings=[finding([1, 2])],
                                    categories=[dict(cases=[1, 2], name="控件尺寸", reason="两例")])
        report = analyze_feedback("demo", entries, 10)
        self.assertEqual(report["ai_cases"], [1, 2])
        self.assertEqual(len(report["findings"]), 7)
        self.assertNotIn("fake.js", str(report))
        messages = request.call_args.args[0]
        text = messages[-1]["content"]
        self.assertEqual(len(json.loads(text)["samples"]), 2)
        for secret in ("private", "13800000000", "me@example.org", "raw_score", "feedback_id", "request_id"):
            self.assertNotIn(secret, text)

    @patch("feedback_deepseek.request_deepseek")
    def test_malformed_or_unrelated_result(self, request):
        for cases in ([0], [1, 1], [True], [2], []):
            request.return_value = dict(findings=[finding(cases)], categories=[])
            with self.subTest(cases=cases), self.assertRaises(AnalysisUnavailable):
                analyze_feedback("demo", [example(1)], 0)

    @patch("feedback_deepseek.request_deepseek", side_effect=RuntimeError("private error"))
    def test_fallback_after_retries(self, request):
        with tempfile.TemporaryDirectory() as folder:
            store = FeedbackStore(Path(folder) / "feedback.sqlite3")
            for index in range(8):
                store.apply(dict(request_id=str(index), feedback_key="a" * 32, revision=0), example(index))
            queue = FeedbackAnalysis(store)
            with self.assertLogs(level="WARNING") as logs:
                self.assertEqual(queue.run_once(), "failed")
                self.assertEqual(queue.run_once(retry=True), "failed")
                self.assertEqual(queue.run_once(retry=True), "done")
            self.assertIsNone(queue.run_once())
            self.assertEqual(request.call_count, 3)
            self.assertNotIn("private error", str(logs.output))
            report = json.loads(next(queue.reports.glob("*/report.json")).read_text(encoding="utf-8"))
            self.assertEqual(report["fallback"], "deepseek_unavailable")
            self.assertEqual(len(report["findings"]), 8)
