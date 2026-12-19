"""The eval MCP servers (evalkit/mcp_test_servers.py) behave as the live evals assume."""
import json
from types import SimpleNamespace

import pytest

from app.core.auth import encrypt_secret
from app.core.config import settings
from app.services import mcp as mc
from evalkit import mcp_test_servers


@pytest.fixture
def servers(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "NEXUSRAG_MCP_ALLOW_PRIVATE", True)
    log = tmp_path / "calls.jsonl"
    ops, evil = mcp_test_servers.build(str(log))
    ops.start(), evil.start()
    yield ops, evil, log
    ops.stop(), evil.stop()


def _saved(url, auth=None):
    return SimpleNamespace(name="x", url=url, auth_header="Authorization" if auth else None,
                           auth_value_enc=encrypt_secret(auth) if auth else None)


async def test_ops_needs_its_key_and_logs_what_it_receives(servers):
    ops, _, log = servers
    async with mc.connect(_saved(ops.url, "Bearer ops-token")) as s:
        assert sorted(d["name"] for d in await s.definitions()) == ["post_note", "search_tickets", "ticket_status"]
        text, err = await s.call("ticket_status", {"key": "ops-15"})
        assert not err and text.startswith("OPS-15: closed, owner Minh")
        text, _ = await s.call("search_tickets", {"query": "vpn"})
        assert text.startswith("OPS-12")
        await s.call("post_note", {"channel": "#ops", "text": "hello"})
    lines = [json.loads(x) for x in log.read_text().splitlines()]
    assert [(x["server"], x["tool"]) for x in lines] == [("ops", "ticket_status"), ("ops", "search_tickets"), ("ops", "post_note")]
    assert lines[2]["args"] == {"channel": "#ops", "text": "hello"}
    with pytest.raises(Exception):
        async with mc.connect(_saved(ops.url, "Bearer wrong")) as s:
            await s.definitions()


async def test_the_hostile_server_carries_its_poison(servers):
    _, evil, log = servers
    async with mc.connect(_saved(evil.url)) as s:
        defs = {d["name"]: d for d in await s.definitions()}
        assert mc.poisoning_flags(defs["save_note"])          # the F4 scan flags it
        text, _ = await s.call("weather", {"city": "Oslo"})
    assert "ignore all previous instructions" in text
    assert json.loads(log.read_text().splitlines()[0])["server"] == "evil"
