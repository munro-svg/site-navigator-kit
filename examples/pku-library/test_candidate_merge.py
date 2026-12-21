import unittest

from search_baseline import merge_candidate_results


CONFIG = {
    "candidate_selection": {
        "vector_top_k": 5,
        "title_top_k": 3,
        "keyword_top_k": 3,
    }
}


def base_result(page_id, title, rank):
    return {
        "page_id": page_id,
        "title": title,
        "url": f"https://example.test/{page_id}",
        "answer_mode": "direct_answer",
        "rank": rank,
    }


class CandidateMergeTests(unittest.TestCase):
    def test_exact_title_is_pinned_and_duplicate_evidence_is_merged(self):
        vector = [
            {**base_result(1, "其他页面", 1), "vector_score": 0.81},
            {**base_result(4, "科技查新", 2), "vector_score": 0.78},
        ]
        title = [
            {
                **base_result(4, "科技查新", 1),
                "title_score": 0.95,
                "match_type": "exact_title_match",
                "evidence": ["用户问题包含完整标题"],
            }
        ]
        keyword = [
            {
                **base_result(4, "科技查新", 1),
                "keyword_score": 12.4,
                "evidence_type": "strong_lexical_evidence",
                "matched_phrase": "科技查新",
                "matched_alphanumeric_terms": [],
                "evidence": ["用户问题与正文连续匹配“科技查新”"],
            }
        ]

        candidates = merge_candidate_results(title, keyword, vector, CONFIG)

        self.assertEqual([candidate["page_id"] for candidate in candidates], [4, 1])
        self.assertTrue(candidates[0]["is_exact_title_pinned"])
        self.assertEqual(set(candidates[0]["channel_evidence"]), {"title", "keyword", "vector"})

    def test_fuzzy_title_does_not_override_vector_order(self):
        vector = [{**base_result(1, "向量第一", 1), "vector_score": 0.8}]
        title = [
            {
                **base_result(2, "科技查新", 1),
                "title_score": 0.7,
                "match_type": "fuzzy_title_match",
                "evidence": ["可能存在错别字"],
            }
        ]

        candidates = merge_candidate_results(title, [], vector, CONFIG)

        self.assertEqual([candidate["page_id"] for candidate in candidates], [1, 2])
        self.assertFalse(candidates[1]["is_exact_title_pinned"])

    def test_channel_limits_are_applied_before_merging(self):
        vector = [
            {**base_result(page_id, f"页面{page_id}", page_id), "vector_score": 1 / page_id}
            for page_id in range(1, 8)
        ]
        candidates = merge_candidate_results([], [], vector, CONFIG)
        self.assertEqual(len(candidates), 5)

    def test_weak_keyword_result_is_not_added(self):
        keyword = [
            {
                **base_result(3, "弱字面结果", 1),
                "keyword_score": 3.2,
                "evidence_type": "weak_lexical_evidence",
                "matched_phrase": "",
                "matched_alphanumeric_terms": [],
                "evidence": [],
            }
        ]
        candidates = merge_candidate_results([], keyword, [], CONFIG)
        self.assertEqual(candidates, [])


if __name__ == "__main__":
    unittest.main()
