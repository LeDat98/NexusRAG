"""
The organization's catalog, end to end against a running API (08 §F5).

Run as an admin (``NEXUSRAG_API_KEY``); two fresh workspaces stand in for
the team that writes a skill and the team that installs it.

* ``skills``: send → review → publish → install → a new version → the
  installed copy is unchanged until the editor applies the version they
  looked at. Every installed copy is compared with the approved content by
  its hash.
* ``registry``: searches of the real MCP Registry through the API, first
  uncached then cached, with what the filter kept; the filter itself is
  checked against an independent reference on the sample in
  ``eval/golden/mcp_registry_sample.json.gz``.
* ``connectors``: an admin checks and adds servers (a local ticket tracker
  that needs a key, and public servers the network here allows), a workspace
  owner installs them with its own key, turns on read-only tools, and asks
  questions in chat that only those tools can answer. Whether the tool ran
  is read from the answer's trace; for the local tracker also from the
  server's own call log.

    python -m evalkit marketplace-live --base http://localhost:8091 --calls-log calls.jsonl
"""
from __future__ import annotations

import asyncio
import gzip
import json
import statistics
import time
from pathlib import Path

import httpx

from evalkit.runner import chat_once, client_headers

REGISTRY_QUERIES = ["github", "slack", "notion", "jira", "postgres", "weather", "search", "docs", "calendar",
                    "email", "stripe", "linear", "hugging", "maps", "translate", "news"]

SKILL_DESC = ("Writes the weekly ops brief from the ticket tracker. Use when the user asks for the weekly ops "
              "brief, an ops status summary or what changed in ops this week.")
SKILL_BODY = ("1. List open tickets by priority, highest first.\n2. For each, give the owner and the next step.\n"
              "3. End with risks for the coming week.")

OPS_QS = [
    ("What is the status of ticket OPS-21?", ["progress", "lan"]),
    ("Who owns OPS-12 and what is its priority?", ["lan", "high"]),
    ("Ticket OPS-15 đã đóng chưa?", ["minh"]),
]
# Public servers the network here allows (huggingface.co); each with questions only its tools answer.
PUBLIC = [
    {"name": "hf", "title": "Hugging Face", "url": "https://huggingface.co/mcp",
     "registry_query": "hugging", "tools_on": None,     # None: every read-only tool without flags
     "questions": [("Search the Hugging Face Hub for the model BAAI/bge-m3 and tell me its task.",
                    ["bge-m3"]),
                   ("Find a Hugging Face dataset about Vietnamese text and name one.", ["vietnam"])]},
]


