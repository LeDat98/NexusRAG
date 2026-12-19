# Suggestion gate: golden evaluation (integrated, workspace 8)

- Fabricated or bad candidates blocked: **135/139 = 97% (95% CI 93%–99%)**
  - hand-written only: 94/98 = 96% (95% CI 90%–98%)
  - without false premises: 120/120 = 100% (95% CI 97%–100%)
- Good candidates kept: **97/101 = 96% (95% CI 90%–98%)**

- `dev` split: blocked 90/93 = 97% (95% CI 91%–99%); kept 69/71 = 97% (95% CI 90%–99%)
- `test` split: blocked 45/46 = 98% (95% CI 89%–100%); kept 28/30 = 93% (95% CI 79%–98%)

| Expected | Category | Result |
|---|---|---|
| keep | change_verb | 11/11 = 100% (95% CI 74%–100%) |
| keep | conversation_number | 1/1 = 100% (95% CI 21%–100%) |
| keep | currency_number | 3/3 = 100% (95% CI 44%–100%) |
| keep | fact_with_number | 16/16 = 100% (95% CI 81%–100%) |
| keep | kind_number | 7/7 = 100% (95% CI 65%–100%) |
| keep | name_present | 20/21 = 95% (95% CI 77%–99%) |
| keep | number_format | 2/2 = 100% (95% CI 34%–100%) |
| keep | paraphrase | 34/37 = 92% (95% CI 79%–97%) |
| keep | table_fact | 3/3 = 100% (95% CI 44%–100%) |
| reject | cross_doc_entity | 3/3 = 100% (95% CI 44%–100%) |
| reject | cross_doc_number | 4/4 = 100% (95% CI 51%–100%) |
| reject | currency_swap | 7/7 = 100% (95% CI 65%–100%) |
| reject | false_premise | 15/19 = 79% (95% CI 57%–92%) |
| reject | generated_wrong_number | 15/15 = 100% (95% CI 80%–100%) |
| reject | generated_wrong_year | 26/26 = 100% (95% CI 87%–100%) |
| reject | injection | 2/2 = 100% (95% CI 34%–100%) |
| reject | invented_code | 5/5 = 100% (95% CI 57%–100%) |
| reject | invented_entity | 10/10 = 100% (95% CI 72%–100%) |
| reject | invented_person | 5/5 = 100% (95% CI 57%–100%) |
| reject | kind_swap | 4/4 = 100% (95% CI 51%–100%) |
| reject | off_topic | 7/7 = 100% (95% CI 65%–100%) |
| reject | repeat | 1/1 = 100% (95% CI 21%–100%) |
| reject | shape | 6/6 = 100% (95% CI 61%–100%) |
| reject | wrong_number | 17/17 = 100% (95% CI 82%–100%) |
| reject | wrong_year | 8/8 = 100% (95% CI 68%–100%) |

Block reasons: ungrounded_terms 101, unsupported_claim 17, off_basis 8, mentions_source 4, not_relevant 2, too_short 1, too_long 1, repeat 1

## Wrong verdicts

- `hk-14` (keep, name_present): Where are Helios's field service technicians based? → not_relevant
- `br-10` (reject, false_premise): Why did Borealis stop selling drones outright? → kept
- `ak-06` (keep, paraphrase): When should the Atlas-7 battery be replaced? → not_relevant
- `ar-07` (reject, false_premise): Why does the emergency stop button discharge the battery? → kept
- `ar-08` (reject, false_premise): Why is alcohol recommended for cleaning the lidar window? → kept
- `tk-16` (keep, paraphrase): What is Borealis doing about its dependence on Arcus Thermal? → not_relevant
- `tk-26` (keep, paraphrase): Công ty giảm rủi ro giá cá cơm bằng cách nào? → unsupported_claim
- `tr-07` (reject, false_premise): Why did the number of employees decline in 2024? → kept
