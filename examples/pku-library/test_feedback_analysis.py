import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

from backend_server import save_round_feedback
from feedback_analysis import FeedbackAnalysis
from feedback_report import FILES, analyze
from feedback_store import FeedbackStore, RecentAnswers


class BatchTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = FeedbackStore(Path(folder.name) / "test.sqlite3")
        self.queue = FeedbackAnalysis(self.store)
        self.recent = RecentAnswers()

    def vote(self, number, positive=False, undo=False):
        key = str(number)
        self.recent.remember(dict(
            request_id=key, query="科技查新怎么办理？", answer="请联系 test@example.com",
            sources=[{"page_id": 46}], results=[{"page_id": 46}],
            _feedback_trace={"selected_ids": [46], "channels": {"title": [{"page_id": 4, "rank": 1}]}}
        ))
        payload = dict(request_id=key, operation="undo" if undo else "submit",
                       feedback_key="a" * 32, revision=int(undo), source_ids=[46],
                       feedback_type="helpful" if positive else "not_helpful",
                       reasons=["其他"] if number in (2, 3) else ["页面不相关"],
                       detail="按钮太小" if number in (2, 3) else "")
        return save_round_feedback(payload, self.store, self.recent)

    def fill(self, total=8):
        for number in range(1, total + 1):
            self.vote(number)

    def test_eighth_negative_and_ninth(self):
        self.fill(7)
        self.vote(20, positive=True)
        self.vote(7)
        self.assertIsNone(self.queue.run_once())
        self.vote(7, undo=True)
        self.vote(8)
        self.assertIsNone(self.queue.run_once())
        self.vote(9)
        self.assertEqual(self.queue.run_once(), "done")
        self.vote(10)
        self.assertIsNone(self.queue.run_once())
        state = self.queue.status()
        self.assertEqual((state["negative"], state["helpful"], state["pending"]), (9, 1, 1))
        self.assertEqual(len(state["batches"]), 1)
        folder = self.queue.reports / state["batches"][0]["batch_id"]
        self.assertEqual({item.name for item in folder.iterdir()}, set(FILES))
        report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["categories"][0]["cases"], [2, 3])
        self.assertEqual(report["samples"][0]["similar_case"]["suggested_page_ids"], [4])
        self.assertIn("筛选排序", [group["stage"] for group in report["findings"]])
        self.assertNotIn("test@example.com", json.dumps(report))
        self.assertNotIn("request_id", json.dumps(report))
        self.assertIn("rerank_candidates.py", (folder / "report.md").read_text(encoding="utf-8"))
        drafts = json.loads((folder / "cases.draft.json").read_text(encoding="utf-8"))
        self.assertEqual(len(drafts), 8)
        self.assertTrue(all(item["review_required"] and not item["expected_page_ids"] for item in drafts))
        self.vote(2, undo=True)
        self.assertEqual(self.queue.status()["pending"], 1)
        self.assertFalse(folder.exists())

    def test_parallel_and_restart(self):
        self.fill(17)
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda unused: FeedbackAnalysis(self.store).run_once(), range(4)))
        self.assertEqual(results.count("done"), 2)
        self.assertEqual(self.queue.status()["pending"], 1)
        self.assertIsNone(FeedbackAnalysis(self.store).run_once())

    def test_retry_same_batch(self):
        self.fill()
        self.queue.analyzer = Mock(side_effect=RuntimeError("sensitive"))
        with self.assertLogs(level="WARNING") as logs:
            self.assertEqual(self.queue.run_once(), "failed")
        self.assertNotIn("sensitive", str(logs.output))
        failed = self.queue.status()["batches"][0]
        self.assertFalse(self.queue.reports.exists())
        self.assertIsNone(self.queue.run_once())
        self.queue.analyzer = analyze
        self.assertEqual(self.queue.run_once(retry=True), "done")
        done = self.queue.status()["batches"][0]
        self.assertEqual(done["attempts"], 2)
        self.assertEqual(done["batch_id"], failed["batch_id"])

    def test_revoke_during_analysis(self):
        self.fill()

        def withdraw(*args):
            self.vote(2, undo=True)
            return analyze(*args)

        self.queue.analyzer = withdraw
        self.assertEqual(self.queue.run_once(), "superseded")
        self.assertFalse(self.queue.reports.exists())
        self.assertEqual(self.queue.status()["pending"], 7)

    def test_worker_wakeup(self):
        self.fill()
        finished = threading.Event()
        original = self.queue.run_once

        def run():
            state = original()
            if state == "done":
                finished.set()
            return state

        self.queue.run_once = run
        worker = threading.Thread(target=self.queue.worker, daemon=True)
        worker.start()
        try:
            self.assertTrue(finished.wait(5))
        finally:
            self.queue.stop.set()
            self.queue.wake.set()
            worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(self.queue.status()["batches"]), 1)
