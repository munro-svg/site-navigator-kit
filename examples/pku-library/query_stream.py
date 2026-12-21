from __future__ import annotations

import json
import re
import select
import socket
import threading
import uuid
from http.client import HTTPException
from urllib.request import urlopen

from rerank_candidates import model_request


class ClientDisconnected(Exception):
    pass


class StreamInterrupted(Exception):
    pass


class QueryStream:
    def __init__(self, handler):
        self.handler = handler
        self.request_id = str(uuid.uuid4())
        self.sequence = 0
        self.has_text = False

    def check(self):
        if select.select([self.handler.connection], [], [], 0)[0]:
            raise ClientDisconnected()

    def watch_disconnect(self, upstream, finished):
        while not finished.wait(0.15):
            try:
                self.check()
            except (ClientDisconnected, OSError, ValueError):
                if not finished.is_set():
                    try:
                        upstream.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                return

    def send(self, event: str, **fields):
        self.check()
        self.sequence += 1
        packet = dict(type=event, request_id=self.request_id, seq=self.sequence, **fields)
        raw = (json.dumps(packet, ensure_ascii=False) + "\n").encode("utf-8")
        try:
            self.handler.wfile.write(raw)
            self.handler.wfile.flush()
        except OSError as error:
            raise ClientDisconnected() from error
        if event == "delta":
            self.has_text = True


TEXT_PREFIX = re.compile(r'"text"\s*:\s*"((?:[^"\\]|\\(?:u[0-9a-fA-F]{4}|["\\/bfnrt]))*)')


def visible_text(buffer: str) -> str:
    parts = []
    for match in TEXT_PREFIX.finditer(buffer):
        text = json.loads('"' + match[1] + '"')
        if text and 0xD800 <= ord(text[-1]) <= 0xDBFF:
            text = text[:-1]
        if text:
            parts.append(text)
    return "\n\n".join(parts)


def read_model_events(lines, stream):
    buffer = ""
    shown = ""
    for line in lines:
        stream.check()
        if not line.startswith(b"data:"):
            continue
        data = line[5:].strip()
        if data == b"[DONE]":
            return json.loads(buffer)
        chunk = json.loads(data)
        if "error" in chunk:
            raise StreamInterrupted()
        if not chunk.get("choices"):
            continue
        choice = chunk["choices"][0]
        if choice.get("finish_reason") not in (None, "stop"):
            raise StreamInterrupted()
        part = choice["delta"].get("content")
        if not part:
            continue
        buffer += part
        if len(buffer) > 64000:
            raise StreamInterrupted()
        preview = visible_text(buffer)
        if not preview.startswith(shown):
            raise StreamInterrupted()
        if len(preview) > len(shown):
            stream.send("delta", text=preview[len(shown):])
            shown = preview
    raise StreamInterrupted()


def stream_answer(messages: list[dict], config: dict, stream):
    stream.check()
    request = model_request(messages, config, streaming=True)
    try:
        with urlopen(request, timeout=45) as response:
            finished = threading.Event()
            upstream = getattr(getattr(response.fp, "raw", None), "_sock", None)
            if upstream is not None:
                threading.Thread(target=stream.watch_disconnect, args=(upstream, finished),
                                 daemon=True).start()
            try:
                return read_model_events(response, stream)
            finally:
                finished.set()
    except (OSError, HTTPException, KeyError, ValueError, IndexError, TypeError, AttributeError,
            StreamInterrupted) as error:
        stream.check()
        if stream.has_text:
            raise StreamInterrupted() from error
        raise RuntimeError("生成连接中断") from error
