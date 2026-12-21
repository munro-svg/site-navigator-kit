import http.client
import json
import socket
import threading
import unittest
from unittest.mock import Mock, patch

from backend_server import ApiHandler, ThreadingHTTPServer
from query_stream import ClientDisconnected, QueryStream, StreamInterrupted, read_model_events


def model_line(fragment):
    event = {"choices": [{"delta": {"content": fragment}}]}
    return b"data: " + json.dumps(event).encode() + b"\n"


class StreamingTests(unittest.TestCase):
    def test_incremental_json_and_split_escapes(self):
        stream = Mock()
        paragraphs = [{"text": '中文“借书”\n"续借"📚', "evidence_ids": ["68.1"]},
                      {"text": "第二段", "evidence_ids": ["64.1"]}]
        data = {"paragraphs": paragraphs}
        lines = [model_line(char) for char in json.dumps(data)]
        result = read_model_events([*lines, b"data: [DONE]\n"], stream)
        preview = "".join(call.kwargs["text"] for call in stream.send.call_args_list)
        self.assertEqual(result, data)
        self.assertEqual(preview, "\n\n".join(item["text"] for item in paragraphs))

    def test_truncated_stream_is_not_success(self):
        stream = Mock()
        with self.assertRaises(StreamInterrupted):
            read_model_events([model_line('{"paragraphs":[{"text":"已收到')], stream)
        stream.send.assert_called_once_with("delta", text="已收到")

    def test_disconnect_stops_model_iteration(self):
        client, server = socket.socketpair()
        self.addCleanup(server.close)
        self.addCleanup(client.close)
        stream = QueryStream(Mock(connection=server))
        client.close()
        with self.assertRaises(ClientDisconnected):
            read_model_events([model_line("late")], stream)

    def test_disconnect_during_model_pause_closes_upstream(self):
        client, server = socket.socketpair()
        upstream, provider = socket.socketpair()
        for connection in (client, server, upstream, provider):
            self.addCleanup(connection.close)
        stream = QueryStream(Mock(connection=server))
        finished = threading.Event()
        self.addCleanup(finished.set)
        watcher = threading.Thread(target=stream.watch_disconnect, args=(upstream, finished), daemon=True)
        watcher.start()
        client.close()
        provider.settimeout(2)
        self.assertEqual(provider.recv(1), b"")
        watcher.join(1)
        self.assertFalse(watcher.is_alive())

    def test_http_delivers_partial_answer_before_completion(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), ApiHandler)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        release = threading.Event()
        self.addCleanup(release.set)

        def answer(query, identity, history, *, stream):
            stream.send("progress", stage="generate")
            stream.send("delta", text="第一段")
            if not release.wait(4):
                raise StreamInterrupted()
            return {"answer": "第一段[1]", "sources": [{"number": 1}]}

        with patch("backend_server.run_query", side_effect=answer):
            conn = http.client.HTTPConnection(*server.server_address, timeout=5)
            self.addCleanup(conn.close)
            conn.request("POST", "/api/query/stream", json.dumps({"query": "借书"}), {"Content-Type": "application/json"})
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            events = [json.loads(response.readline()) for _ in range(3)]
            self.assertEqual(events[-1]["text"], "第一段")
            release.set()
            events.extend(json.loads(line) for line in response)
        self.assertEqual([event["type"] for event in events], ["start", "progress", "delta", "sources", "done"])
        self.assertEqual([event["seq"] for event in events], list(range(1, 6)))
        self.assertEqual({event["request_id"] for event in events}, {events[-1]["result"]["request_id"]})
