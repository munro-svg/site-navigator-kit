"""Local feedback for completed answers. Legacy JSONL records stay separate."""

import hashlib
import json
import re
import secrets
import sqlite3
import threading
import time
from collections import OrderedDict
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

RETENTION_DAYS = 30
CHANNELS = ("title", "keyword", "vector")
SENSITIVE = re.compile(
    r"https?://\S+|[\w.+-]+@[\w.-]+\.\w+|(?:\+?\d[ -]?){7,}[xX]?|"
    r"(?:密钥|密码|学号|工号|姓名|手机号|身份证号?|借书证号|api[_ -]?key|token|bearer)\s*[是为:：=]?\s*[^\s，。；,;]+|"
    r"(?:sk-|[a-z0-9_-]{24})[a-z0-9_.-]+", re.I
)


def redact(value, limit):
    if not isinstance(value, str):
        raise ValueError("反馈文字格式不正确")
    return SENSITIVE.sub("[已隐藏]", value.strip())[:limit]


def ids(items):
    return list(dict.fromkeys(item["page_id"] for item in items if type(item.get("page_id")) is int))


def retrieval_trace(ranked):
    channels = {name: [] for name in CHANNELS}
    for item in ranked.get("candidate_pool", []):
        for name, evidence in item.get("channel_evidence", {}).items():
            if name in channels:
                channels[name].append({"page_id": item["page_id"], "rank": evidence["rank"]})
    for rows in channels.values():
        rows.sort(key=lambda row: row["rank"])
    return {"channels": channels, "selected_ids": ids(ranked["final_results"])}


def diagnostics(result):
    trace = result.pop("_feedback_trace", {})
    answer = result.get("answer") or result.get("clarification") or "\n".join(
        page.get("response_text") or page.get("title", "") for page in result.get("results", [])
    )
    return {
        "query": redact(result.get("query", ""), 300),
        "answer": redact(answer, 800),
        "channels": trace.get("channels", {name: [] for name in CHANNELS}),
        "selected_ids": trace.get("selected_ids", ids(result.get("results", []))),
        "citation_ids": ids(result.get("sources", [])),
        "read_status": result.get("live", {}).get("status", "not_requested"),
        "answer_status": result.get("answer_status", "unknown"),
        "fallback_used": bool(result.get("fallback_used")),
        "fallback_code": (result.get("fallback_reason") or {}).get("code"),
    }


def legacy_records(path: Path):
    if not path.exists():
        return
    with path.open(encoding="utf-8-sig") as handle:
        for line in handle:
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(record, dict):
                origin = "legacy_round" if record.get("request_id") else "legacy_page"
                yield dict(record, origin=origin, eligible=False)


class RecentAnswers:
    def __init__(self):
        self.entries = OrderedDict()
        self.lock = threading.Lock()

    def expire(self):
        while self.entries and next(iter(self.entries.values()))[0] <= time.monotonic():
            self.entries.popitem(last=False)

    def remember(self, result):
        try:
            snapshot = diagnostics(result)
            sources = ids(result.get("sources") or result.get("results") or [])
        except (AttributeError, TypeError, KeyError, ValueError):
            result.pop("_feedback_trace", None)
            return
        with self.lock:
            self.expire()
            self.entries[result["request_id"]] = (time.monotonic() + 1800, snapshot, sources)
            if len(self.entries) > 256:
                self.entries.popitem(last=False)

    def attach(self, record):
        with self.lock:
            self.expire()
            entry = self.entries.get(record["request_id"])
        if entry:
            record["source_ids"] = entry[2]
        if record["feedback_type"] == "not_helpful":
            record["diagnostics"] = entry[1] if entry else {"status": "unavailable"}


class FeedbackStore:
    def __init__(self, path):
        self.path = Path(path)

    def connect(self):
        database = sqlite3.connect(self.path, timeout=4)
        database.row_factory = sqlite3.Row
        database.execute("PRAGMA secure_delete = ON")
        database.execute("""
            CREATE TABLE IF NOT EXISTS feedback (
                request_id TEXT PRIMARY KEY, owner_hash TEXT NOT NULL,
                revision INTEGER NOT NULL, changed_at TEXT NOT NULL, record TEXT
            )
        """)
        return database

    def expire(self, database):
        deadline = datetime.now(timezone.utc) - timedelta(days=RETENTION_DAYS)
        database.execute("DELETE FROM feedback WHERE changed_at <= ?", (deadline.isoformat(),))

    def cleanup(self):
        if self.path.exists():
            with closing(self.connect()) as database, database:
                self.expire(database)

    def active(self, *, negative_only=False):
        if not self.path.exists():
            return []
        with closing(self.connect()) as database, database:
            self.expire(database)
            rows = database.execute("SELECT record FROM feedback WHERE record IS NOT NULL ORDER BY changed_at")
            records = [json.loads(row["record"]) for row in rows]
        return [item for item in records if not negative_only or item["feedback_type"] == "not_helpful"]

    def apply(self, payload, record):
        request_id = payload.get("request_id")
        key = payload.get("feedback_key")
        expected = payload.get("revision")
        if not isinstance(request_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", request_id):
            raise ValueError("请求编号错误")
        if not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{32,64}", key):
            raise ValueError("缺少本次评价凭据")
        if type(expected) is not int or expected < 0:
            raise ValueError("评价版本错误")
        owner = hashlib.sha256(key.encode()).hexdigest()
        with closing(self.connect()) as database, database:
            database.execute("BEGIN IMMEDIATE")
            self.expire(database)
            row = database.execute("SELECT * FROM feedback WHERE request_id=?", (request_id,)).fetchone()
            if row and not secrets.compare_digest(row["owner_hash"], owner):
                raise ValueError("评价凭据不匹配")
            revision = row["revision"] if row else 0
            current = json.loads(row["record"]) if row and row["record"] else None
            if expected == revision and (current is None) != (record is None):
                revision += 1
                current = record
                database.execute("""
                    INSERT OR REPLACE INTO feedback VALUES (?, ?, ?, ?, ?)
                """, (request_id, owner, revision, datetime.now(timezone.utc).isoformat(),
                      json.dumps(current, ensure_ascii=False) if current else None))
            return {"ok": True, "revision": revision,
                    "feedback_type": current["feedback_type"] if current else None,
                    "feedback_id": current["feedback_id"] if current else None}
