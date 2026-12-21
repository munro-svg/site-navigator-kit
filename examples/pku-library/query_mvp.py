from __future__ import annotations

import argparse
import json
from pathlib import Path

from answer_generation import synthesize
from conversation import resolve_query, validate_history
from feedback_store import retrieval_trace
from live_hours import live_answer, needs_hours
from rerank_candidates import rerank


def display_result(result: dict) -> dict:
    pages = []
    for candidate in result["final_results"]:
        pages.append(
            {
                "page_id": candidate["page_id"],
                "title": candidate["title"],
                "url": candidate["url"],
                "answer_mode": candidate["answer_mode"],
                "is_exact_title_pinned": candidate["is_exact_title_pinned"],
                "content": candidate.get("content", ""),
                "response_text": candidate.get("response_text", ""),
            }
        )
    return {
        "query": result["query"],
        "identity": result["identity"],
        "fallback_used": result["fallback_used"],
        "fallback_reason": result.get("fallback_reason"),
        "results": pages,
        "rerank_reasons": result.get("reasons", []),
    }


def run_query(query: str, identity: str | None, history: list, *, stream=None) -> dict:
    turns = validate_history(history)
    resolution = resolve_query(query, identity, turns)
    if needs_hours(resolution.query):
        if stream:
            stream.send("progress", stage="live")
        result = live_answer(resolution.query)
    elif resolution.clarification:
        result = {"results": [], "rerank_reasons": [], "fallback_used": False,
                  "fallback_reason": None, "clarification": resolution.clarification,
                  "answer_status": "clarification", "answer": "", "sources": [], "paragraphs": []}
    else:
        if stream:
            stream.send("progress", stage="search")
        options = {"stream": stream} if stream else {}
        ranked = rerank(resolution.query, resolution.identity, **options)
        result = display_result(ranked)
        synthesize(result, query, resolution.query, resolution.identity, stream=stream)
        result["_feedback_trace"] = retrieval_trace(ranked)
    result.update(query=query, identity=identity, effective_identity=resolution.identity,
                  resolved_query=resolution.query, follow_up=resolution.follow_up)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="北京大学图书馆页面导航MVP查询入口")
    parser.add_argument("query", help="用户自然语言问题")
    parser.add_argument("--identity", default=None, help="可选身份；当前原样传递，不做自动映射")
    parser.add_argument("--history", type=Path, help="历史轮次 JSON 数组文件，可选")
    args = parser.parse_args()
    history = json.loads(args.history.read_text(encoding="utf-8-sig")) if args.history else []
    result = run_query(args.query, args.identity, history)
    result.pop("_feedback_trace", None)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
