from __future__ import annotations

import argparse
import hashlib
import html
import json
import math
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Iterable


ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "retrieval_config.json"
CACHE_PATH = ROOT / "页面向量索引缓存.json"


def load_json(path: Path):
    with path.open("r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def write_json(path: Path, value) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def normalize_text(text: str) -> str:
    normalized = html.unescape(text or "")
    normalized = unicodedata.normalize("NFKC", normalized).lower()
    normalized = re.sub(r"[\u200b-\u200d\ufeff]", "", normalized)
    normalized = re.sub(r"(?<=[0-9a-z\u4e00-\u9fff])\s*[&/+＋]\s*(?=[0-9a-z\u4e00-\u9fff])", "和", normalized)
    normalized = re.sub(r"\s+", "", normalized)
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", normalized)


def character_bigrams(text: str) -> list[str]:
    normalized = normalize_text(text)
    if len(normalized) < 2:
        return [normalized] if normalized else []
    return [normalized[index : index + 2] for index in range(len(normalized) - 1)]


def damerau_levenshtein_distance(left: str, right: str) -> int:
    if not left:
        return len(right)
    if not right:
        return len(left)

    previous_previous = None
    previous = list(range(len(right) + 1))
    for left_index, left_character in enumerate(left, start=1):
        current = [left_index]
        for right_index, right_character in enumerate(right, start=1):
            insertion = current[right_index - 1] + 1
            deletion = previous[right_index] + 1
            substitution = previous[right_index - 1] + (left_character != right_character)
            distance = min(insertion, deletion, substitution)
            if (
                previous_previous is not None
                and left_index > 1
                and right_index > 1
                and left_character == right[right_index - 2]
                and left[left_index - 2] == right_character
            ):
                distance = min(distance, previous_previous[right_index - 2] + 1)
            current.append(distance)
        previous_previous, previous = previous, current
    return previous[-1]


def best_window_edit_similarity(query: str, title: str) -> tuple[float, int]:
    if not query or not title:
        return 0.0, max(len(query), len(title))
    if len(query) <= len(title) + 2:
        distance = damerau_levenshtein_distance(query, title)
        return 1.0 - distance / max(len(query), len(title)), distance

    best_similarity = 0.0
    best_distance = max(len(query), len(title))
    minimum_length = max(1, len(title) - 2)
    maximum_length = min(len(query), len(title) + 2)
    for window_length in range(minimum_length, maximum_length + 1):
        for start in range(0, len(query) - window_length + 1):
            window = query[start : start + window_length]
            distance = damerau_levenshtein_distance(window, title)
            similarity = 1.0 - distance / max(window_length, len(title))
            if similarity > best_similarity:
                best_similarity = similarity
                best_distance = distance
    return best_similarity, best_distance


def counter_overlap_recall(source: str, target: str) -> float:
    source_counter = Counter(source)
    target_counter = Counter(target)
    if not target_counter:
        return 0.0
    overlap = sum((source_counter & target_counter).values())
    return overlap / sum(target_counter.values())


def title_match_details(query: str, title: str) -> dict:
    query_normalized = normalize_text(query)
    title_normalized = normalize_text(title)
    if not query_normalized or not title_normalized:
        return {"match_type": "no_title_match", "similarity": 0.0, "evidence": []}
    if query_normalized == title_normalized:
        return {
            "match_type": "exact_title_match",
            "similarity": 1.0,
            "evidence": ["规范化后与完整页面标题相同"],
        }
    if title_normalized in query_normalized:
        return {
            "match_type": "exact_title_match",
            "similarity": 0.95,
            "evidence": ["用户问题包含规范化后的完整页面标题"],
        }
    if query_normalized in title_normalized:
        similarity = 0.75 + 0.15 * len(query_normalized) / len(title_normalized)
        return {
            "match_type": "fuzzy_title_match",
            "similarity": min(0.9, similarity),
            "evidence": ["用户输入是页面标题的一部分"],
        }

    query_terms = set(character_bigrams(query_normalized))
    title_terms = set(character_bigrams(title_normalized))
    if not query_terms or not title_terms:
        return {"match_type": "no_title_match", "similarity": 0.0, "evidence": []}
    intersection = len(query_terms & title_terms)
    bigram_recall = intersection / len(title_terms)
    bigram_jaccard = intersection / len(query_terms | title_terms)
    edit_similarity, edit_distance = best_window_edit_similarity(query_normalized, title_normalized)
    character_recall = counter_overlap_recall(query_normalized, title_normalized)
    similarity = min(
        0.89,
        0.45 * bigram_recall + 0.25 * bigram_jaccard + 0.2 * edit_similarity + 0.1 * character_recall,
    )

    evidence = []
    if edit_distance == 1:
        evidence.append("与标题的最佳对应片段仅相差一次增删改或相邻字符颠倒")
    elif edit_similarity >= 0.7:
        evidence.append("与标题的最佳对应片段编辑距离较小")
    if bigram_recall >= 0.5:
        evidence.append("标题中至少一半的相邻字符组合出现在用户问题中")
    if character_recall >= 0.8:
        evidence.append("标题中的大部分字符出现在用户问题中，可能存在顺序变化")

    is_fuzzy = (
        intersection > 0
        or edit_similarity >= 0.7
        or bigram_recall >= 0.5
        or (len(title_normalized) >= 4 and character_recall >= 0.8)
    )
    if not is_fuzzy:
        return {"match_type": "no_title_match", "similarity": 0.0, "evidence": []}
    return {
        "match_type": "fuzzy_title_match",
        "similarity": round(similarity, 6),
        "evidence": evidence or ["标题与用户问题存在部分字符重合"],
    }


def title_score(query: str, title: str) -> float:
    return float(title_match_details(query, title)["similarity"])


def exact_alphanumeric_terms(text: str) -> set[str]:
    normalized = unicodedata.normalize("NFKC", html.unescape(text or ""))
    tokens = re.findall(r"[A-Za-z]{2,}[A-Za-z0-9-]*|[A-Za-z]*\d{2,}[A-Za-z0-9-]*", normalized)
    return {token.lower() for token in tokens}


def longest_exact_phrase(query: str, content: str, minimum_chars: int) -> str:
    query_normalized = normalize_text(query)
    content_normalized = normalize_text(content)
    if len(query_normalized) < minimum_chars or not content_normalized:
        return ""

    maximum_length = min(len(query_normalized), 20)
    for phrase_length in range(maximum_length, minimum_chars - 1, -1):
        for start in range(0, len(query_normalized) - phrase_length + 1):
            phrase = query_normalized[start : start + phrase_length]
            if phrase in content_normalized:
                return phrase
    return ""


def keyword_evidence(query: str, raw_content: str, minimum_phrase_chars: int) -> dict:
    matched_phrase = longest_exact_phrase(query, raw_content, minimum_phrase_chars)
    query_terms = exact_alphanumeric_terms(query)
    content_terms = exact_alphanumeric_terms(raw_content)
    matched_terms = sorted(query_terms & content_terms)

    evidence = []
    if matched_phrase:
        evidence.append(f"用户问题与正文连续匹配“{matched_phrase}”")
    if matched_terms:
        evidence.append("用户问题与正文包含相同英文缩写或编号：" + "、".join(matched_terms))
    return {
        "evidence_type": "strong_lexical_evidence" if evidence else "weak_lexical_evidence",
        "matched_phrase": matched_phrase,
        "matched_alphanumeric_terms": matched_terms,
        "evidence": evidence,
    }


class BigramBM25:
    def __init__(self, pages: list[dict], k1: float, b: float):
        self.pages = pages
        self.k1 = k1
        self.b = b
        self.term_frequencies: list[Counter[str]] = []
        self.document_lengths: list[int] = []
        document_frequency: Counter[str] = Counter()

        for page in pages:
            terms = character_bigrams(str(page.get("raw_content", "")))
            frequencies = Counter(terms)
            self.term_frequencies.append(frequencies)
            self.document_lengths.append(len(terms))
            document_frequency.update(frequencies.keys())

        self.document_count = len(pages)
        self.average_document_length = (
            sum(self.document_lengths) / self.document_count if self.document_count else 0.0
        )
        self.inverse_document_frequency = {
            term: math.log(1.0 + (self.document_count - frequency + 0.5) / (frequency + 0.5))
            for term, frequency in document_frequency.items()
        }

    def score(self, query: str, document_index: int) -> float:
        query_terms = set(character_bigrams(query))
        frequencies = self.term_frequencies[document_index]
        document_length = self.document_lengths[document_index]
        if not query_terms or not frequencies or not self.average_document_length:
            return 0.0

        total = 0.0
        length_normalization = 1.0 - self.b + self.b * document_length / self.average_document_length
        for term in query_terms:
            term_frequency = frequencies.get(term, 0)
            if term_frequency == 0:
                continue
            denominator = term_frequency + self.k1 * length_normalization
            total += self.inverse_document_frequency.get(term, 0.0) * (
                term_frequency * (self.k1 + 1.0) / denominator
            )
        return total


def split_raw_content(text: str, chunk_chars: int, overlap_chars: int) -> list[str]:
    cleaned = re.sub(r"\r\n?", "\n", text or "").strip()
    if not cleaned:
        return []
    if len(cleaned) <= chunk_chars:
        return [cleaned]

    chunks: list[str] = []
    start = 0
    while start < len(cleaned):
        target_end = min(len(cleaned), start + chunk_chars)
        end = target_end
        if target_end < len(cleaned):
            candidates = [
                cleaned.rfind(separator, start + chunk_chars // 2, target_end)
                for separator in ("\n", "。", "；", "！", "？")
            ]
            boundary = max(candidates)
            if boundary > start:
                end = boundary + 1
        chunk = cleaned[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= len(cleaned):
            break
        start = max(start + 1, end - overlap_chars)
    return chunks


def batched(values: list[str], batch_size: int) -> Iterable[list[str]]:
    for start in range(0, len(values), batch_size):
        yield values[start : start + batch_size]


def request_embeddings(texts: list[str], config: dict, retries: int = 3) -> list[list[float]]:
    api_key_env = config["api_key_env"]
    api_key = os.environ.get(api_key_env, "").strip()
    if not api_key:
        raise RuntimeError(f"环境变量 {api_key_env} 未设置")

    payload = json.dumps(
        {"model": config["model"], "input": texts}, ensure_ascii=False
    ).encode("utf-8")
    request = urllib.request.Request(
        config["api_base"],
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )

    for attempt in range(retries):
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                result = json.loads(response.read().decode("utf-8"))
            ordered = sorted(result["data"], key=lambda item: item["index"])
            vectors = [item["embedding"] for item in ordered]
            if len(vectors) != len(texts):
                raise RuntimeError("向量API返回数量与输入数量不一致")
            expected_dimension = int(config["dimension"])
            invalid_dimensions = sorted({len(vector) for vector in vectors if len(vector) != expected_dimension})
            if invalid_dimensions:
                raise RuntimeError(
                    f"向量API返回维度不符合配置：期望{expected_dimension}，实际{invalid_dimensions}"
                )
            return vectors
        except (urllib.error.URLError, TimeoutError, KeyError, json.JSONDecodeError) as error:
            if attempt + 1 >= retries:
                raise RuntimeError(f"向量API调用失败：{error}") from error
            time.sleep(2**attempt)
    raise RuntimeError("向量API调用失败")


def unit_vector(vector: list[float]) -> list[float]:
    magnitude = math.sqrt(sum(value * value for value in vector))
    if magnitude == 0:
        return vector
    return [value / magnitude for value in vector]


def cosine_similarity(left: list[float], right: list[float]) -> float:
    if len(left) != len(right):
        raise ValueError(f"向量维度不一致：{len(left)} != {len(right)}")
    return sum(left_value * right_value for left_value, right_value in zip(left, right))


def source_hash(pages: list[dict], embedding_config: dict) -> str:
    relevant = [
        {
            "page_id": page["page_id"],
            "title": page.get("title", ""),
            "content": page.get("content", ""),
            "raw_content": page.get("raw_content", ""),
            "is_active": page.get("is_active", 1),
        }
        for page in pages
    ]
    payload = json.dumps(
        {"pages": relevant, "embedding": embedding_config},
        ensure_ascii=False,
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def build_vector_index(pages: list[dict], config: dict) -> dict:
    embedding_config = config["embedding"]
    active_pages = [page for page in pages if int(page.get("is_active", 1)) == 1]
    text_records: list[dict] = []
    for page in active_pages:
        page_id = int(page["page_id"])
        summary = f"{page.get('title', '')}\n{page.get('content', '')}".strip()
        text_records.append({"page_id": page_id, "kind": "summary", "chunk_index": None, "text": summary})
        chunks = split_raw_content(
            str(page.get("raw_content", "")),
            int(embedding_config["chunk_chars"]),
            int(embedding_config["chunk_overlap_chars"]),
        )
        for chunk_index, chunk in enumerate(chunks):
            text_records.append(
                {"page_id": page_id, "kind": "raw_chunk", "chunk_index": chunk_index, "text": chunk}
            )

    vectors: list[list[float]] = []
    all_texts = [record["text"] for record in text_records]
    completed = 0
    for batch in batched(all_texts, int(embedding_config["batch_size"])):
        batch_vectors = request_embeddings(batch, embedding_config)
        vectors.extend(unit_vector(vector) for vector in batch_vectors)
        completed += len(batch)
        print(f"向量索引进度：{completed}/{len(all_texts)}", file=sys.stderr)

    entries: dict[str, dict] = {}
    for record, vector in zip(text_records, vectors):
        page_key = str(record["page_id"])
        page_entry = entries.setdefault(page_key, {"summary_vector": None, "raw_chunks": []})
        if record["kind"] == "summary":
            page_entry["summary_vector"] = vector
        else:
            page_entry["raw_chunks"].append(
                {
                    "chunk_index": record["chunk_index"],
                    "text": record["text"],
                    "vector": vector,
                }
            )

    index = {
        "metadata": {
            "model": embedding_config["model"],
            "dimension": embedding_config["dimension"],
            "source_hash": source_hash(pages, embedding_config),
            "page_count": len(active_pages),
            "vector_count": len(text_records),
            "chunk_chars": embedding_config["chunk_chars"],
            "chunk_overlap_chars": embedding_config["chunk_overlap_chars"],
        },
        "pages": entries,
    }
    write_json(CACHE_PATH, index)
    return index


def load_or_build_index(pages: list[dict], config: dict, rebuild: bool) -> dict:
    expected_hash = source_hash(pages, config["embedding"])
    if not rebuild and CACHE_PATH.exists():
        index = load_json(CACHE_PATH)
        metadata = index.get("metadata", {})
        if (
            metadata.get("source_hash") == expected_hash
            and metadata.get("model") == config["embedding"]["model"]
            and int(metadata.get("dimension", -1)) == int(config["embedding"]["dimension"])
        ):
            return index
    return build_vector_index(pages, config)


def result_record(page: dict, score_name: str, score: float, rank: int, **extra) -> dict:
    result = {
        "rank": rank,
        "page_id": int(page["page_id"]),
        "title": page.get("title", ""),
        "url": page.get("url", ""),
        "answer_mode": page.get("answer_mode", ""),
        score_name: round(score, 6),
    }
    result.update(extra)
    return result


def merge_candidate_results(
    title_results: list[dict], keyword_results: list[dict], vector_results: list[dict], config: dict
) -> list[dict]:
    selection = config["candidate_selection"]
    selected_title = title_results[: int(selection["title_top_k"])]
    selected_keyword = [
        result
        for result in keyword_results
        if result.get("evidence_type") == "strong_lexical_evidence"
    ][: int(selection["keyword_top_k"])]
    selected_vector = vector_results[: int(selection["vector_top_k"])]

    exact_title_results = [
        result for result in selected_title if result.get("match_type") == "exact_title_match"
    ]
    source_groups = (
        ("title", exact_title_results),
        ("vector", selected_vector),
        ("title", selected_title),
        ("keyword", selected_keyword),
    )

    merged: dict[int, dict] = {}
    ordered_page_ids: list[int] = []
    for channel, results in source_groups:
        for result in results:
            page_id = int(result["page_id"])
            if page_id not in merged:
                merged[page_id] = {
                    "page_id": page_id,
                    "title": result.get("title", ""),
                    "url": result.get("url", ""),
                    "answer_mode": result.get("answer_mode", ""),
                    "is_exact_title_pinned": False,
                    "channel_evidence": {},
                }
                ordered_page_ids.append(page_id)

            entry = merged[page_id]
            if channel == "title":
                entry["channel_evidence"]["title"] = {
                    "rank": result["rank"],
                    "raw_score": result["title_score"],
                    "match_type": result.get("match_type", ""),
                    "evidence": result.get("evidence", []),
                }
                if result.get("match_type") == "exact_title_match":
                    entry["is_exact_title_pinned"] = True
            elif channel == "keyword":
                entry["channel_evidence"]["keyword"] = {
                    "rank": result["rank"],
                    "raw_score": result["keyword_score"],
                    "evidence_type": result.get("evidence_type", ""),
                    "matched_phrase": result.get("matched_phrase", ""),
                    "matched_alphanumeric_terms": result.get("matched_alphanumeric_terms", []),
                    "evidence": result.get("evidence", []),
                }
            else:
                entry["channel_evidence"]["vector"] = {
                    "rank": result["rank"],
                    "raw_score": result["vector_score"],
                }

    return [
        {"pre_rerank_position": position, **merged[page_id]}
        for position, page_id in enumerate(ordered_page_ids, start=1)
    ]


def search(query: str, pages: list[dict], config: dict, index: dict, top: int) -> dict:
    active_pages = [page for page in pages if int(page.get("is_active", 1)) == 1]
    bm25 = BigramBM25(active_pages, float(config["keyword"]["k1"]), float(config["keyword"]["b"]))

    title_scored = [
        (page, title_match_details(query, str(page.get("title", "")))) for page in active_pages
    ]
    title_scored = [item for item in title_scored if item[1]["similarity"] > 0]
    title_scored.sort(key=lambda item: (-item[1]["similarity"], int(item[0]["page_id"])))

    keyword_scored = [(page, bm25.score(query, position)) for position, page in enumerate(active_pages)]
    keyword_scored = [item for item in keyword_scored if item[1] > 0]
    keyword_scored.sort(key=lambda item: (-item[1], int(item[0]["page_id"])))

    query_vector = unit_vector(request_embeddings([query], config["embedding"])[0])
    vector_scored: list[tuple[dict, float, float, float, int | None, str]] = []
    summary_weight = float(config["embedding"]["summary_weight"])
    chunk_weight = float(config["embedding"]["best_raw_chunk_weight"])
    for page in active_pages:
        entry = index["pages"][str(page["page_id"])]
        if entry["summary_vector"] is not None and len(entry["summary_vector"]) != int(config["embedding"]["dimension"]):
            raise ValueError(f"页面{page['page_id']}缓存的页面概括向量维度不符合配置")
        summary_similarity = cosine_similarity(query_vector, entry["summary_vector"])
        best_chunk_similarity = None
        best_chunk_index = None
        best_chunk_text = ""
        for chunk in entry["raw_chunks"]:
            similarity = cosine_similarity(query_vector, chunk["vector"])
            if best_chunk_index is None or similarity > best_chunk_similarity:
                best_chunk_similarity = similarity
                best_chunk_index = int(chunk["chunk_index"])
                best_chunk_text = chunk["text"]
        best_chunk_similarity = best_chunk_similarity if best_chunk_similarity is not None else 0.0
        vector_score_value = summary_weight * summary_similarity + chunk_weight * best_chunk_similarity
        vector_scored.append(
            (
                page,
                vector_score_value,
                summary_similarity,
                best_chunk_similarity,
                best_chunk_index,
                best_chunk_text,
            )
        )
    vector_scored.sort(key=lambda item: (-item[1], int(item[0]["page_id"])))

    title_results = [
        result_record(
            page,
            "title_score",
            details["similarity"],
            rank,
            match_type=details["match_type"],
            evidence=details["evidence"],
        )
        for rank, (page, details) in enumerate(title_scored[:top], start=1)
    ]
    keyword_results = [
        result_record(
            page,
            "keyword_score",
            score,
            rank,
            **keyword_evidence(
                query,
                str(page.get("raw_content", "")),
                int(config["keyword"]["minimum_exact_phrase_chars"]),
            ),
        )
        for rank, (page, score) in enumerate(keyword_scored[:top], start=1)
    ]
    vector_results = [
        result_record(
            page,
            "vector_score",
            score,
            rank,
            summary_similarity=round(summary_similarity, 6),
            best_raw_chunk_similarity=round(chunk_similarity, 6),
            best_chunk_index=chunk_index,
            best_chunk_preview=re.sub(r"\s+", " ", chunk_text)[:180],
        )
        for rank, (page, score, summary_similarity, chunk_similarity, chunk_index, chunk_text) in enumerate(
            vector_scored[:top], start=1
        )
    ]

    return {
        "query": query,
        "top_k": top,
        "combined_ranking": None,
        "title_top10": title_results,
        "keyword_top10": keyword_results,
        "vector_top10": vector_results,
        "candidate_pool": merge_candidate_results(
            title_results, keyword_results, vector_results, config
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="北京大学图书馆页面级三路独立检索基线")
    parser.add_argument("query", nargs="?", help="用户问题；仅构建索引时可省略")
    parser.add_argument("--top", type=int, default=None, help="每条检索通道返回数量")
    parser.add_argument("--build-index", action="store_true", help="建立或重建向量索引")
    parser.add_argument("--output", type=Path, help="将检索结果保存为JSON")
    args = parser.parse_args()

    config = load_json(CONFIG_PATH)
    data = load_json(ROOT / config["data_file"])
    pages = data["pages"]
    index = load_or_build_index(pages, config, args.build_index)
    if not args.query:
        print(json.dumps(index["metadata"], ensure_ascii=False, indent=2))
        return 0

    top = args.top or int(config["result_top_k"])
    result = search(args.query, pages, config, index, top)
    if args.output:
        write_json(args.output, result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
