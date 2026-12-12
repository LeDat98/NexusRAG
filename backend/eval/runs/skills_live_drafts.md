# Skills, live evaluation

Phases: drafts.

Requests that failed: 0. Answers cost $0, the judge $0.0735; wall time 102 s.

| Metric | Result |
|---|---|
| Trigger recall (expected skill loaded) | n/a |
| Another skill loaded as well or instead | n/a |
| False trigger (no skill fits) | n/a |
| Skill loaded before the first search | n/a |
| Compliance, skills available | n/a |
| Compliance when the skill was loaded | n/a |
| Compliance, no skills (baseline) | n/a |
| Compliance with /name | n/a |
| /name: skill applied | n/a |
| Answers citing a source, skills | n/a |
| Answers citing a source, baseline | n/a |
| Answers citing a source, no skill fits | n/a |
| AI drafts made | 10/10 = 100% (CI 72–100%) |
| AI drafts passing the checks | 10/10 = 100% (CI 72–100%) |
| AI drafts judged faithful, triggerable and usable | 9/10 = 90% (CI 60–98%) |
| Chat drafts keeping the asked format | 2/2 = 100% (CI 34–100%) |
| Held-out briefs judged good | 3/3 = 100% (CI 44–100%) |
| Vague brief refused | True |

Prompt cost (API token counter): the skills section with one skill 226 tokens, each further skill 69.4, all 6 573; the use_skill tool 469.

Median latency (s): {'baseline': None, 'with_skills': None, 'no_trigger': None, 'slash': None}; drafts 6.2.

| Skill | Triggered | Complied | Baseline | /name |
|---|---|---|---|---|

/name requests that still called use_skill: n/a.

Draft (chat) `comparing-periods`: keeps the asked format True; judge True/True/True — The draft follows the user's request. It uses the four-column table, computes every change with calculate, and ends on a single Takeaway line, and the description clearly covers period comparisons.

Draft (chat) `tra-loi-quy-che-nhan-su`: keeps the asked format True; judge True/True/True — Mỗi ý bắt đầu bằng số Điều và câu trả lời kết bằng câu cố định, đúng như người dùng yêu cầu, còn các bước tra cứu là phần hỗ trợ hợp lý.
