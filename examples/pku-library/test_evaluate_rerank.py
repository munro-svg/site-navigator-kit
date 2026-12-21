import unittest

from evaluate_rerank import metrics


class RerankMetricTests(unittest.TestCase):
    def test_metrics(self):
        result = metrics([8, 4, 9], [4])
        self.assertFalse(result["hit_at_1"])
        self.assertTrue(result["hit_at_10"])
        self.assertEqual(result["first_relevant_rank"], 2)
        self.assertEqual(result["reciprocal_rank_at_10"], 0.5)


if __name__ == "__main__":
    unittest.main()
