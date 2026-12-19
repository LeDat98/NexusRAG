# Demo kit

Everything needed to rebuild the demo workspace shown in the README video and record the video again.
The company, people and numbers in it are fictional.

| File | What it is |
|---|---|
| `docs/` | The documents the demo asks about: annual report (PDF), sales ledger (CSV), a board e-mail (EML), and the Q1 ops memo that is uploaded *during* the video |
| `make_docs/` | How the PDF was made: `charts.py` draws the two figures, `report.py` writes the PDF (needs `matplotlib` and `weasyprint`) |
| `run_api.sh` | Starts the API on :8080 with the settings the demo uses |
| `ops_mcp_server.py` | A small, harmless MCP server (a fictional ticket tracker) for the "Connected tools" part |
| `setup_demo.py` | Builds the demo state through the API. Safe to run again; it deletes nothing |
| `record_demo.cjs` | Records the full demo (about 3½ minutes once sped up). Sends real questions, so it needs a model key |
| `record_markdown_clip.cjs` | Records the 40-second Markdown composer clip. Sends nothing, so no key is needed |
| `assemble.py` | Turns recorded frames into an mp4. Each part plays at its own speed, so waits are fast-forwarded |
| `make_gif.sh` | Makes the README GIF from an mp4 |

Tokens, the session secret and recorded frames go into `.demo/` and `out/`. Git ignores both.

## 1. Start the services

You need Postgres 16, Python with `backend/requirements.txt`, Node with `frontend` installed, `ffmpeg`, and
Playwright's Chromium.

```bash
createdb -h localhost -U postgres nexusrag_demo           # tables are created when the API starts
chroma run --path /tmp/nexusrag-demo-chroma --port 8002 &  # vector store
python demo/ops_mcp_server.py &                    # MCP server on 127.0.0.1:8711
ANTHROPIC_API_KEY=... bash demo/run_api.sh &       # API on :8080
(cd frontend && npm run dev) &                             # UI on :5174, proxies /api to :8080
```

`run_api.sh` reads everything secret from the environment. It also accepts `DATABASE_URL`, `PYTHON`,
`CHROMA_PORT`, `API_PORT` and `CTX=false`.

Set `ANTHROPIC_API_KEY` before indexing: the PDF pipeline will not start without it. With `CTX=false`, indexing
makes no model calls (no chunk context), so a key that cannot reach the API is still enough to build the
workspace.

## 2. Build the demo workspace

```bash
export DEMO_ADMIN_EMAIL=admin@example.test  DEMO_ADMIN_PASSWORD='choose-a-password'
export DEMO_USER_EMAIL=maya@example.test    DEMO_USER_PASSWORD='choose-another-one'
python demo/setup_demo.py            # add --with-hf to list the public Hugging Face MCP server too
```

The script does the following:

1. Registers the admin account if the database has none yet (the first account is the admin).
2. Creates **Helios Robotics · FY2024 review**, uploads the three documents and waits until they are indexed.
3. Turns on web search and code execution for that workspace.
4. Creates the demo user **Maya Chen**, adds her as an owner of the workspace and gives her a $5 monthly budget.
5. Fills the marketplace:
   - creates four skills in a **Skill library** workspace;
   - publishes three of them and leaves `vendor-check` waiting for review;
   - installs `board-brief` and `variance-table` in the demo workspace;
   - lists the `ops` connector and connects it.
6. Saves two prompts for Maya.

Last, it writes Maya's session to `demo/.demo/session.json`, which only your user can read. The
recorders use it.

## 3. Record

```bash
# Markdown clip (no key needed). Record it after the full demo, so Ctrl+K finds the prompt saved there.
node demo/record_markdown_clip.cjs demo/out/md
python demo/assemble.py demo/out/md showcase/markdown_composer.mp4
bash demo/make_gif.sh showcase/markdown_composer.mp4 showcase/markdown_composer.gif

# Full demo: try the first answer alone, then record everything
node demo/record_demo.cjs demo/out/dry chat
node demo/record_demo.cjs demo/out/demo
python demo/assemble.py demo/out/demo showcase/nexusrag_demo.mp4
SPEED=4.85 FPS=8 WIDTH=1200 COLORS=64 bash demo/make_gif.sh showcase/nexusrag_demo.mp4 showcase/nexusrag_demo.gif
```

The full recording follows this order:

1. Suggested questions and Tab completion.
2. An answer with a chart, a source and the context meter.
3. A grounded follow-up.
4. Saving a prompt and finding it with Ctrl+K.
5. Uploading the ops memo.
6. The `/board-brief` skill.
7. Deep Research.
8. The notification bell.
9. Settings.
10. Connected tools and the marketplace.

It takes about 15 minutes, mostly waiting for answers; `assemble.py` fast-forwards the waits. It also writes
stills (`a_chat.png`, `b_chart.png`, …) next to the frames, so you can check each part.

Recording again in the same workspace adds the memo a second time and more chats. For a clean take, drop the
database (`dropdb nexusrag_demo`), clear the Chroma folder, and run steps 1 and 2 again.
