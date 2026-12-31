from __future__ import annotations

import asyncio
import socket
import threading
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Self

import httpx2
from django.core.handlers.asgi import ASGIHandler


class DyingServer(ThreadingHTTPServer):
    """The test project's MCP server on a real port, until it dies: every connection is cut.
    `die_on` cuts the request whose body holds it. `hold_close` answers as an older server, which
    opens a session, and leaves the request that ends it waiting."""

    daemon_threads = True

    def __init__(self, *, die_on: bytes | None = None, hold_close: bool = False) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.die_on = die_on
        self.dead = False
        self.hold_close = hold_close
        self.closing = threading.Event()
        self.released = threading.Event()
        self.handlers: list[_Handler] = []
        self._thread = threading.Thread(target=self.serve_forever, args=(0.01,))

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, *args: Any) -> None:
        self.die()
        self._thread.join()

    def die(self) -> None:
        if self.dead:
            return
        self.dead = True
        self.released.set()
        self.shutdown()
        self.server_close()
        for handler in self.handlers:
            handler.close_connection = True
            with suppress(OSError):
                handler.connection.shutdown(socket.SHUT_RDWR)

    def transport(self) -> httpx2.AsyncBaseTransport:
        """Connects here over TCP, whatever address the URL was pinned to."""
        return _ToPort(self.server_address[1])

    def handle_error(self, request: Any, client_address: Any) -> None:
        """A handler whose connection was cut has nothing to report."""


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: DyingServer

    def setup(self) -> None:
        super().setup()
        self.server.handlers.append(self)

    def log_message(self, format: str, *args: Any) -> None: ...

    def _relay(self) -> None:
        body = self.rfile.read(int(self.headers.get("content-length", 0)))
        if self.server.die_on is not None and self.server.die_on in body:
            self.server.die()
            return
        if self.server.hold_close and b"server/discover" in body:
            self.send_error(404)
            return
        answer = asyncio.run(self._answer(body))
        self.send_response(answer.status_code)
        for name, value in answer.headers.items():
            if name not in ("content-length", "transfer-encoding"):
                self.send_header(name, value)
        self.send_header("content-length", str(len(answer.content)))
        self.end_headers()
        self.wfile.write(answer.content)

    do_GET = do_POST = _relay

    def do_DELETE(self) -> None:
        self.server.closing.set()
        if self.server.hold_close:
            self.server.released.wait(60)
        self._relay()

    async def _answer(self, body: bytes) -> httpx2.Response:
        transport = httpx2.ASGITransport(app=ASGIHandler())
        async with httpx2.AsyncClient(transport=transport) as client:
            return await client.request(
                self.command,
                f"https://mcp.example.com{self.path}",
                content=body,
                headers=dict(self.headers.items()),
            )


class _ToPort(httpx2.AsyncHTTPTransport):
    def __init__(self, port: int) -> None:
        super().__init__()
        self.port = port

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        request.url = request.url.copy_with(scheme="http", host="127.0.0.1", port=self.port)
        return await super().handle_async_request(request)
