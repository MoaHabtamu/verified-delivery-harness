"""Local stand-in for the Sim Hours relay MCP server (`/api/mcp/relay`).

The tool names, kinds and limits are from the brief. The item layout is this repository's guess; the tests
run several layouts, because the brief does not give one.
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

TOOLS = {
    "endpoint_inbox_next": {"wait_s": {"type": "integer"}},
    "endpoint_inbox_ack": {"message_id": {"type": "string"}},
    "endpoint_reply": {"message_id": {"type": "string"}, "output": {"type": "object"}, "error": {"type": "string"}},
    "run_webhook_send": {"run_id": {"type": "string"}, "type": {"type": "string"}, "data": {"type": "object"}},
}


class MockRelay:
    key = "swrelay.v1.agent.token"

    def __init__(self, reoffer_s: float = 30.0) -> None:
        self.reoffer_s = reoffer_s
        self.replies: dict[str, list[dict[str, Any]]] = {}
        self.acks: list[str] = []
        self.sent_events: list[dict[str, Any]] = []
        self.max_waiting = 0
        self.drop_next_ack_answer = False
        self._waiting = 0
        self._items: dict[str, dict[str, Any]] = {}
        self._offered_at: dict[str, float] = {}
        self._cond = threading.Condition()

    def put(self, item: dict[str, Any]) -> None:
        with self._cond:
            self._items[item["message_id"]] = item
            self._offered_at.pop(item["message_id"], None)
            self._cond.notify_all()

    def wait_reply(self, message_id: str, count: int = 1, timeout: float = 30.0) -> dict[str, Any]:
        with self._cond:
            ok = self._cond.wait_for(lambda: len(self.replies.get(message_id, [])) >= count, timeout)
            assert ok, f"no reply {count} for {message_id}"
            return self.replies[message_id][count - 1]

    def _next_ready(self) -> dict[str, Any] | None:
        for mid, item in self._items.items():
            if time.monotonic() - self._offered_at.get(mid, -1e9) >= self.reoffer_s:
                self._offered_at[mid] = time.monotonic()
                return item
        return None

    def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        unknown = set(args) - set(TOOLS[name])
        if unknown:
            raise RuntimeError(f"invalid_args: {unknown}")
        with self._cond:
            if name == "endpoint_inbox_next":
                assert 0 <= args["wait_s"] <= 25
                self._waiting += 1
                self.max_waiting = max(self.max_waiting, self._waiting)
                deadline = time.monotonic() + min(args["wait_s"], 1.0)  # shortened so tests stop quickly
                try:
                    while (item := self._next_ready()) is None and time.monotonic() < deadline:
                        self._cond.wait(0.05)
                finally:
                    self._waiting -= 1
                return {"item": item}
            if name == "endpoint_inbox_ack":
                self.acks.append(args["message_id"])
                if self._items.pop(args["message_id"], None) is None:
                    raise RuntimeError("already_acked")
                return {"ok": True}
            if name == "endpoint_reply":
                assert ("output" in args) != ("error" in args)
                self.replies.setdefault(args["message_id"], []).append(args)
                self._cond.notify_all()
                return {"ok": True}
            self.sent_events.append(args)
            return {"ok": True}

    def start(self) -> "MockRelay":
        relay = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.headers.get("Authorization") != f"Bearer {relay.key}" or self.path != "/api/mcp/relay":
                    self.send_response(401)
                    self.end_headers()
                    return
                method, result = body.get("method"), {}
                if method == "tools/list":
                    result = {
                        "tools": [
                            {"name": n, "inputSchema": {"type": "object", "properties": p}} for n, p in TOOLS.items()
                        ]
                    }
                elif method == "tools/call":
                    try:
                        result = {"structuredContent": relay.call(body["params"]["name"], body["params"]["arguments"])}
                    except Exception as exc:
                        result = {"isError": True, "content": [{"type": "text", "text": str(exc)}]}
                    if body["params"]["name"] == "endpoint_inbox_ack" and relay.drop_next_ack_answer:
                        relay.drop_next_ack_answer = False
                        self.connection.close()  # claimed, but the answer is lost
                        return
                raw = json.dumps({"jsonrpc": "2.0", "id": body.get("id"), "result": result}).encode()
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                except OSError:
                    pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
