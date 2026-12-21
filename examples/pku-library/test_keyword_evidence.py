import unittest

from search_baseline import keyword_evidence


class KeywordEvidenceTests(unittest.TestCase):
    def test_exact_chinese_phrase_is_strong_evidence(self):
        result = keyword_evidence(
            "校外读者需要单位介绍信吗？",
            "办理时请携带本人身份证和单位介绍信。",
            4,
        )
        self.assertEqual(result["evidence_type"], "strong_lexical_evidence")
        self.assertIn("单位介绍信", result["matched_phrase"])

    def test_exact_abbreviation_is_strong_evidence(self):
        result = keyword_evidence(
            "怎样办理ESI高被引论文证明？",
            "本页提供ESI高被引论文检索证明服务。",
            4,
        )
        self.assertEqual(result["evidence_type"], "strong_lexical_evidence")
        self.assertIn("esi", result["matched_alphanumeric_terms"])

    def test_scattered_generic_words_are_weak_evidence(self):
        result = keyword_evidence(
            "最近有什么讲座可以参加？",
            "图书馆提供多种服务，欢迎读者参加活动。",
            4,
        )
        self.assertEqual(result["evidence_type"], "weak_lexical_evidence")


if __name__ == "__main__":
    unittest.main()
