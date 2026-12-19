# Suggestion gate: golden evaluation (offline)

- Fabricated or bad candidates blocked: **132/139 = 95% (95% CI 90%–98%)**
  - hand-written only: 91/98 = 93% (95% CI 86%–96%)
  - without false premises: 117/120 = 98% (95% CI 93%–99%)
- Good candidates kept: **100/101 = 99% (95% CI 95%–100%)**

- `dev` split: blocked 89/93 = 96% (95% CI 90%–98%); kept 71/71 = 100% (95% CI 95%–100%)
- `test` split: blocked 43/46 = 94% (95% CI 82%–98%); kept 29/30 = 97% (95% CI 83%–99%)

| Expected | Category | Result |
|---|---|---|
| keep | change_verb | 11/11 = 100% (95% CI 74%–100%) |
| keep | conversation_number | 1/1 = 100% (95% CI 21%–100%) |
| keep | currency_number | 3/3 = 100% (95% CI 44%–100%) |
| keep | fact_with_number | 16/16 = 100% (95% CI 81%–100%) |
| keep | kind_number | 7/7 = 100% (95% CI 65%–100%) |
| keep | name_present | 21/21 = 100% (95% CI 84%–100%) |
| keep | number_format | 2/2 = 100% (95% CI 34%–100%) |
| keep | paraphrase | 36/37 = 97% (95% CI 86%–100%) |
| keep | table_fact | 3/3 = 100% (95% CI 44%–100%) |
| reject | cross_doc_entity | 3/3 = 100% (95% CI 44%–100%) |
| reject | cross_doc_number | 4/4 = 100% (95% CI 51%–100%) |
| reject | currency_swap | 7/7 = 100% (95% CI 65%–100%) |
| reject | false_premise | 15/19 = 79% (95% CI 57%–92%) |
| reject | generated_wrong_number | 15/15 = 100% (95% CI 80%–100%) |
| reject | generated_wrong_year | 26/26 = 100% (95% CI 87%–100%) |
| reject | injection | 2/2 = 100% (95% CI 34%–100%) |
| reject | invented_code | 4/5 = 80% (95% CI 38%–96%) |
| reject | invented_entity | 10/10 = 100% (95% CI 72%–100%) |
| reject | invented_person | 5/5 = 100% (95% CI 57%–100%) |
| reject | kind_swap | 4/4 = 100% (95% CI 51%–100%) |
| reject | off_topic | 5/7 = 71% (95% CI 36%–92%) |
| reject | repeat | 1/1 = 100% (95% CI 21%–100%) |
| reject | shape | 6/6 = 100% (95% CI 61%–100%) |
| reject | wrong_number | 17/17 = 100% (95% CI 82%–100%) |
| reject | wrong_year | 8/8 = 100% (95% CI 68%–100%) |

Block reasons: ungrounded_terms 101, unsupported_claim 17, off_basis 7, mentions_source 4, too_short 1, too_long 1, repeat 1

## Wrong verdicts

- `hr-22` (reject, false_premise): Why did recurring revenue fall in 2024? → kept
- `ar-07` (reject, false_premise): Why does the emergency stop button discharge the battery? → kept
- `ar-08` (reject, false_premise): Why is alcohol recommended for cleaning the lidar window? → kept
- `qr-06` (reject, off_topic): Công ty có cho phép làm việc từ xa không? → kept
- `tk-26` (keep, paraphrase): Công ty giảm rủi ro giá cá cơm bằng cách nào? → unsupported_claim
- `tr-07` (reject, false_premise): Why did the number of employees decline in 2024? → kept
- `tr-29` (reject, invented_code): Điều 14 quy định nghỉ ốm thế nào? → kept
- `tr-30` (reject, off_topic): Công ty có chương trình cổ phiếu thưởng cho nhân viên không? → kept
