import unittest

from rerank_candidates import build_rerank_request, validate_rerank_response


CONFIG = {"content_chars_per_candidate": 1200}


def candidate(page_id, position, pinned=False):
    return {
        "page_id": page_id,
        "title": f"页面{page_id}",
        "answer_mode": "direct_answer",
        "pre_rerank_position": position,
        "is_exact_title_pinned": pinned,
        "channel_evidence": {
            "vector": {"rank": position, "raw_score": 0.8},
            "title": {
                "rank": 2,
                "raw_score": 0.74,
                "match_type": "fuzzy_title_match",
                "evidence": ["用户输入可能存在错别字"],
            },
            "keyword": {
                "rank": 1,
                "raw_score": 12.4,
                "evidence_type": "strong_lexical_evidence",
                "matched_phrase": "单位介绍信",
                "matched_alphanumeric_terms": ["esi"],
                "evidence": ["用户问题与正文包含明确连续短语"],
            },
        },
    }


class RerankCandidateTests(unittest.TestCase):
    def test_exact_title_candidate_is_excluded_from_ai_and_kept_pinned(self):
        pool = [candidate(4, 1, True), candidate(8, 2), candidate(9, 3)]
        pages = {page_id: {"content": f"内容{page_id}"} for page_id in (4, 8, 9)}
        pinned, reorderable, messages = build_rerank_request("科技查新", None, pool, pages, CONFIG)

        self.assertEqual([item["page_id"] for item in pinned], [4])
        self.assertEqual([item["page_id"] for item in reorderable], [8, 9])
        self.assertIn('"must_keep": true', messages[1]["content"])
        self.assertNotIn("raw_score", messages[1]["content"])
        self.assertNotIn("channel_evidence", messages[1]["content"])
        self.assertNotIn("pre_rerank_position", messages[1]["content"])
        self.assertIn('"content": "内容8"', messages[1]["content"])
        self.assertIn('"match_type": "fuzzy_title_match"', messages[1]["content"])
        self.assertIn('"matched_phrase": "单位介绍信"', messages[1]["content"])
        self.assertIn('"matched_alphanumeric_terms": ["esi"]', messages[1]["content"])

    def test_valid_response_can_filter_weak_candidates(self):
        reorderable = [candidate(8, 1), candidate(9, 2)]
        ranked_ids, responses = validate_rerank_response(
            {"selected_pages": [{"page_id": 9, "response_text": "页面9直接提供所需服务。"}]},
            reorderable,
            5,
        )
        self.assertEqual(ranked_ids, [9])
        self.assertEqual(responses[9], "页面9直接提供所需服务。")

    def test_exact_title_candidate_cannot_be_filtered(self):
        pool = [candidate(4, 1, True), candidate(8, 2)]
        with self.assertRaises(ValueError):
            validate_rerank_response(
                {"selected_pages": [{"page_id": 8, "response_text": "页面8相关。"}]},
                pool,
                5,
            )

    def test_extra_page_is_rejected(self):
        reorderable = [candidate(8, 1), candidate(9, 2)]
        with self.assertRaises(ValueError):
            validate_rerank_response(
                {"selected_pages": [{"page_id": 10, "response_text": "候选外页面。"}]},
                reorderable,
                5,
            )


if __name__ == "__main__":
    unittest.main()
