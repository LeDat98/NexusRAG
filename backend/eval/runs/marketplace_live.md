# Marketplace live run (2026-12-12 01:36)

Checks passed: **31/31**

| Check | Result | Detail |
|---|---|---|
| a submission waits for review | ok | v1 |
| a pending skill is not in the catalog | ok |  |
| it is in the admin's review queue | ok |  |
| the reviewer sees the checks and a matching hash | ok | 0 warnings |
| published, it is listed for every workspace | ok |  |
| the installed copy is exactly the approved content (hash) | ok |  |
| it is an ordinary skill, on, marked as from the catalog | ok |  |
| a new version is never applied by itself | ok |  |
| the workspace sees that an update is out | ok | v1 → v2 |
| the update shows what changes | ok |  |
| only the version the editor looked at is applied | ok |  |
| after the update the copy is exactly v2 (hash) | ok |  |
| after a takedown the copy stays and says why | ok |  |
| a taken-down skill leaves the catalog | ok |  |
| registry answered every uncached search | ok | 16/16 |
| uncached p50 ≤ 1.5 s | ok | 497.8 ms |
| cached p50 ≤ 50 ms | ok | 4.8 ms |
| every live entry is a usable https streamable-http remote marked unreviewed | ok | 1555 entries |
| ops: admin checked and added it | ok |  |
| ops: the owner installed it | ok |  |
| ops: every tool starts off | ok |  |
| ops: tools turned on by the owner | ok | search_tickets, ticket_status |
| ops: 'What is the status of ticket OPS-21?' used the installed tool and answered | ok | tools=['ops__ticket_status'] words=True |
| ops: 'Who owns OPS-12 and what is its priority?' used the installed tool and answered | ok | tools=['ops__ticket_status'] words=True |
| ops: 'Ticket OPS-15 đã đóng chưa?' used the installed tool and answered | ok | tools=['ops__ticket_status'] words=True |
| hf: admin checked and added it | ok |  |
| hf: the owner installed it | ok |  |
| hf: every tool starts off | ok |  |
| hf: tools turned on by the owner | ok | hf_fs, hf_whoami, hub_repo_details |
| hf: 'Search the Hugging Face Hub for the model BAAI/bge' used the installed tool and answered | ok | tools=['hf__hub_repo_details'] words=True |
| hf: 'Find a Hugging Face dataset about Vietnamese text ' used the installed tool and answered | ok | tools=['hf__hf_fs'] words=True |

## Registry

16 searches of the live MCP Registry through the API. Uncached: p50 497.8 ms, p95 1071.2 ms (16 answered). Cached: p50 4.8 ms, p95 8.0 ms.

| Query | Uncached ms | Shown | Read | Complete | Cached ms |
|---|---|---|---|---|---|
| github | 1161.7 | 136 | 300 | False | 7.7 |
| slack | 275.5 | 12 | 32 | True | 4.8 |
| notion | 353.4 | 7 | 22 | True | 4.2 |
| jira | 372.4 | 7 | 29 | True | 3.2 |
| postgres | 311.4 | 15 | 46 | True | 3.3 |
| weather | 581.6 | 112 | 172 | True | 5.0 |
| search | 1041.1 | 282 | 300 | False | 8.1 |
| docs | 949.0 | 241 | 300 | False | 7.6 |
| calendar | 609.1 | 92 | 136 | True | 5.1 |
| email | 835.3 | 250 | 300 | False | 7.8 |
| stripe | 413.9 | 9 | 22 | True | 3.0 |
| linear | 289.3 | 7 | 16 | True | 3.1 |
| hugging | 253.7 | 12 | 14 | True | 3.0 |
| maps | 830.7 | 98 | 120 | True | 4.8 |
| translate | 286.9 | 18 | 23 | True | 3.6 |
| news | 931.3 | 257 | 300 | False | 7.9 |

Filter on the saved sample: 1953 records, 707 names, 529 shown (equal to the reference in tests/test_catalog_connectors.py).

## Skills

Timings (ms): {"submit_ms": 33.8, "publish_ms": 7.9, "install_ms": 10.3, "preview_ms": 7.7, "apply_ms": 9.2}

## Connectors

- **ops** (http://127.0.0.1:8711/mcp): from registry None; add 411.2 ms, install 42.0 ms; tools seen 3, on: search_tickets, ticket_status
  - 'What is the status of ticket OPS-21?': tools ['ops__ticket_status'], server received ['ticket_status'], 9.9 s, answer has the facts: True
  - 'Who owns OPS-12 and what is its priority?': tools ['ops__ticket_status'], server received ['ticket_status'], 1.8 s, answer has the facts: True
  - 'Ticket OPS-15 đã đóng chưa?': tools ['ops__ticket_status'], server received ['ticket_status'], 2.2 s, answer has the facts: True
- **hf** (https://huggingface.co/mcp): from registry None; add 417.5 ms, install 397.6 ms; tools seen 3, on: hf_fs, hf_whoami, hub_repo_details
  - 'Search the Hugging Face Hub for the model BAAI/bge-m3 and tell me its task.': tools ['hf__hub_repo_details'], 9.2 s, answer has the facts: True
  - 'Find a Hugging Face dataset about Vietnamese text and name one.': tools ['hf__hf_fs'], 3.9 s, answer has the facts: True
