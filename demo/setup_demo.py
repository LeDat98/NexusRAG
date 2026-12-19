"""Build the demo workspace used for the README video, against a running NexusRAG API.

It is safe to run again: whatever already exists is kept and reused. Nothing is deleted.

What it makes
  * the admin account (registered if the database has no users yet) and a demo user;
  * the workspace "Helios Robotics · FY2024 review" with three fictional documents, indexed,
    web search and code execution allowed, the demo user as an owner with a monthly budget;
  * a "Skill library" workspace whose four skills are sent to the marketplace: three published
    (board-brief, leave-policy, variance-table) and one left waiting for review (vendor-check);
  * board-brief and variance-table installed in the demo workspace from the marketplace;
  * the "ops" connector (demo/ops_mcp_server.py must be running) in the catalog and installed;
    with --with-hf, the public Hugging Face MCP server in the catalog as well (needs internet);
  * two saved prompts for the demo user.

At the end it writes demo/.demo/session.json (mode 600, git-ignored) with the demo user's
token and the workspace id, which the recorders read.

Credentials come from the environment, never from this file:
  NEXUSRAG_URL          API base, default http://localhost:8080
  DEMO_ADMIN_EMAIL      DEMO_ADMIN_PASSWORD     the administrator (first account)
  DEMO_USER_EMAIL       DEMO_USER_PASSWORD      the person shown in the video
  DEMO_USER_NAME        default "Maya Chen"
  DEMO_USER_BUDGET      monthly budget in USD, default 5
  OPS_URL               default http://127.0.0.1:8711/mcp      OPS_TOKEN  default ops-token

    python demo/setup_demo.py [--with-hf] [--with-memo]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

import httpx

HERE = os.path.dirname(os.path.abspath(__file__))
DOCS = os.path.join(HERE, "docs")
STATE = os.path.join(HERE, ".demo")

WORKSPACE = "Helios Robotics · FY2024 review"
WORKSPACE_DESC = "Annual report, sales ledger and market research"
LIBRARY = "Skill library"
LIBRARY_DESC = "Skills the team shares through the marketplace"
DOC_FILES = ["helios_annual_report_2024.pdf", "helios_sales_2023_2024.csv", "board_update_lidar.eml"]
MEMO = "helios_q1_2025_ops_memo.md"  # uploaded during the video; --with-memo adds it now

SKILLS = [
    {
        "name": "board-brief",
        "description": "Writes a one-page board brief from the annual report and the board emails. Use when the user "
                       "asks for a board brief, a board pack summary or talking points for the board.",
        "body": "1. Search the annual report and board emails for the decision asked of the board.\n"
                "2. Give revenue, margin and cash with their sources.\n"
                "3. List the options with cost and risk.\n"
                "4. End with the recommendation and who owns it.",
        "publish": True, "install": True,
    },
    {
        "name": "leave-policy",
        "description": "Answers questions about leave, holidays and time off from the HR handbook. Use when the user "
                       "asks how many days of leave they have, how to request time off or about public holidays.",
        "body": "1. Search the HR handbook for the leave rule that applies.\n"
                "2. Quote the rule and its section.\n"
                "3. If the handbook does not say, say so and name HR as the contact.",
        "publish": True, "install": False,
    },
    {
        "name": "variance-table",
        "description": "Builds a budget-versus-actual variance table from the finance spreadsheets. Use when the user "
                       "asks for a variance analysis, budget vs actual, or why costs differ from plan.",
        "body": "1. Find the budget and actual figures for the period asked.\n"
                "2. Make a table: line, budget, actual, variance, variance %.\n"
                "3. Explain the three largest variances with their sources.",
        "publish": True, "install": True,
    },
    {
        "name": "vendor-check",
        "description": "Checks a vendor against the procurement policy and past contracts. Use when the user asks "
                       "whether a vendor is approved or what the policy says about a new supplier.",
        "body": "1. Search the procurement policy for the approval rules.\n"
                "2. Search past contracts for the vendor.\n"
                "3. Say approved, not approved or unknown, with sources.",
        "publish": False, "install": False,
    },
]

PROMPTS = [
    {"title": "Helios vs Borealis table",
     "text": "Compare Helios and Borealis on revenue, gross margin and operating margin for 2023 and 2024 in a table."},
    {"title": "Annual report risks",
     "text": "Summarize the key risks in the latest annual report, with page references."},
]


def env(name: str, default: str | None = None) -> str:
    v = os.environ.get(name, default)
    if not v:
        sys.exit(f"Set {name} (see the top of this file)")
    return v


def step(msg: str) -> None:
    print(f"• {msg}", flush=True)


class Api:
    def __init__(self, base: str):
        self.base = base.rstrip("/") + "/api/v1"
        self.c = httpx.Client(timeout=120)
        self.h: dict[str, str] = {}

    def call(self, method: str, path: str, ok=(200, 201, 204), **kw) -> httpx.Response:
        r = self.c.request(method, self.base + path, headers=self.h, **kw)
        if r.status_code not in ok:
            sys.exit(f"{method} {path} -> {r.status_code}: {r.text[:300]}")
        return r

    def login(self, email: str, password: str) -> str:
        r = self.c.post(self.base + "/auth/login", json={"email": email, "password": password})
        if r.status_code != 200:
            return ""
        tok = r.json()["access_token"]
        self.h = {"Authorization": f"Bearer {tok}"}
        return tok


def ensure_admin(api: Api, email: str, password: str) -> None:
    if api.login(email, password):
        return
    r = api.c.post(api.base + "/auth/register", json={"email": email, "password": password, "name": "Admin"})
    if r.status_code != 201:
        sys.exit(f"Cannot log in as {email} and cannot register it ({r.status_code}: {r.text[:200]}). "
                 "Use the database's existing admin account.")
    step(f"registered {email} as the first (admin) account")
    api.login(email, password)


def ensure_workspace(api: Api, name: str, desc: str) -> int:
    for w in api.call("GET", "/workspaces").json():
        if w["name"] == name:
            return w["id"]
    step(f"creating workspace '{name}'")
    return api.call("POST", "/workspaces", json={"name": name, "description": desc}).json()["id"]


def ensure_docs(api: Api, ws: int, files: list[str]) -> None:
    docs = api.call("GET", f"/documents/workspace/{ws}").json()
    have = {d["original_filename"] for d in docs}
    for d in docs:
        if d["status"] == "failed" and d["original_filename"] in files:
            api.call("POST", f"/rag/reindex/{d['id']}")
            step(f"indexing {d['original_filename']} again (it failed before)")
    new = []
    for name in files:
        if name in have:
            continue
        with open(os.path.join(DOCS, name), "rb") as f:
            new.append(api.call("POST", f"/documents/upload/{ws}", files={"file": (name, f)}).json()["id"])
        step(f"uploaded {name}")
    if new:
        api.call("POST", "/rag/process-batch", json={"document_ids": new})
    deadline = time.time() + 1800
    while True:
        docs = api.call("GET", f"/documents/workspace/{ws}").json()
        if all(d["status"] in ("indexed", "failed") for d in docs) or time.time() > deadline:
            break
        time.sleep(5)
    for d in docs:
        print(f"    {d['original_filename']}: {d['status']} ({d.get('chunk_count')} chunks)")
    if any(d["status"] != "indexed" for d in docs):
        sys.exit("Some documents did not index; see the API log")


def ensure_user(api: Api, email: str, password: str, name: str, budget: float) -> int:
    users = api.call("GET", "/users").json()
    u = next((u for u in users if u["email"].lower() == email.lower()), None)
    if u is None:
        u = api.call("POST", "/users", json={"email": email, "name": name, "password": password,
                                             "is_admin": False}).json()
        step(f"created user {email}")
    api.call("PATCH", f"/users/{u['id']}", json={"monthly_budget_usd": budget})
    return u["id"]


def ensure_member(api: Api, ws: int, email: str, role: str) -> None:
    r = api.call("POST", f"/workspaces/{ws}/members", ok=(200, 201, 409), json={"email": email, "role": role})
    if r.status_code == 409:
        members = api.call("GET", f"/workspaces/{ws}/members").json()
        m = next((m for m in members if m.get("email", "").lower() == email.lower()), None)
        if m and m.get("role") != role:
            api.call("PATCH", f"/workspaces/{ws}/members/{m['user_id']}", json={"role": role})


def ensure_catalog_skills(api: Api, library: int, demo_ws: int) -> None:
    existing = {s["name"]: s for s in api.call("GET", f"/workspaces/{library}/skills").json()["skills"]
                if s["scope"] == "workspace"}
    listed = {i["name"]: i for i in api.call("GET", "/catalog/skills").json()["items"]}
    pending = {v["name"] for v in api.call("GET", "/catalog/submissions").json()["submissions"]
               if v["status"] == "pending"}
    for spec in SKILLS:
        name = spec["name"]
        skill = existing.get(name) or api.call("POST", f"/workspaces/{library}/skills", json={
            "scope": "workspace", "name": name, "description": spec["description"], "body": spec["body"]}).json()
        if name in listed or name in pending:
            continue
        r = api.call("POST", "/catalog/submissions", ok=(201, 409),
                     json={"workspace_id": library, "skill_id": skill["id"], "note": "Demo skill"})
        if r.status_code == 409:
            continue
        step(f"sent {name} to the marketplace")
        if spec["publish"]:
            api.call("POST", f"/catalog/versions/{r.json()['id']}/publish", json={"note": "Looks good"})
            step(f"published {name}")
    listed = {i["name"]: i for i in api.call("GET", f"/catalog/skills?workspace_id={demo_ws}").json()["items"]}
    for spec in SKILLS:
        item = listed.get(spec["name"])
        if spec["install"] and item and not item.get("installed"):
            api.call("POST", f"/workspaces/{demo_ws}/catalog/skills/{item['id']}/install", ok=(201, 409))
            step(f"installed {spec['name']} in the demo workspace")


def ensure_connectors(api: Api, demo_ws: int, ops_url: str, ops_token: str, with_hf: bool) -> None:
    have = {c["name"]: c for c in api.call("GET", "/catalog/connectors").json()["connectors"]}
    if "ops" not in have:
        r = api.call("POST", "/catalog/connectors", ok=(201, 422), json={
            "name": "ops", "title": "Ops tickets", "description": "Ops tickets", "url": ops_url,
            "auth_header": "Authorization", "auth_value": f"Bearer {ops_token}", "auth_required": True,
            "auth_description": "Bearer token of the ops tracker"})
        if r.status_code == 422:
            sys.exit(f"Could not reach the ops server at {ops_url}: {r.text[:200]}\n"
                     "Start it first: python demo/ops_mcp_server.py")
        have["ops"] = r.json()
        step("added the ops connector to the catalog")
    if with_hf and "hf" not in have:
        r = api.call("POST", "/catalog/connectors", ok=(201, 422), json={
            "name": "hf", "title": "Hugging Face", "description": "Hugging Face",
            "url": "https://huggingface.co/mcp"})
        step("added the Hugging Face connector" if r.status_code == 201 else
             f"skipped Hugging Face ({r.json().get('detail')})")
    servers = {s["name"] for s in api.call("GET", f"/workspaces/{demo_ws}/mcp/servers").json()["servers"]}
    if "ops" not in servers:
        api.call("POST", f"/workspaces/{demo_ws}/catalog/connectors/{have['ops']['id']}/install",
                 json={"auth_value": f"Bearer {ops_token}", "min_role": "editor"})
        step("installed the ops connector in the demo workspace")


def ensure_prompts(api: Api, ws: int) -> None:
    have = api.call("GET", f"/rag/chat/{ws}/prompts?frequent=false").json()
    texts = {p["text"] for p in have["saved"]}
    for p in PROMPTS:
        if p["text"] not in texts:
            api.call("POST", f"/rag/chat/{ws}/prompts", ok=(200, 201, 409), json=p)


def save_session(token: str, ws: int) -> str:
    os.makedirs(STATE, exist_ok=True)
    path = os.path.join(STATE, "session.json")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"token": token, "workspace_id": ws}, f)
    return path


def main() -> None:
    ap = argparse.ArgumentParser(description="Build the NexusRAG demo workspace")
    ap.add_argument("--with-hf", action="store_true", help="also list the public Hugging Face MCP server")
    ap.add_argument("--with-memo", action="store_true", help=f"upload {MEMO} now instead of during the video")
    a = ap.parse_args()

    api = Api(os.environ.get("NEXUSRAG_URL", "http://localhost:8080"))
    admin_email, admin_pw = env("DEMO_ADMIN_EMAIL"), env("DEMO_ADMIN_PASSWORD")
    user_email, user_pw = env("DEMO_USER_EMAIL"), env("DEMO_USER_PASSWORD")

    ensure_admin(api, admin_email, admin_pw)
    ws = ensure_workspace(api, WORKSPACE, WORKSPACE_DESC)
    step(f"demo workspace id {ws}")
    ensure_docs(api, ws, DOC_FILES + ([MEMO] if a.with_memo else []))
    api.call("PUT", f"/workspaces/{ws}", json={"allow_web_search": True, "allow_code_execution": True})

    ensure_user(api, user_email, user_pw, os.environ.get("DEMO_USER_NAME", "Maya Chen"),
                float(os.environ.get("DEMO_USER_BUDGET", "5")))
    ensure_member(api, ws, user_email, "owner")

    library = ensure_workspace(api, LIBRARY, LIBRARY_DESC)
    ensure_catalog_skills(api, library, ws)
    ensure_connectors(api, ws, os.environ.get("OPS_URL", "http://127.0.0.1:8711/mcp"),
                      os.environ.get("OPS_TOKEN", "ops-token"), a.with_hf)

    token = api.login(user_email, user_pw)
    if not token:
        sys.exit(f"Cannot log in as {user_email}")
    ensure_prompts(api, ws)
    seen = [w["name"] for w in api.call("GET", "/workspaces").json()]
    print(f"    {user_email} sees: {seen}")
    print(f"done; session written to {save_session(token, ws)}")


if __name__ == "__main__":
    main()
