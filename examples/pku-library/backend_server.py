from __future__ import annotations

import argparse
import json
import threading
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from conversation import MAX_IDENTITY_CHARS, MAX_QUERY_CHARS
from feedback_analysis import FeedbackAnalysis
from feedback_store import FeedbackStore, RecentAnswers, redact
from query_mvp import run_query
from query_stream import ClientDisconnected, QueryStream, StreamInterrupted
from search_baseline import ROOT


HOST = "127.0.0.1"
PORT = 18765
FEEDBACK_PATH = ROOT / "mvp_feedback.jsonl"
FEEDBACK_STORE = FeedbackStore(ROOT / "round_feedback.sqlite3")
RECENT_ANSWERS = RecentAnswers()
ANALYSIS = FeedbackAnalysis(FEEDBACK_STORE)
MAX_BODY_BYTES = 32 * 1024


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_json_body(handler: BaseHTTPRequestHandler) -> dict[str, Any]:
    content_length = int(handler.headers.get("Content-Length", "0"))
    if content_length <= 0 or content_length > MAX_BODY_BYTES:
        raise ValueError("请求体为空或超过大小限制")
    raw_body = handler.rfile.read(content_length)
    try:
        value = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("请求体必须是UTF-8编码的JSON") from error
    if not isinstance(value, dict):
        raise ValueError("JSON顶层必须是对象")
    return value


def validate_query_payload(payload: dict[str, Any]) -> tuple[str, str | None]:
    query = payload.get("query")
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query必须是非空字符串")
    query = query.strip()
    if len(query) > MAX_QUERY_CHARS:
        raise ValueError(f"query不能超过{MAX_QUERY_CHARS}个字符")

    identity = payload.get("identity")
    if identity is not None:
        if not isinstance(identity, str):
            raise ValueError("identity必须是字符串或null")
        identity = identity.strip() or None
        if identity and len(identity) > MAX_IDENTITY_CHARS:
            raise ValueError(f"identity不能超过{MAX_IDENTITY_CHARS}个字符")
    return query, identity


FEEDBACK_REASONS = {
    "页面不相关", "回答不准确", "回答不够详细", "信息已经过时",
    "链接或页面无法访问", "没有理解我的问题", "其他",
}


def validate_round_feedback(payload: dict[str, Any]) -> dict[str, Any]:
    request_id = payload.get("request_id")
    if not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 80:
        raise ValueError("缺少有效的请求编号")
    sources = payload.get("source_ids")
    if not isinstance(sources, list) or len(sources) > 20 or any(type(item) is not int for item in sources):
        raise ValueError("来源编号格式错误")
    record = {
        "scope": "round",
        "feedback_id": str(uuid.uuid4()),
        "created_at": utc_now(),
        "request_id": request_id.strip(),
        "source_ids": list(dict.fromkeys(sources)),
        "feedback_type": payload["feedback_type"],
    }
    if record["feedback_type"] == "not_helpful":
        reasons = payload.get("reasons")
        if not isinstance(reasons, list) or not reasons or any(
            not isinstance(reason, str) or reason not in FEEDBACK_REASONS for reason in reasons
        ):
            raise ValueError("请至少选择一项有效原因")
        detail = payload.get("detail", "")
        if not isinstance(detail, str) or len(detail) > 500 or ("其他" in reasons and not detail.strip()):
            raise ValueError("请补充具体原因，限500字")
        record.update(reasons=list(dict.fromkeys(reasons)), detail=redact(detail, 500))
    return record


def validate_feedback_payload(payload: dict[str, Any]) -> dict[str, Any]:
    feedback_type = payload.get("feedback_type")
    if feedback_type not in ("helpful", "not_helpful"):
        raise ValueError("feedback_type必须是helpful或not_helpful")
    if "request_id" in payload:
        return validate_round_feedback(payload)
    query = payload.get("query")
    if not isinstance(query, str) or not query.strip() or len(query.strip()) > MAX_QUERY_CHARS:
        raise ValueError("query必须是长度合适的非空字符串")
    page_id = payload.get("page_id")
    if not isinstance(page_id, int) or isinstance(page_id, bool):
        raise ValueError("page_id必须是整数")
    record = {
        "feedback_id": str(uuid.uuid4()),
        "created_at": utc_now(),
        "feedback_type": feedback_type,
        "query": query.strip(),
        "page_id": page_id,
    }
    identity = payload.get("identity")
    if isinstance(identity, str) and identity.strip():
        record["identity"] = identity.strip()[:MAX_IDENTITY_CHARS]
    return record


