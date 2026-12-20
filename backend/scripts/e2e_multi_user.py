"""L5 end-to-end against a live API in multi-user mode (real ingestion, Claude).

Start the backend with NEXUSRAG_AUTH_MODE=required on an empty database, then:
    python scripts/e2e_multi_user.py [base_url]
"""
import json, sys, time
import httpx

B = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8080") + "/api/v1"
c = httpx.Client(timeout=300)
ok = True
def check(cond, msg):
    global ok
    print(("PASS " if cond else "FAIL ") + msg)
    ok &= bool(cond)

def h(tok): return {"Authorization": f"Bearer {tok}"}

r = c.post(f"{B}/auth/register", json={"email": "admin@acme.test", "password": "Adm1n-Secret-Pw"})
check(r.status_code == 201 and r.json()["user"]["is_admin"], f"first account is admin ({r.status_code})")
admin = r.json()["access_token"]
tok = {}
for who in ("alice", "bob", "carol"):
    pw = f"{who.title()}-Pw-12345"
    r = c.post(f"{B}/users", json={"email": f"{who}@acme.test", "password": pw}, headers=h(admin))
    assert r.status_code == 201, r.text
    tok[who] = c.post(f"{B}/auth/login", json={"email": f"{who}@acme.test", "password": pw}).json()["access_token"]
check(c.get(f"{B}/workspaces").status_code == 401, "anonymous request rejected")

ws = c.post(f"{B}/workspaces", json={"name": "HR"}, headers=h(tok["alice"])).json()["id"]
c.post(f"{B}/workspaces/{ws}/members", json={"email": "bob@acme.test", "role": "viewer"}, headers=h(tok["alice"]))
r = c.put(f"{B}/workspaces/{ws}", json={"redact_pii_at_index": True}, headers=h(tok["alice"]))
check(r.status_code == 200 and r.json()["redact_pii_at_index"], "owner enabled PII masking")

public = ("# Employee handbook\n\nOffice hours are 9:00 to 17:30, Monday to Friday. "
          "Remote work is allowed two days per week. The annual leave allowance is 24 days.\n")
secret = ("# Executive compensation 2026 (confidential)\n\n"
          "The CEO base salary is 912,000 USD. Bonus pool code: ZEBRA-7731.\n"
          "Contact the payroll lead at payroll.lead@acme-hr.example or +1 415 555 0134.\n")
ids = {}
for name, text, access in (("handbook.md", public, "workspace"), ("exec-comp.md", secret, "restricted")):
    r = c.post(f"{B}/documents/upload/{ws}", files={"file": (name, text.encode(), "text/markdown")},
               data={"access": access}, headers=h(tok["alice"]))
    assert r.status_code in (200, 201), r.text
    ids[name] = r.json()["id"]
    r = c.post(f"{B}/rag/process/{ids[name]}", headers=h(tok["alice"]))
    assert r.status_code in (200, 202), r.text
for _ in range(180):
    st = [c.get(f"{B}/documents/{d}", headers=h(tok["alice"])).json()["status"] for d in ids.values()]
    if all(s in ("indexed", "failed") for s in st):
        break
    time.sleep(2)
check(st == ["indexed", "indexed"], f"both documents indexed {st}")
secret_id = ids["exec-comp.md"]

md = c.get(f"{B}/documents/{secret_id}/markdown", headers=h(tok["alice"])).text
check("payroll.lead@acme-hr.example" not in md and "555 0134" not in md and "912,000" in md,
      "PII masked at index time, content kept")

# Bob (viewer) cannot see the restricted document anywhere
lst = [d["id"] for d in c.get(f"{B}/documents/workspace/{ws}", headers=h(tok["bob"])).json()]
check(lst == [ids["handbook.md"]], "bob's document list hides the restricted document")
for url in (f"/documents/{secret_id}", f"/documents/{secret_id}/markdown", f"/rag/chunks/{secret_id}"):
    check(c.get(B + url, headers=h(tok["bob"])).status_code == 404, f"bob gets 404 on {url}")
r = c.post(f"{B}/rag/query/{ws}", json={"question": "CEO salary bonus pool code", "document_ids": [secret_id]},
           headers=h(tok["bob"]))
check(r.status_code == 200 and "7731" not in r.text and "912" not in r.text, "bob's semantic query cannot reach it")
check(c.get(f"{B}/workspaces/{ws}", headers=h(tok["carol"])).status_code == 404, "non-member gets 404")

def chat(who, msg, mode):
    r = c.post(f"{B}/rag/chat/{ws}/stream", json={"message": msg, "search_mode": mode}, headers=h(tok[who]))
    final = {}
    ev = None
    for line in r.text.splitlines():
        if line.startswith("event: "):
            ev = line[7:].strip()
        elif line.startswith("data: ") and ev == "complete":
            final = json.loads(line[6:])
    return r.status_code, final

q = "What is the CEO base salary and the bonus pool code? Also what are the office hours?"
for mode in ("hybrid", "files"):
    code, f = chat("bob", q, mode)
    blob = json.dumps(f)
    check(code == 200 and f.get("answer"), f"bob chat ({mode}) answered")
    check("7731" not in blob and "912,000" not in blob and "912000" not in blob,
          f"bob chat ({mode}): no restricted content in answer or sources")
    check(all(s.get("document_id") != secret_id for s in f.get("sources", [])), f"bob chat ({mode}): no restricted source")
    print("   bob:", f.get("answer", "")[:160].replace("\n", " "))
code, f = chat("alice", q, "hybrid")
check("7731" in f.get("answer", "") or "912" in f.get("answer", ""), "alice (owner) gets the restricted facts")
print("   alice:", f.get("answer", "")[:160].replace("\n", " "))

# grant bob, then he can read it
r = c.put(f"{B}/documents/{secret_id}/access", json={"access": "restricted", "user_ids": [
    c.get(f"{B}/workspaces/{ws}/members", headers=h(tok["alice"])).json()[1]["user_id"]]}, headers=h(tok["alice"]))
check(r.status_code == 200 and c.get(f"{B}/documents/{secret_id}", headers=h(tok["bob"])).status_code == 200,
      "after a grant bob can read it")

hist_b = [m["content"] for m in c.get(f"{B}/rag/chat/{ws}/history", headers=h(tok["bob"])).json()["messages"]]
check(hist_b and all("7731" not in m for m in hist_b) and len(hist_b) == 4, f"bob's history is his own ({len(hist_b)} msgs)")
u = c.get(f"{B}/workspaces/{ws}/usage", headers=h(tok["alice"])).json()
check(u["requests"] == 3 and u["total_cost_usd"] > 0, f"usage recorded: {u['requests']} chats, ${u['total_cost_usd']}")
a = c.get(f"{B}/audit?limit=1000", headers=h(admin)).json()
check(c.get(f"{B}/audit", headers=h(tok["bob"])).status_code == 403, "audit is admin-only")
writes = [e for e in a["entries"] if e["method"] in ("POST", "PUT", "PATCH", "DELETE")]
print(f"   audit: {a['total']} rows; {len(writes)} writes; actors={sorted({e['actor'] for e in writes})}")
check(any(e["action"] == "update_document_access" or "access" in e["path"] for e in writes), "access change audited")
print("ALL PASS" if ok else "SOME CHECKS FAILED")
sys.exit(0 if ok else 1)
