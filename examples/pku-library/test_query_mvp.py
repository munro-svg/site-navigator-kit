import unittest

from query_mvp import display_result


class QueryMvpTests(unittest.TestCase):
    def test_display_result_exposes_user_facing_fields_only(self):
        result = display_result(
            {
                "query": "测试",
                "identity": None,
                "fallback_used": False,
                "fallback_reason": None,
                "reasons": [],
                "final_results": [
                    {
                        "page_id": 4,
                        "title": "科技查新",
                        "url": "https://example.test/4",
                        "answer_mode": "direct_answer",
                        "is_exact_title_pinned": False,
                        "response_text": "该页面提供科技查新办理说明。",
                    }
                ],
            }
        )
        self.assertEqual(result["results"][0]["page_id"], 4)
        self.assertEqual(result["results"][0]["response_text"], "该页面提供科技查新办理说明。")
        self.assertNotIn("channel_evidence", result["results"][0])


if __name__ == "__main__":
    unittest.main()
