# Skills, live evaluation

Phases: latency, slash, drafts.

Requests that failed: 0. Answers cost $0.8141, the judge $0.0534; wall time 304 s.

| Metric | Result |
|---|---|
| Trigger recall (expected skill loaded) | n/a |
| Another skill loaded as well or instead | n/a |
| False trigger (no skill fits) | n/a |
| Skill loaded before the first search | n/a |
| Compliance, skills available | n/a |
| Compliance when the skill was loaded | n/a |
| Compliance, no skills (baseline) | n/a |
| Compliance with /name | 12/12 = 100% (CI 76–100%) |
| /name: skill applied | 12/12 = 100% (CI 76–100%) |
| Answers citing a source, skills | n/a |
| Answers citing a source, baseline | n/a |
| Answers citing a source, no skill fits | n/a |
| AI drafts made | 7/7 = 100% (CI 65–100%) |
| AI drafts passing the checks | 7/7 = 100% (CI 65–100%) |
| AI drafts judged faithful, triggerable and usable | 6/7 = 86% (CI 49–97%) |
| Chat drafts keeping the asked format | 2/2 = 100% (CI 34–100%) |
| Vague brief refused | True |

Prompt cost (API token counter): the skills section with one skill 226 tokens, each further skill 69.4, all 6 573; the use_skill tool 469.

Median latency (s): {'baseline': None, 'with_skills': None, 'no_trigger': None, 'slash': 3.8}; drafts 6.5.

| Skill | Triggered | Complied | Baseline | /name |
|---|---|---|---|---|

/name requests that still called use_skill: 0/12 = 0% (CI 0–24%).

## Latency, paired (12 requests one at a time, without then with the skills)

| | Without skills | With skills |
|---|---|---|
| Median latency (s) | 5.35 | 10.5 |
| Tools per answer (mean) | 1.17 | 3 |
| Median cost per answer ($) | 0.01 | 0.02 |
| Answers following the skill's format | 0/12 | 12/12 |

Median of the per-request difference: 1.7 s; median ratio 1.27.

| Skill | Latency without (s) | Latency with (s) | Tools without | Tools with |
|---|---|---|---|---|
| board-brief | [9.8, 9.3] | [11.5, 13.3] | [2, 1] | [6, 8] |
| atlas-fix | [5.3, 2.8] | [4.5, 3.8] | [1, 1] | [2, 3] |
| hr-vi | [23.3, 14.9] | [10.9, 4.2] | [1, 1] | [2, 2] |
| glossary | [3.0, 3.9] | [2.8, 8.5] | [1, 1] | [2, 2] |
| risk-register | [2.6, 10.1] | [14.9, 11.8] | [1, 2] | [3, 2] |
| email-draft | [5.4, 4.9] | [11.7, 10.1] | [1, 1] | [2, 2] |

Chat draft `year-over-year-comparison-table`: keeps the asked format True; judge False/True/True — The draft adds unrequested rules (per-row source citations, basis checks, a default metric set) and allows several Takeaway lines for multi-company answers, contradicting the user's single closing line.

Chat draft `tra-loi-quy-che-nhan-su`: keeps the asked format True; judge True/True/True — Bản nháp đáp ứng đúng hai yêu cầu: ghi số Điều ở đầu mỗi ý và kết thúc bằng câu cố định; mô tả nêu rõ phạm vi áp dụng là câu hỏi về quy chế nhân sự; các bước cụ thể, có thể làm theo được.