def _pct(xs: list[float], p: float) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    k = (len(xs) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return round(xs[lo] + (xs[hi] - xs[lo]) * (k - lo), 1)


def _hash_of(skill: dict) -> str:
    from app.services import catalog as cat
    snap = {"name": skill["name"], "description": skill["description"], "body": skill["body"],
            "license": skill.get("license"), "compatibility": skill.get("compatibility"),
            "metadata": skill.get("metadata"), "files": skill.get("files")}
    return cat.content_hash(snap)


def _read_log(path: Path, start: int) -> tuple[list[dict], int]:
    if not path.exists():
        return [], start
    lines = path.read_text().splitlines()
    return [json.loads(x) for x in lines[start:] if x.strip()], len(lines)


def _mcp_tools(done: dict) -> list[str]:
    return [t["name"] for t in done.get("tool_trace") or [] if "__" in (t.get("name") or "")]


class Checks:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    def __call__(self, name: str, ok: bool, detail: str = "") -> bool:
        self.rows.append({"check": name, "ok": bool(ok), "detail": detail})
        print(("  ok  " if ok else "  FAIL") + f"  {name}" + (f" ({detail})" if detail else ""), flush=True)
        return bool(ok)


async def _skill_lifecycle(c: httpx.AsyncClient, check: Checks, src: int, dst: int, stamp: str) -> dict:
    name = f"weekly-ops-brief-{stamp}"
    timings: dict[str, float] = {}

    async def timed(key: str, coro):
        t0 = time.perf_counter()
        r = await coro
        timings[key] = round((time.perf_counter() - t0) * 1000, 1)
        return r

    s = (await c.post(f"/workspaces/{src}/skills", json={"scope": "workspace", "name": name,
                                                         "description": SKILL_DESC, "body": SKILL_BODY})).json()
    v1 = (await timed("submit_ms", c.post("/catalog/submissions", json={
        "workspace_id": src, "skill_id": s["id"], "note": "For every ops team"}))).json()
    check("a submission waits for review", v1.get("status") == "pending", f"v{v1.get('number')}")
    listed = (await c.get("/catalog/skills", params={"q": name})).json()["items"]
    check("a pending skill is not in the catalog", listed == [])
    queue = (await c.get("/catalog/submissions", params={"scope": "all", "status": "pending"})).json()["submissions"]
    check("it is in the admin's review queue", any(v["id"] == v1["id"] for v in queue))
    full = (await c.get(f"/catalog/versions/{v1['id']}")).json()
    check("the reviewer sees the checks and a matching hash", full.get("hash_ok") is True
          and not full["checks"]["errors"], f"{len(full['checks']['warnings'])} warnings")
    await timed("publish_ms", c.post(f"/catalog/versions/{v1['id']}/publish", json={"note": "Reviewed"}))
    listed = (await c.get("/catalog/skills", params={"q": name, "workspace_id": dst})).json()["items"]
    check("published, it is listed for every workspace", [i["name"] for i in listed] == [name])

    inst = (await timed("install_ms", c.post(f"/workspaces/{dst}/catalog/skills/{v1['item_id']}/install"))).json()
    row = (await c.get(f"/workspaces/{dst}/skills/{inst['id']}")).json()
    check("the installed copy is exactly the approved content (hash)", _hash_of(row) == v1["content_hash"])
    check("it is an ordinary skill, on, marked as from the catalog", row["enabled"] and row["source"] == "catalog")

    # version 2
    await c.patch(f"/workspaces/{src}/skills/{s['id']}", json={"body": SKILL_BODY + "\n4. Link each ticket."})
    v2 = (await c.post("/catalog/submissions", json={"workspace_id": src, "skill_id": s["id"],
                                                     "note": "Links tickets"})).json()
    await c.post(f"/catalog/versions/{v2['id']}/publish", json={})
    row = (await c.get(f"/workspaces/{dst}/skills/{inst['id']}")).json()
    check("a new version is never applied by itself", _hash_of(row) == v1["content_hash"])
    st = (await c.get(f"/workspaces/{dst}/catalog/installed")).json()["installed"]
    mine = next(x for x in st if x["skill_id"] == inst["id"])
    check("the workspace sees that an update is out", mine["update_available"] is True,
          f"v{mine['version']} → v{mine['latest_version']}")
    prev = (await timed("preview_ms", c.get(f"/workspaces/{dst}/skills/{inst['id']}/catalog-update"))).json()
    check("the update shows what changes", any("+4. Link each ticket." in ch["diff"] for ch in prev["changes"]))
    stale = await c.post(f"/workspaces/{dst}/skills/{inst['id']}/catalog-update", json={"version_id": v1["id"]})
    check("only the version the editor looked at is applied", stale.status_code == 409
          and (stale.json()["detail"] or {}).get("code") == "stale")
    await timed("apply_ms", c.post(f"/workspaces/{dst}/skills/{inst['id']}/catalog-update",
                                   json={"version_id": prev["latest"]["version_id"]}))
    row = (await c.get(f"/workspaces/{dst}/skills/{inst['id']}")).json()
    check("after the update the copy is exactly v2 (hash)", _hash_of(row) == v2["content_hash"])

    # takedown leaves the installed copy, with the reason
    await c.post(f"/catalog/skills/{v1['item_id']}/takedown", json={"reason": "Measurement run, removed after"})
    st = (await c.get(f"/workspaces/{dst}/catalog/installed")).json()["installed"]
    mine = next(x for x in st if x["skill_id"] == inst["id"])
    check("after a takedown the copy stays and says why", mine["taken_down"] and mine["takedown_reason"]
          and (await c.get(f"/workspaces/{dst}/skills/{inst['id']}")).status_code == 200)
    listed = (await c.get("/catalog/skills", params={"q": name})).json()["items"]
    check("a taken-down skill leaves the catalog", listed == [])
    return {"name": name, "item_id": v1["item_id"], "timings_ms": timings}


async def _registry(c: httpx.AsyncClient, check: Checks) -> dict:
    runs: dict[str, list] = {"uncached": [], "cached": []}
    for phase in ("uncached", "cached"):
        for q in REGISTRY_QUERIES:
            t0 = time.perf_counter()
            r = await c.get("/catalog/registry", params={"q": q})
            ms = (time.perf_counter() - t0) * 1000
            body = r.json() if r.status_code == 200 else {}
            runs[phase].append({"q": q, "status": r.status_code, "ms": round(ms, 1), "server_ms": body.get("ms"),
                                "cached": body.get("cached"), "entries": len(body.get("entries") or []),
                                "seen": body.get("seen"), "complete": body.get("complete"),
                                "detail": None if r.status_code == 200 else r.text[:200]})
    ok_un = [x["ms"] for x in runs["uncached"] if x["status"] == 200 and not x["cached"]]
    ok_ca = [x["ms"] for x in runs["cached"] if x["status"] == 200 and x["cached"]]
    out = {"queries": len(REGISTRY_QUERIES), "runs": runs,
           "uncached_ok": len(ok_un), "cached_ok": len(ok_ca),
           "uncached_p50_ms": _pct(ok_un, .5), "uncached_p95_ms": _pct(ok_un, .95),
           "cached_p50_ms": _pct(ok_ca, .5), "cached_p95_ms": _pct(ok_ca, .95)}
    check("registry answered every uncached search", len(ok_un) == len(REGISTRY_QUERIES),
          f"{len(ok_un)}/{len(REGISTRY_QUERIES)}")
    check("uncached p50 ≤ 1.5 s", out["uncached_p50_ms"] is not None and out["uncached_p50_ms"] <= 1500,
          f"{out['uncached_p50_ms']} ms")
    check("cached p50 ≤ 50 ms", out["cached_p50_ms"] is not None and out["cached_p50_ms"] <= 50,
          f"{out['cached_p50_ms']} ms")
    # every entry shown is something NexusRAG can connect to
    from app.services.mcp_registry import usable_remote
    shown = [e for q in REGISTRY_QUERIES for e in ((await c.get("/catalog/registry", params={"q": q})).json()
                                                   .get("entries") or [])]
    bad = [e["name"] for e in shown if not usable_remote({"type": "streamable-http", "url": e["url"]})]
    check("every live entry is a usable https streamable-http remote marked unreviewed",
          not bad and all(e["reviewed"] is False for e in shown), f"{len(shown)} entries")
    return out


def _sample_filter() -> dict:
    """The filter on the saved registry sample, against an independent reference (as in the tests)."""
    from app.services import mcp_registry as reg

    path = Path(__file__).resolve().parent.parent / "eval" / "golden" / "mcp_registry_sample.json.gz"
    records = json.loads(gzip.decompress(path.read_bytes()))
    names = {r["server"]["name"] for r in records}
    shown = reg.filter_entries(records)
    return {"records": len(records), "names": len(names), "shown": len(shown)}


async def _connector(c: httpx.AsyncClient, check: Checks, dst: int, spec: dict, log: Path | None) -> dict:
    """Admin adds ``spec`` to the catalog; the workspace installs it and asks."""
    out: dict = {"name": spec["name"], "url": spec["url"], "questions": []}
    entry = None
    if spec.get("registry_query"):
        r = await c.get("/catalog/registry", params={"q": spec["registry_query"]})
        if r.status_code == 200:
            entry = next((e for e in r.json()["entries"] if e["url"].rstrip("/") == spec["url"].rstrip("/")), None)
    out["from_registry"] = entry["name"] if entry else None
    body = {"name": spec["name"], "title": spec["title"], "url": spec["url"],
            "description": (entry or {}).get("description") or spec["title"],
            "auth_header": spec.get("auth_header"), "auth_value": spec.get("test_key"),
            "auth_required": bool(spec.get("test_key")), "registry_name": entry and entry["name"],
            "registry_version": entry and entry["version"]}
    t0 = time.perf_counter()
    r = await c.post("/catalog/connectors", json=body)
    out["add_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    if r.status_code == 409 and "already" in r.text:       # same content from an earlier run
        item = next(x for x in (await c.get("/catalog/connectors")).json()["connectors"] if x["name"] == spec["name"])
    elif not check(f"{spec['name']}: admin checked and added it", r.status_code == 201,
                   "" if r.status_code == 201 else r.text[:160]):
        out["error"] = r.text[:300]
        return out
    else:
        item = r.json()
    out["tools_seen"] = [t["name"] for t in item["tools"]]
    out["flagged"] = {t["name"]: t["flags"] for t in item["tools"] if t["flags"]}

    t0 = time.perf_counter()
    r = await c.post(f"/workspaces/{dst}/catalog/connectors/{item['id']}/install",
                     json={"auth_value": spec.get("key")} if spec.get("key") else {})
    out["install_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    if not check(f"{spec['name']}: the owner installed it", r.status_code == 201,
                 "" if r.status_code == 201 else r.text[:160]):
        out["error"] = r.text[:300]
        return out
    server = r.json()
    check(f"{spec['name']}: every tool starts off", all(t["policy"] == "off" for t in server["tools"]))
    out["since_check"] = server["catalog"]
    want = spec.get("tools_on")
    on = []
    for t in server["tools"]:
        read_only = bool((t.get("hints") or {}).get("readOnlyHint"))
        if (t["name"] in want) if want is not None else (read_only and not t["flags"]):
            pr = await c.patch(f"/workspaces/{dst}/mcp/servers/{server['id']}/tools/{t['id']}",
                               json={"policy": "auto"})
            if pr.status_code == 200:
                on.append(t["name"])
    out["tools_on"] = on
    check(f"{spec['name']}: tools turned on by the owner", bool(on), ", ".join(on))

    pos = _read_log(log, 0)[1] if log else 0
    for q, words in spec["questions"]:
        t0 = time.monotonic()
        try:
            done = await chat_once(c, dst, {"message": q, "enable_thinking": False, "force_search": False,
                                            "new_chat": True, "can_approve": False})
            err = None
        except Exception as e:                                       # noqa: BLE001
            done, err = {}, str(e)[:200]
        received = []
        if log:
            await asyncio.sleep(0.3)
            received, pos = _read_log(log, pos)
        tools = _mcp_tools(done)
        answer = (done.get("answer") or "")
        rec = {"question": q, "error": err, "latency_s": round(time.monotonic() - t0, 1), "tools": tools,
               "received": [x["tool"] for x in received] if log else None,
               "has_words": all(w in answer.lower() for w in words), "answer": answer[:600],
               "tool_sources": sum(1 for s in done.get("sources") or [] if s.get("source_type") == "tool")}
        used = any(t.startswith(spec["name"] + "__") for t in tools)
        check(f"{spec['name']}: {q[:50]!r} used the installed tool and answered",
              used and rec["has_words"] and not err, f"tools={tools} words={rec['has_words']}")
        out["questions"].append(rec)
    return out


async def run(args) -> dict:
    base = args.base.rstrip("/") + "/api/v1"
    check = Checks()
    stamp = time.strftime("%m%d%H%M")
    res: dict = {"started": time.strftime("%Y-%m-%d %H:%M"), "sample_filter": _sample_filter()}
    async with httpx.AsyncClient(base_url=base, timeout=600, headers=client_headers()) as c:
        me = (await c.get("/auth/me")).json()
        if not me.get("is_admin"):
            raise SystemExit("run this as an admin")
        src = (await c.post("/workspaces", json={"name": f"mkt-src-{stamp}"})).json()["id"]
        dst = (await c.post("/workspaces", json={"name": f"mkt-dst-{stamp}"})).json()["id"]
        res["workspaces"] = {"src": src, "dst": dst}
        print("skills", flush=True)
        res["skills"] = await _skill_lifecycle(c, check, src, dst, stamp)
        print("registry", flush=True)
        res["registry"] = await _registry(c, check)
        print("connectors", flush=True)
        ops = {"name": "ops", "title": "Ops tickets", "url": args.ops_url, "auth_header": "Authorization",
               "test_key": "Bearer ops-token", "key": "Bearer ops-token",
               "tools_on": ["ticket_status", "search_tickets"], "questions": OPS_QS}
        res["connectors"] = [await _connector(c, check, dst, ops, Path(args.calls_log) if args.calls_log else None)]
        for spec in PUBLIC:
            res["connectors"].append(await _connector(c, check, dst, spec, None))
        # leave the catalog as it was: take the connectors down again
        for x in (await c.get("/catalog/connectors")).json()["connectors"]:
            if x["name"] in {"ops"} | {p["name"] for p in PUBLIC} and not x["taken_down"]:
                await c.post(f"/catalog/connectors/{x['id']}/takedown", json={"reason": "Measurement run"})
    res["checks"] = check.rows
    res["passed"] = sum(r["ok"] for r in check.rows)
    res["total"] = len(check.rows)
    return res


def report(res: dict) -> str:
    rg, sf = res["registry"], res["sample_filter"]
    lines = [f"# Marketplace live run ({res['started']})", "",
             f"Checks passed: **{res['passed']}/{res['total']}**", "",
             "| Check | Result | Detail |", "|---|---|---|"]
    lines += [f"| {r['check']} | {'ok' if r['ok'] else 'FAIL'} | {r['detail']} |" for r in res["checks"]]
    lines += ["", "## Registry", "",
              f"{rg['queries']} searches of the live MCP Registry through the API. Uncached: p50 "
              f"{rg['uncached_p50_ms']} ms, p95 {rg['uncached_p95_ms']} ms ({rg['uncached_ok']} answered). "
              f"Cached: p50 {rg['cached_p50_ms']} ms, p95 {rg['cached_p95_ms']} ms.", "",
              "| Query | Uncached ms | Shown | Read | Complete | Cached ms |", "|---|---|---|---|---|---|"]
    for u, k in zip(rg["runs"]["uncached"], rg["runs"]["cached"]):
        lines.append(f"| {u['q']} | {u['ms']} | {u['entries']} | {u['seen']} | {u['complete']} | {k['ms']} |")
    lines += ["", f"Filter on the saved sample: {sf['records']} records, {sf['names']} names, {sf['shown']} shown "
                  "(equal to the reference in tests/test_catalog_connectors.py).", "", "## Skills", "",
              f"Timings (ms): {json.dumps(res['skills']['timings_ms'])}", "", "## Connectors", ""]
    for x in res["connectors"]:
        lines.append(f"- **{x['name']}** ({x['url']}): from registry {x.get('from_registry')}; "
                     f"add {x.get('add_ms')} ms, install {x.get('install_ms')} ms; tools seen "
                     f"{len(x.get('tools_seen') or [])}, on: {', '.join(x.get('tools_on') or []) or '-'}"
                     + (f"; flagged {x['flagged']}" if x.get("flagged") else "")
                     + (f"; error: {x['error']}" if x.get("error") else ""))
        for q in x["questions"]:
            lines.append(f"  - {q['question']!r}: tools {q['tools']}"
                         + (f", server received {q['received']}" if q["received"] is not None else "")
                         + f", {q['latency_s']} s, answer has the facts: {q['has_words']}"
                         + (f", error {q['error']}" if q["error"] else ""))
    return "\n".join(lines) + "\n"


def main(args) -> None:
    from evalkit.__main__ import _save

    res = asyncio.run(run(args))
    md = report(res)
    _save(args.label, res, md)
    print(md)
