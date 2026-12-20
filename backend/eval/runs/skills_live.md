# Skills, live evaluation

Requests that failed: 0. Answers cost $1.4316, the judge $0.0544; wall time 502 s.

| Metric | Result |
|---|---|
| Trigger recall (expected skill loaded) | 23/24 = 96% (CI 80–99%) |
| Another skill loaded as well or instead | 0/24 = 0% (CI 0–14%) |
| False trigger (no skill fits) | 0/16 = 0% (CI 0–19%) |
| Skill loaded before the first search | 23/23 = 100% (CI 86–100%) |
| Compliance, skills available | 23/24 = 96% (CI 80–99%) |
| Compliance when the skill was loaded | 23/23 = 100% (CI 86–100%) |
| Compliance, no skills (baseline) | 0/24 = 0% (CI 0–14%) |
| Compliance with /name | 12/12 = 100% (CI 76–100%) |
| /name: skill applied | 12/12 = 100% (CI 76–100%) |
| Answers citing a source, skills | 24/24 = 100% (CI 86–100%) |
| Answers citing a source, baseline | 23/24 = 96% (CI 80–99%) |
| Answers citing a source, no skill fits | 15/16 = 94% (CI 72–99%) |
| AI drafts made | 7/7 = 100% (CI 65–100%) |
| AI drafts passing the checks | 7/7 = 100% (CI 65–100%) |
| AI drafts judged faithful, triggerable and usable | 6/7 = 86% (CI 49–97%) |
| Chat drafts keeping the asked format | 2/2 = 100% (CI 34–100%) |
| Vague brief refused | True |

Prompt cost (API token counter): the skills section with one skill 226 tokens, each further skill 69.4, all 6 573; the use_skill tool 469.

Median latency (s): {'baseline': 9.4, 'with_skills': 18.8, 'no_trigger': 4.7, 'slash': 4.2}; drafts 6.7.

| Skill | Triggered | Complied | Baseline | /name |
|---|---|---|---|---|
| atlas-fix | 4/4 | 4/4 | 0/4 | 2/2 |
| board-brief | 4/4 | 4/4 | 0/4 | 2/2 |
| email-draft | 4/4 | 4/4 | 0/4 | 2/2 |
| glossary | 3/4 | 3/4 | 0/4 | 2/2 |
| hr-vi | 4/4 | 4/4 | 0/4 | 2/2 |
| risk-register | 4/4 | 4/4 | 0/4 | 2/2 |

## Misses

- [skills] What does Borealis SkyCare include? — expected glossary, loaded none, failed ['first:^\\*\\*Term:\\*\\*', 'line:^Definition:', 'last:^Where it appears:']
