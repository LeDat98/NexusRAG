"""
A real MCP server (Streamable HTTP, the official SDK) on a free local port,
for tests and evals. Tools can be added, changed and removed while it runs,
and every call it receives is recorded.
"""
from __future__ import annotations

import inspect
import socket
import threading
import time
from typing import Callable

import uvicorn
from mcp.server import MCPServer
from mcp.types import ToolAnnotations


class LiveMcpServer:
    def __init__(self, name: str = "Ops", *, token: str | None = None):
        self.mcp = MCPServer(name)
        self.token = token
        self.received: list[tuple[str, dict]] = []
        self.requests = 0
        self._server: uvicorn.Server | None = None
        self.port = 0

    # -- tools ---------------------------------------------------------------
    def add(self, fn: Callable, *, name: str | None = None, description: str | None = None,
            read_only: bool | None = None, title: str | None = None) -> None:
        tool_name = name or fn.__name__

        def wrapped(**kwargs):
            self.received.append((tool_name, dict(kwargs)))
            return fn(**kwargs)
        wrapped.__signature__ = inspect.signature(fn)  # keep the input schema
        wrapped.__annotations__ = dict(fn.__annotations__)
        wrapped.__name__ = tool_name
        ann = ToolAnnotations(read_only_hint=read_only) if read_only is not None else None
        self.mcp.add_tool(wrapped, name=tool_name, title=title,
                          description=description if description is not None else (fn.__doc__ or ""),
                          annotations=ann)

    def remove(self, name: str) -> None:
        self.mcp.remove_tool(name)

    def replace(self, fn: Callable, **kw) -> None:
        self.remove(kw.get("name") or fn.__name__)
        self.add(fn, **kw)

    # -- server --------------------------------------------------------------
    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/mcp"

    def _app(self):
        inner = self.mcp.streamable_http_app()
        outer = self

        async def app(scope, receive, send):
            if scope["type"] == "http":
                outer.requests += 1
                if outer.token is not None:
                    headers = dict(scope.get("headers") or [])
                    if headers.get(b"authorization", b"").decode() != f"Bearer {outer.token}":
                        await send({"type": "http.response.start", "status": 401,
                                    "headers": [(b"content-type", b"text/plain")]})
                        await send({"type": "http.response.body", "body": b"unauthorized"})
                        return
            await inner(scope, receive, send)
        return app

    def start(self) -> "LiveMcpServer":
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        self.port = s.getsockname()[1]
        s.close()
        config = uvicorn.Config(self._app(), host="127.0.0.1", port=self.port, log_level="error", lifespan="on")
        self._server = uvicorn.Server(config)
        threading.Thread(target=self._server.run, daemon=True).start()
        deadline = time.monotonic() + 10
        while not self._server.started:
            if time.monotonic() > deadline:
                raise RuntimeError("MCP test server did not start")
            time.sleep(0.02)
        return self

    def stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
            time.sleep(0.05)


def ops_server(token: str | None = None) -> LiveMcpServer:
    """The tools used across tests: a ticket lookup and a note writer."""
    srv = LiveMcpServer("Ops", token=token)

    def ticket_status(key: str) -> str:
        """Status of a support ticket, by its key (for example OPS-12)."""
        return {"OPS-12": "OPS-12: open, owner Lan, priority high"}.get(key, f"{key}: not found")

    def post_note(channel: str, text: str) -> str:
        """Post a note to a team channel."""
        return f"posted to {channel}"

    srv.add(ticket_status, read_only=True)
    srv.add(post_note, read_only=False)
    return srv
