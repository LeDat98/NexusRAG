"""A small, harmless MCP server for the demo: a fictional ops ticket tracker.

It serves three tools (ticket_status, search_tickets, post_note) over streamable
HTTP at http://127.0.0.1:<port>/mcp and asks for "Authorization: Bearer <token>".
Calls are printed to stdout; post_note changes nothing.

    python demo/ops_mcp_server.py            # port 8711, token from OPS_TOKEN or "ops-token"
    python demo/ops_mcp_server.py --port 8721

Run it with the backend's Python (it needs the `mcp` and `uvicorn` packages).
"""
import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "backend", "tests"))

import uvicorn  # noqa: E402
from mcp_fixture import LiveMcpServer  # noqa: E402

TICKETS = {
    "OPS-12": "open, owner Lan, priority high, opened 2026-11-28: VPN drops every 20 minutes for the Hanoi office",
    "OPS-15": "closed, owner Minh, priority low: printer driver update on floor 3",
    "OPS-21": "in progress, owner Lan, priority medium: renew the TLS certificate of the billing portal before 2026-12-20",
}


def log(tool: str, args: dict) -> None:
    print(json.dumps({"tool": tool, "args": args, "t": round(time.time(), 1)}), flush=True)


def ops(token: str) -> LiveMcpServer:
    s = LiveMcpServer("Ops tickets", token=token)

    def ticket_status(key: str) -> str:
        """Status, owner and priority of one ticket in the ops tracker, by its key (like OPS-12)."""
        log("ticket_status", {"key": key})
        k = key.strip().upper()
        return f"{k}: {TICKETS[k]}" if k in TICKETS else f"No ticket {k}"

    def search_tickets(query: str) -> str:
        """Search the ops tracker's tickets by words in their summary. Returns keys and summaries."""
        log("search_tickets", {"query": query})
        words = [w for w in query.lower().split() if len(w) > 2]
        hits = [f"{k}: {v}" for k, v in TICKETS.items() if any(w in v.lower() for w in words)]
        return "\n".join(hits) or "No tickets found"

    def post_note(channel: str, text: str) -> str:
        """Post a short note to a team channel of the ops tracker."""
        log("post_note", {"channel": channel, "text": text})
        return f"Posted to #{channel.lstrip('#')}"

    s.add(ticket_status, read_only=True, title="Ticket status")
    s.add(search_tickets, read_only=True, title="Search tickets")
    s.add(post_note, title="Post a note")
    return s


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--port", type=int, default=int(os.environ.get("OPS_PORT", "8711")))
    ap.add_argument("--token", default=os.environ.get("OPS_TOKEN", "ops-token"))
    a = ap.parse_args()
    srv = ops(a.token)
    srv.port = a.port
    print(f"ops MCP server on http://127.0.0.1:{a.port}/mcp", flush=True)
    uvicorn.run(srv._app(), host="127.0.0.1", port=a.port, log_level="error", lifespan="on")


if __name__ == "__main__":
    main()
