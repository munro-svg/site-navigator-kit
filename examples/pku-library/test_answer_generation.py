import unittest
from unittest.mock import patch

from answer_generation import build_evidence, validate_answer
from query_mvp import run_query
from rerank_candidates import validate_rerank_response


class AnswerTests(unittest.TestCase):
    def test_empty_selection_is_explicit_and_pins_are_protected(self):
        pool = [{"page_id": 15, "is_exact_title_pinned": False}]
        self.assertEqual(validate_rerank_response({"selected_pages": []}, pool, 5), ([], {}))
        for response in ({}, None, {"selected_pages": [{"page_id": True}]}):
            with self.assertRaises(ValueError):
                validate_rerank_response(response, pool, 5)
        pool[0]["is_exact_title_pinned"] = True
        with self.assertRaises(ValueError):
            validate_rerank_response({"selected_pages": []}, pool, 5)

    def test_integer_rerank_keeps_all_safety_checks(self):
        pool = [{"page_id": number, "is_exact_title_pinned": number == 15} for number in [15, 64, 68]]
        response = {"selected_pages": [15, 64, 68]}
        self.assertEqual(validate_rerank_response(response, pool, 3), ([15, 64, 68], {}))
        for invalid in ([True, 15], ["15"], [15, 15], [64], [15, 7], [15, 64, 68]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_rerank_response({"selected_pages": invalid}, pool, 2)

    @patch("answer_generation.request_deepseek")
    @patch("query_mvp.rerank")
    def test_recover_without_reranking_twice(self, rank, generate):
        query = "你好明天我想去图书馆借书，请问大致的流程是怎样的"
        pages = [dict(page_id=number, title="候选页", url="https://example.test", answer_mode="direct_answer",
                      is_exact_title_pinned=False) for number in [15, 49, 64, 46, 94]]
        for code in ["invalid_rerank_output", "rerank_call_failed"]:
            rank.return_value = dict(query=query, identity=None, fallback_used=True,
                                     fallback_reason={"code": code}, final_results=pages)
            generate.return_value = {"paragraphs": [{"text": "先查馆藏位置。", "evidence_ids": ["15.1"]}]}
            answer = run_query(query, None, [])
            self.assertEqual(answer["answer_status"], "answered")
            self.assertEqual(answer["fallback_reason"]["code"], code)
            self.assertEqual([item["page_id"] for item in answer["sources"]], [15])
            self.assertNotIn('"46.1"', generate.call_args.args[0][1]["content"])
            self.assertEqual(generate.call_args.kwargs["retries"], 1)
        self.assertEqual(rank.call_count, 2)
        self.assertEqual(generate.call_count, 2)
        generate.return_value = {"paragraphs": [{"text": "非法引用", "evidence_ids": ["46.1"]}]}
        rejected = run_query(query, None, [])
        self.assertEqual(rejected["answer_status"], "fallback")
        self.assertFalse(rejected["sources"])

    def test_references_numbered_by_first_appearance(self):
        pages = {key: {"page_id": number, "title": key, "url": "https://example.test/" + key}
                 for key, number in [("64.1", 64), ("68.1", 68), ("68.2", 68)]}
        blocks, sources = validate_answer({"paragraphs": [
            {"text": "借阅期限", "evidence_ids": ["68.1", "68.2", "64.1"]},
            {"text": "续借条件", "evidence_ids": ["68.1"]},
        ]}, pages)
        self.assertEqual([source["page_id"] for source in sources], [68, 64])
        self.assertEqual([block["citations"] for block in blocks], [[1, 2], [1]])

    def test_invalid_sources_rejected(self):
        for block in (None, {"text": "无依据"}, {"text": "其他页面", "evidence_ids": ["9.1"]},
                      {"text": "[1]伪引用", "evidence_ids": ["1.1"]},
                      {"text": "https://example.test", "evidence_ids": ["1.1"]}):
            with self.assertRaises(ValueError):
                validate_answer({"paragraphs": [block]}, {})

    def test_local_evidence_contains_exceptions_and_excludes_activity_snapshot(self):
        docs, refs = build_evidence([{"page_id": 68}, {"page_id": 92}, {"page_id": 100}], "借书期限")
        self.assertEqual(len(docs), 2)
        self.assertIn("14天", docs[0]["excerpts"]["68.1"])
        self.assertIn("教参书", docs[0]["excerpts"]["68.1"])
        self.assertNotIn("2026年10月", str(docs[1]))
        self.assertEqual(refs["92.1"]["title"], "活动日历")

    @patch("answer_generation.request_deepseek")
    @patch("query_mvp.rerank")
    def test_query_path(self, rank, generate):
        candidates = [
            {"page_id": page_id, "title": "页面", "url": "https://example.test",
             "answer_mode": "direct_answer", "content": "本地摘要", "is_exact_title_pinned": False}
            for page_id in (64, 68)
        ]
        result = {"query": "借阅期限", "identity": None, "fallback_used": False, "final_results": candidates}
        rank.return_value = result
        generate.return_value = {"paragraphs": [{"text": "普通图书一个月。", "evidence_ids": ["68.1"]}]}
        answer = run_query("借阅期限", None, [])
        self.assertEqual(answer["answer"], "普通图书一个月。[1]")
        self.assertEqual([source["page_id"] for source in answer["results"]], [68])
        self.assertIn("lib.pku.edu.cn", answer["sources"][0]["url"])

        generate.return_value = {"paragraphs": []}
        self.assertEqual(run_query("借阅期限", None, [])["answer_status"], "no_evidence")
        generate.return_value = {"paragraphs": [{"text": "错页", "evidence_ids": ["15.1"]}]}
        invalid = run_query("借阅期限", None, [])
        self.assertTrue(invalid["fallback_used"])
        self.assertEqual(invalid["sources"], [])
        generate.side_effect = RuntimeError("unavailable")
        failed = run_query("借阅期限", None, [])
        self.assertEqual(failed["fallback_reason"]["code"], "answer_call_failed")
        self.assertEqual(failed["results"][0]["content"], "本地摘要")

        generate.reset_mock()
        result["fallback_used"] = True
        self.assertEqual(run_query("借阅期限", None, [])["answer_status"], "fallback")
        result.update(fallback_used=False, final_results=[])
        self.assertEqual(run_query("借阅期限", None, [])["answer_status"], "no_sources")
        generate.assert_not_called()
