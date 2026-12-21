from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from rerank_candidates import rerank
from search_baseline import ROOT, load_json, write_json

DEFAULT_CASES = ROOT / "页面检索测试问题集.json"
DEFAULT_OUTPUT = ROOT / "DeepSeek重排批量评测结果.json"


def metrics(page_ids: list[int], expected_ids: list[int]) -> dict:
    expected = set(expected_ids)
    ranks = [rank for rank, page_id in enumerate(page_ids[:10], start=1) if page_id in expected]
    return {
        "hit_at_1": bool(page_ids and page_ids[0] in expected),
        "hit_at_10": bool(ranks),
        "reciprocal_rank_at_10": round(1 / ranks[0], 6) if ranks else 0.0,
        "first_relevant_rank": ranks[0] if ranks else None,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="批量评测DeepSeek候选重排前后效果")
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--delay", type=float, default=0.2)
    args = parser.parse_args()
    cases = load_json(args.cases)
    details = []
    totals = {name: {"hit_at_1": 0, "hit_at_10": 0, "mrr": 0.0} for name in ("baseline", "reranked")}
    fallback_count = 0
    for index, case in enumerate(cases, start=1):
        expected_ids = [int(page_id) for page_id in case["expected_page_ids"]]
        try:
            result = rerank(case["query"], case.get("identity"))
            baseline_ids = [candidate["page_id"] for candidate in result["candidate_pool"]]
            reranked_ids = [candidate["page_id"] for candidate in result["reranked_candidates"]]
            if result["fallback_used"]:
                reranked_ids = baseline_ids
            baseline_metrics = metrics(baseline_ids, expected_ids)
            reranked_metrics = metrics(reranked_ids, expected_ids)
            fallback_count += int(result["fallback_used"])
            for name, values in (("baseline", baseline_metrics), ("reranked", reranked_metrics)):
                totals[name]["hit_at_1"] += int(values["hit_at_1"])
                totals[name]["hit_at_10"] += int(values["hit_at_10"])
                totals[name]["mrr"] += values["reciprocal_rank_at_10"]
            details.append({
                "case_id": case["case_id"], "query": case["query"], "identity": case.get("identity"),
                "expected_page_ids": expected_ids,
                "baseline": {"page_ids": baseline_ids, "metrics": baseline_metrics},
                "reranked": {"page_ids": reranked_ids, "metrics": reranked_metrics,
                              "fallback_used": result["fallback_used"],
                              "fallback_reason": result.get("fallback_reason"),
                              "reasons": result.get("reasons", [])},
            })
            print(f"[{index}/{len(cases)}] case_id={case['case_id']} fallback={result['fallback_used']}")
        except Exception as error:
            details.append({"case_id": case["case_id"], "query": case["query"],
                            "identity": case.get("identity"), "expected_page_ids": expected_ids,
                            "error": {"type": type(error).__name__, "message": str(error)[:300]}})
            print(f"[{index}/{len(cases)}] case_id={case['case_id']} ERROR: {error}")
        if index < len(cases):
            time.sleep(max(0.0, args.delay))
    count = len(cases)
    summary = {name: {"hit_at_1": round(values["hit_at_1"] / count, 6),
                      "recall_at_10_case_hit": round(values["hit_at_10"] / count, 6),
                      "mrr_at_10": round(values["mrr"] / count, 6),
                      "hit_count_at_1": values["hit_at_1"], "hit_count_at_10": values["hit_at_10"],
                      "case_count": count} for name, values in totals.items()}
    output = {"metadata": {"case_count": count, "fallback_count": fallback_count,
                            "deepseek_api_used": fallback_count < count},
              "summary": summary, "case_details": details}
    write_json(args.output, output)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"输出：{args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
