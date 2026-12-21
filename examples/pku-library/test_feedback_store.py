import http.client
import json
import threading
from http.server import ThreadingHTTPServer
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from backend_server import ApiHandler, save_round_feedback
from feedback_store import FeedbackStore, RecentAnswers, legacy_records, retrieval_trace


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.store = FeedbackStore(self.path / "test.sqlite3")
        self.recent = RecentAnswers()
        self.payload = dict(operation="submit", request_id="first", feedback_key="a" * 32,
                            revision=0, feedback_type="not_helpful", source_ids=[2],
                            reasons=["其他"], detail="联系 test@example.com")

    def save(self, **changes):
        return save_round_feedback({**self.payload, **changes}, self.store, self.recent)

    def test_duplicate_submission(self):
        with ThreadPoolExecutor(max_workers=6) as pool:
            replies = list(pool.map(lambda number: self.save(), range(12)))
        self.assertTrue(all(item == replies[0] for item in replies))
        self.assertEqual(len(self.store.active(negative_only=True)), 1)
        self.assertEqual(self.save(feedback_type="helpful", revision=1), replies[0])

    def test_undo_retry_and_late_delivery(self):
        first = self.save()
        self.store = FeedbackStore(self.store.path)
        with self.assertRaises(ValueError):
            self.save(feedback_key="b" * 32, revision=1, operation="undo")
        undone = self.save(revision=1, operation="undo")
        self.assertEqual(undone["revision"], 2)
        self.assertEqual(self.save(), undone)
        self.assertEqual(self.save(revision=1, operation="undo"), undone)
        self.assertFalse(self.store.active())
        again = self.save(revision=2, feedback_type="helpful")
        self.assertNotEqual(first["feedback_id"], again["feedback_id"])
        self.assertEqual(self.save(revision=1, operation="undo"), again)
        self.assertEqual(len(self.store.active()), 1)
        self.assertFalse(self.store.active(negative_only=True))
        self.assertNotIn("diagnostics", self.store.active()[0])
        self.assertNotIn("detail", self.store.active()[0])

    def test_minimal_diagnostics(self):
        trace = retrieval_trace({
            "candidate_pool": [{"page_id": 45, "channel_evidence": {
                name: {"rank": 2, "raw_score": 50} for name in ("vector", "keyword", "title")
            }}], "final_results": [{"page_id": 45}, {"page_id": 6}]
        })
        result = dict(request_id="first", query="学号 1234567890", answer="请联系 13800000000",
                      _feedback_trace=trace, sources=[{"page_id": 45}], raw_content="never",
                      history=["never"], fallback_used=True,
                      fallback_reason={"code": "answer_call_failed", "message": "never"})
        self.recent.remember(result)
        self.assertNotIn("_feedback_trace", result)
        self.save()
        record = self.store.active()[0]
        for secret in ["test@example.com", "1234567890", "13800000000", "never", "raw_score", "a" * 32]:
            self.assertNotIn(secret, json.dumps(record))
        self.assertEqual(record["source_ids"], [45])
        info = record["diagnostics"]
        self.assertEqual(info["selected_ids"], [45, 6])
        self.assertEqual(info["citation_ids"], [45])
        self.assertEqual(info["fallback_code"], "answer_call_failed")
        self.assertTrue(info["fallback_used"])
        self.assertEqual(info["channels"]["vector"], [{"page_id": 45, "rank": 2}])

    def test_expiry(self):
        with patch("feedback_store.time.monotonic", return_value=0):
            self.recent.remember({"request_id": "first", "answer": "test"})
        with patch("feedback_store.time.monotonic", return_value=1900):
            self.save()
        self.assertEqual(self.store.active()[0]["diagnostics"]["status"], "unavailable")
        with closing(self.store.connect()) as database, database:
            database.execute("UPDATE feedback SET changed_at='2001-01-01'")
        self.store.cleanup()
        self.assertFalse(self.store.active())

    def test_legacy_separation(self):
        path = self.path / "legacy.jsonl"
        path.write_text('{"page_id": 3}\ninvalid\n{"request_id":"test"}\n', encoding="utf-8")
        records = list(legacy_records(path))
        self.assertEqual([item["origin"] for item in records], ["legacy_page", "legacy_round"])
        self.assertFalse(any(item["eligible"] for item in records))
        self.assertFalse(self.store.active())

    def test_http_round_trip(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), ApiHandler)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)

        def post(route, payload):
            with closing(http.client.HTTPConnection(*server.server_address, timeout=5)) as client:
                client.request("POST", route, json.dumps(payload), {"Content-Type": "application/json"})
                response = client.getresponse()
                return response.status, json.loads(response.read())

        answer = dict(query="今天开吗", answer="请核对官网", sources=[{"page_id": 14}],
                      live={"status": "unverified"}, _feedback_trace={})
        with patch("backend_server.FEEDBACK_STORE", self.store), \
             patch("backend_server.RECENT_ANSWERS", self.recent), \
             patch("backend_server.run_query", return_value=answer):
            status, result = post("/api/query", {"query": "今天开吗"})
            self.assertEqual(status, 200)
            self.assertNotIn("_feedback_trace", result)
            payload = dict(self.payload, request_id=result["request_id"])
            route = "/api/feedback/round"
            self.assertEqual(post(route, dict(payload, reasons=[]))[0], 400)
            self.assertFalse(self.store.active())
            status, vote = post(route, payload)
            self.assertEqual(status, 200)
            self.assertEqual(vote["feedback_type"], "not_helpful")
            self.assertEqual(self.store.active()[0]["diagnostics"]["read_status"], "unverified")
            self.assertEqual(post(route, payload)[1], vote)
            status, undo = post(route, dict(payload, operation="undo", revision=vote["revision"]))
            self.assertEqual(status, 200)
            self.assertIsNone(undo["feedback_type"])
            self.assertFalse(self.store.active())

    def test_invalid_submissions(self):
        for change in ({"revision": True}, {"detail": "  "}, {"reasons": []}, {"operation": "bad"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.save(**change)
        self.assertFalse(self.store.active())