def save_round_feedback(payload, store, recent):
    if payload.get("operation") == "undo":
        return store.apply(payload, None)
    if payload.get("operation") != "submit" or "request_id" not in payload:
        raise ValueError("无效评价操作")
    record = validate_feedback_payload(payload)
    record.update(origin="round_v7", version="0.3.0")
    if record["feedback_type"] == "not_helpful" and payload.get("deepseek_consent") is True:
        record.update(version="0.4.0", deepseek_consent=True)
    recent.attach(record)
    return store.apply(payload, record)


class ApiHandler(BaseHTTPRequestHandler):
    server_version = "PKULibraryMVP/1.0"

    def log_message(self, format: str, *args: Any) -> None:
        return

    def send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self) -> None:
        self.send_json(204, {})

    def do_GET(self) -> None:
        if self.path == "/":
            self.send_json(
                200,
                {
                    "service": "pku-library-mvp",
                    "message": "后端运行正常，请使用 /api/health 或 POST /api/query",
                    "endpoints": ["GET /api/health", "POST /api/query", "POST /api/query/stream", "POST /api/feedback", "POST /api/feedback/round"],
                },
            )
            return
        if self.path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        if self.path == "/api/health":
            self.send_json(200, {"ok": True, "service": "pku-library-mvp", "time": utc_now()})
            return
        self.send_json(404, {"error": {"code": "not_found", "message": "接口不存在"}})

    def do_POST(self) -> None:
        try:
            if self.headers.get_content_type() != "application/json":
                raise ValueError("请使用 JSON 请求")
            payload = parse_json_body(self)
            if self.path == "/api/query/stream":
                self.handle_stream(payload)
                return
            if self.path == "/api/query":
                self.handle_query(payload)
                return
            if self.path == "/api/feedback/round":
                state = save_round_feedback(payload, FEEDBACK_STORE, RECENT_ANSWERS)
                ANALYSIS.wake.set()
                self.send_json(200, state)
                return
            if self.path == "/api/feedback":
                self.handle_feedback(payload)
                return
            self.send_json(404, {"error": {"code": "not_found", "message": "接口不存在"}})
        except ValueError as error:
            self.send_json(400, {"error": {"code": "invalid_request", "message": str(error)}})
        except Exception:
            self.send_json(500, {"error": {"code": "internal_error", "message": "服务内部错误，请稍后重试"}})

    def handle_query(self, payload: dict[str, Any]) -> None:
        query, identity = validate_query_payload(payload)
        result = run_query(query, identity, payload.get("history", []))
        result["request_id"] = str(uuid.uuid4())
        RECENT_ANSWERS.remember(result)
        self.send_json(200, result)

    def handle_stream(self, payload: dict[str, Any]) -> None:
        query, identity = validate_query_payload(payload)
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store, no-transform")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()
        stream = QueryStream(self)
        try:
            stream.send("start")
            try:
                result = run_query(query, identity, payload.get("history", []), stream=stream)
            except ClientDisconnected:
                return
            except StreamInterrupted:
                stream.send("error", message="生成中断或引用无法核实，请重试。")
                return
            except Exception:
                stream.send("error", message="查询未完成，请重试。")
                return
            result["request_id"] = stream.request_id
            RECENT_ANSWERS.remember(result)
            if result.get("sources"):
                stream.send("sources", sources=result["sources"])
            stream.send("done", result=result)
        except ClientDisconnected:
            return

    def handle_feedback(self, payload: dict[str, Any]) -> None:
        record = validate_feedback_payload(payload)
        with FEEDBACK_PATH.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        self.send_json(201, {"ok": True, "feedback_id": record["feedback_id"]})


def maintain_feedback():
    stop = threading.Event()
    while not stop.wait(60):
        with RECENT_ANSWERS.lock:
            RECENT_ANSWERS.expire()
        FEEDBACK_STORE.cleanup()


def serve(host: str, port: int) -> None:
    httpd = ThreadingHTTPServer((host, port), ApiHandler)
    FEEDBACK_STORE.cleanup()
    threading.Thread(target=maintain_feedback, daemon=True).start()
    threading.Thread(target=ANALYSIS.worker, daemon=True, name="feedback-analysis").start()
    print(f"MVP后端已启动：http://{host}:{port}")
    print("接口：GET /api/health；POST /api/query；POST /api/query/stream；POST /api/feedback；POST /api/feedback/round")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n正在停止MVP后端")
    finally:
        ANALYSIS.stop.set()
        ANALYSIS.wake.set()
        httpd.server_close()


def main() -> int:
    parser = argparse.ArgumentParser(description="北京大学图书馆导航MVP后端")
    parser.add_argument("--host", default=HOST)
    parser.add_argument("--port", type=int, default=PORT)
    args = parser.parse_args()
    serve(args.host, args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
