# End-to-end journey through F1–F5 (2026-12-12)

The v2 UI driven by Playwright (`frontend/e2e/journey.cjs`) against the real API, Postgres, Chroma, the model (Sonnet 5.5) and the local MCP servers (`python -m evalkit mcp-servers`). The API was restarted just before the run; the models were warm 17 s later (13.6 s of loading).

Checks passed: **28/28**; browser console errors: 0.

| Feature | Check | Result | Detail |
|---|---|---|---|
| F1 | new chat shows starter questions from the documents | ok | 4: How much would a three-month Atlas-8 delay cut 2025 revenue? |
| F1 | typing shows a ghost completion and Tab accepts it | ok | ghost="how much would a three-month Atlas-8 delay cut 2025 revenue?Tab" value="how much would a three-month Atlas-8 delay cut 2025 revenue?" |
| F1 | answer is grounded (source chips) | ok | 15 sources, 38.0 s |
| F1 | follow-up questions appear, each with its source | ok | [{"q":"How much does the Atlas-8 launch in the second half of 2025 improve picking speed?","src":"Helios annual report 2024"},{"q":"What capital expenditure is  |
| F1 | the picked follow-up is answered from the documents | ok | sources=2 notfound=false :: Searched 2 documents · 3 steps · 33s  The Atlas-8 launch in the second half of 2025 is targeted to deliver 30% faster pi |
| F2 | bookmark a question from the chat | ok | Summarise the FY2024 risks for the board (e2e03) |
| F2 | it is in the saved prompts list | ok |  |
| F2 | frequent questions (top 10, grouped by meaning) are listed | ok | 10: Trạng thái của ticket OPS-21 là gì? / What was Helios revenue in 2024? / Are there any tickets about the VPN? |
| F2 | new chat shows the saved prompt | ok |  |
| F2 | Tab completes the saved prompt (keeps what you typed) | ok | ghost="summarise the fy2024 risks for the board (e2e03)Tab" value="summarise the fy2024 risks for the board (e2e03)" |
| F2 | ⌘K finds the saved prompt | ok | Summarise the FY2024 risks for the board (e2e03) / 08:53 AM // Summarise the FY2024 risks for the board (e2e03) |
| F3 | manual skill saved | ok | kpi-snapshot-e2e03 |
| F3 | the answer says it used the skill | ok | Followed skill /kpi-snapshot-e2e03 |
| F3 | the answer follows the skill (table + "Watch:" line) | ok | to Q4 Board update lidar. A three-month Atlas-8 delay would cut 2025 revenue by about USD 22 million Board update lidar. |
| F3 | AI writes a skill draft from the chat (not saved) | ok | name=kpi-snapshot, 1703 chars, errors=0 |
| F3 | a lasting wish gets a "make it a skill" card | ok | Make “Always state the fiscal year in the first sentence of the answer” a skill? You asked for this from now on. A skill applies it in every chat, and you can r |
| F3 | the card drafts a skill that carries the wish | ok | # Stating the fiscal year first  The user wants this in every answer, from now on.  1. Before writing, work out which fiscal year (FY) the answer is about. Use  |
| F4 | an "Auto" tool is called and its result used | ok | server got ["ticket_status"]; status "1 tool result · 4 steps · 5s"; 5.0 s |
| F4 | owner sets post_note to "Ask" on the tools page | ok |  |
| F4 | the call waits for approval (nothing sent yet) | ok | Run Post a note on ops? 2:00  This tool always asks before it runs. The assistant will send this to the ops server:  {   "channel": "OPS-21",   "text": "E2E che |
| F4 | "Allow once" sends exactly the approved call | ok | 1 call(s) |
| F5 | an editor sends a workspace skill for review | ok |  |
| F5 | the admin publishes it and it is in the catalog | ok |  |
| F5 | one click installs it in another workspace and it is on | ok |  |
| F5 | the installed connector starts with every tool off | ok | post_note=Off, search_tickets=Off, ticket_status=Off |
| F5 | the connector installed from the catalog works in chat | ok | 1 call(s); 1 tool result · 4 steps · 2s  Ticket OPS-15 is closed ops · ticket_status. It is a printer driver up |
| F5 | the installed skill is offered once in the / picker, as a workspace skill | ok | /kpi-snapshot-e2e03 Use when the user asks for a KPI snapshot of a company: revenue, gross margin and headcount. Workspace |
| F5 | the installed copy is followed in chat | ok | Followed skill /kpi-snapshot-e2e03 :: ce the owner confirms the fix Ops handbook.  Watch: P1 response time (4 hours), the tightest target. |

## Runs

1. **21/25.** The first question after an API restart never finished within 240 s: the embedder and the reranker loaded on first use (bge-m3 first batch 36 s, reranker load and first scoring ~27 s on this 4-core CPU host), on top of the answer. The destination workspace had no document, so it had no chat box. A Tab check compared case-sensitively.
2. **24/26**, after adding the start-up warm-up (first answer 43.8 s). The script picked the run-1 skill by a shared prefix; the proactive card did not appear because the same wish had been offered in run 1 (the database shows the run-2 wish matched to the run-1 group, already offered: by design). It also showed that the `/` picker offered a workspace skill that a personal skill of the same name hides on the server.
3. **28/28**, after fixing the picker and the script.

## Latency

Questions on documents took 33–44 s in Quick mode; tool-only questions 2–8 s. Most of the difference is the cross-encoder reranker on CPU (24–31 s per question for 11 passages on this host), not the features checked here.
