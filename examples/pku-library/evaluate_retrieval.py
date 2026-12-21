from __future__ import annotations

import argparse
import json
from pathlib import Path

from search_baseline import (
    BigramBM25,
    CONFIG_PATH,
    ROOT,
    cosine_similarity,
    load_json,
    load_or_build_index,
    request_embeddings,
    title_score,
    unit_vector,
    write_json,
)


DEFAULT_CASES_PATH = ROOT / "页面检索测试问题集.json"
DEFAULT_OUTPUT_PATH = ROOT / "页面检索基线评测结果.json"


def rank_metrics(ranked_page_ids: list[int], expected_page_ids: list[int], top_k: int) -> dict:
    expected = set(expected_page_ids)
    top_results = ranked_page_ids[:top_k]
    matching_ranks = [rank for rank, page_id in enumerate(top_results, start=1) if page_id in expected]
    matched_ids = [page_id for page_id in top_results if page_id in expected]
    return {
        "hit_at_1": bool(top_results and top_results[0] in expected),
        "hit_at_10": bool(matching_ranks),
        "reciprocal_rank_at_10": round(1.0 / matching_ranks[0], 6) if matching_ranks else 0.0,
        "expected_recall_at_10": round(len(set(matched_ids)) / len(expected), 6) if expected else 0.0,
        "first_relevant_rank": matching_ranks[0] if matching_ranks else None,
        "matched_page_ids": matched_ids,
    }


def ranked_record(page: dict, score: float) -> dict:
    return {
        "page_id": int(page["page_id"]),
        "title": page.get("title", ""),
        "score": round(score, 6),
    }


def evaluate(
    cases: list[dict], pages: list[dict], config: dict, index: dict, top_k: int, include_vector: bool
) -> dict:
    active_pages = [page for page in pages if int(page.get("is_active", 1)) == 1]
    pages_by_id = {int(page["page_id"]): page for page in pages}
    bm25 = BigramBM25(active_pages, float(config["keyword"]["k1"]), float(config["keyword"]["b"]))

    queries = [str(case["query"]) for case in cases]
    query_vectors: list[list[float] | None] = [None] * len(queries)
    if include_vector:
        query_vectors = []
        batch_size = int(config["embedding"]["batch_size"])
        for start in range(0, len(queries), batch_size):
            batch = queries[start : start + batch_size]
            query_vectors.extend(unit_vector(vector) for vector in request_embeddings(batch, config["embedding"]))

    details: list[dict] = []
    channel_totals = {
        channel: {"hit_at_1": 0, "hit_at_10": 0, "reciprocal_rank_at_10": 0.0, "expected_recall_at_10": 0.0}
        for channel in (("title", "keyword", "vector") if include_vector else ("title", "keyword"))
    }

    summary_weight = float(config["embedding"]["summary_weight"])
    chunk_weight = float(config["embedding"]["best_raw_chunk_weight"])

    for case, query_vector in zip(cases, query_vectors):
        query = str(case["query"])
        expected_page_ids = [int(page_id) for page_id in case["expected_page_ids"]]

        title_ranked = [
            (page, score)
            for page in active_pages
            if (score := title_score(query, str(page.get("title", "")))) > 0
        ]
        title_ranked.sort(key=lambda item: (-item[1], int(item[0]["page_id"])))

        keyword_ranked = [
            (page, score)
            for position, page in enumerate(active_pages)
            if (score := bm25.score(query, position)) > 0
        ]
        keyword_ranked.sort(key=lambda item: (-item[1], int(item[0]["page_id"])))

        channel_rankings = {
            "title": title_ranked[:top_k],
            "keyword": keyword_ranked[:top_k],
        }
        if include_vector and query_vector is not None:
            vector_ranked: list[tuple[dict, float]] = []
            for page in active_pages:
                entry = index["pages"][str(page["page_id"])]
                summary_similarity = cosine_similarity(query_vector, entry["summary_vector"])
                chunk_similarities = [
                    cosine_similarity(query_vector, chunk["vector"]) for chunk in entry["raw_chunks"]
                ]
                best_chunk_similarity = max(chunk_similarities, default=0.0)
                score = summary_weight * summary_similarity + chunk_weight * best_chunk_similarity
                vector_ranked.append((page, score))
            vector_ranked.sort(key=lambda item: (-item[1], int(item[0]["page_id"])))
            channel_rankings["vector"] = vector_ranked[:top_k]
        channel_results = {}
        for channel, ranking in channel_rankings.items():
            ranked_page_ids = [int(page["page_id"]) for page, _ in ranking]
            metrics = rank_metrics(ranked_page_ids, expected_page_ids, top_k)
            for metric_name in channel_totals[channel]:
                channel_totals[channel][metric_name] += float(metrics[metric_name])
            channel_results[channel] = {
                "metrics": metrics,
                "top_results": [ranked_record(page, score) for page, score in ranking],
            }

        details.append(
            {
                "case_id": case["case_id"],
                "query": query,
                "identity": case.get("identity"),
                "expected_pages": [
                    {
                        "page_id": page_id,
                        "title": pages_by_id.get(page_id, {}).get("title", ""),
                        "is_active": int(pages_by_id.get(page_id, {}).get("is_active", 0)),
                    }
                    for page_id in expected_page_ids
                ],
                "channels": channel_results,
            }
        )

    case_count = len(cases)
    aggregate = {}
    for channel, totals in channel_totals.items():
        aggregate[channel] = {
            "hit_at_1": round(totals["hit_at_1"] / case_count, 6),
            "recall_at_10_case_hit": round(totals["hit_at_10"] / case_count, 6),
            "mrr_at_10": round(totals["reciprocal_rank_at_10"] / case_count, 6),
            "mean_expected_recall_at_10": round(totals["expected_recall_at_10"] / case_count, 6),
            "hit_count_at_1": int(totals["hit_at_1"]),
            "hit_count_at_10": int(totals["hit_at_10"]),
            "case_count": case_count,
        }

    inactive_expected = sorted(
        {
            page_id
            for case in cases
            for page_id in map(int, case["expected_page_ids"])
            if int(pages_by_id.get(page_id, {}).get("is_active", 0)) != 1
        }
    )
    return {
        "metadata": {
            "case_count": case_count,
            "top_k": top_k,
            "combined_ranking": None,
            "identity_used_for_ranking": False,
            "vector_channel_included": include_vector,
            "inactive_expected_page_ids": inactive_expected,
        },
        "aggregate_metrics": aggregate,
        "case_details": details,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="分别评测页面级标题、BM25和向量检索通道")
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES_PATH)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_PATH)
    parser.add_argument("--top", type=int, default=None)
    parser.add_argument("--skip-vector", action="store_true", help="仅评测标题和关键词通道，不调用向量API")
    args = parser.parse_args()

    config = load_json(CONFIG_PATH)
    pages = load_json(ROOT / config["data_file"])["pages"]
    cases = load_json(args.cases)
    index = load_or_build_index(pages, config, rebuild=False)
    top_k = args.top or int(config["result_top_k"])
    result = evaluate(cases, pages, config, index, top_k, include_vector=not args.skip_vector)
    write_json(args.output, result)
    print(json.dumps(result["aggregate_metrics"], ensure_ascii=False, indent=2))
    if result["metadata"]["inactive_expected_page_ids"]:
        print(
            "注意：测试集包含不参与检索的预期页面："
            + ", ".join(map(str, result["metadata"]["inactive_expected_page_ids"]))
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
