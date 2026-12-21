import unittest

from search_baseline import normalize_text, title_match_details


class NormalizeTextTests(unittest.TestCase):
    def test_full_width_html_and_connector_normalization(self):
        self.assertEqual(
            normalize_text("ＥＳＩ&nbsp;高被引／热点论文"),
            normalize_text("esi高被引和热点论文"),
        )

    def test_ampersand_and_chinese_connector_normalization(self):
        self.assertEqual(
            normalize_text("馆际互借&文献传递"),
            normalize_text("馆际互借和文献传递"),
        )


class TitleMatchTests(unittest.TestCase):
    def test_exact_title_inside_query(self):
        result = title_match_details("我想办理科技查新", "科技查新")
        self.assertEqual(result["match_type"], "exact_title_match")

    def test_typo_is_fuzzy_not_exact(self):
        result = title_match_details("我想办理科技查心", "科技查新")
        self.assertEqual(result["match_type"], "fuzzy_title_match")

    def test_reordered_title_is_fuzzy(self):
        result = title_match_details("我要提交学位论文", "学位论文提交")
        self.assertEqual(result["match_type"], "fuzzy_title_match")

    def test_unrelated_text_has_no_title_match(self):
        result = title_match_details("最近有什么讲座", "馆藏借阅制度")
        self.assertEqual(result["match_type"], "no_title_match")


if __name__ == "__main__":
    unittest.main()
