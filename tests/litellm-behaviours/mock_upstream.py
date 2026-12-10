"""Fake upstream servers for the LiteLLM behaviour tests.

One process plays several servers. Docker network aliases point every name at this
container, and the Host header decides how a request is answered:

- ``mock-openai``: an OpenAI-compatible chat model that always answers 200.
- ``good``: a KServe Open Inference Protocol v2 server that always answers 200.
- ``bad503``, ``bad400``, ``bad404``: KServe servers that always answer with that status.

Every request is recorded. ``GET /_log`` returns the records and ``POST /_reset`` clears them.
"""

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

RECORDS: list[dict[str, object]] = []
LOCK = threading.Lock()
FAILING = {"bad503": 503, "bad400": 400, "bad404": 404}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def setup(self) -> None:
        super().setup()
        # Without this, small replies wait on Nagle's algorithm and delayed ACKs (about 40 ms).
        self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    def _send(self, status: int, payload: object) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _host(self) -> str:
        return (self.headers.get("host") or "").split(":")[0]

    def _handle(self) -> None:
        length = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(length) if length else b""
        if self.path == "/_log":
            with LOCK:
                self._send(200, list(RECORDS))
            return
        if self.path == "/_reset":
            with LOCK:
                RECORDS.clear()
            self._send(200, {"reset": True})
            return
        host = self._host()
        with LOCK:
            RECORDS.append(
                {
                    "host": host,
                    "method": self.command,
                    "path": self.path,
                    "marker": self.headers.get("x-provider-config-marker"),
                    "body_bytes": len(body),
                }
            )
        if host in FAILING:
            self._send(FAILING[host], {"error": f"{host} always fails"})
        elif host == "mock-openai":
            self._send(
                200,
                {
                    "id": "chatcmpl-mock",
                    "object": "chat.completion",
                    "created": 0,
                    "model": "gpt-mock",
                    "choices": [
                        {"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}
                    ],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4},
                },
            )
        else:
            self._send(
                200,
                {
                    "model_name": self.path.split("/")[3] if self.path.startswith("/v2/models/") else "",
                    "outputs": [{"name": "out", "shape": [1], "datatype": "FP32", "data": [1.0]}],
                    "served_by": host,
                },
            )

    def do_GET(self) -> None:
        self._handle()

    def do_POST(self) -> None:
        self._handle()

    def log_message(self, *args: object) -> None:
        pass


ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
