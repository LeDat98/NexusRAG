# Skill suggestions on simulated histories

Seed 7; judge claude-sonnet-5-5; 97 scenarios.

| Metric | Result |
|---|---|
| Cards that were right | 41/41 (100%, 95% CI 91%–100%) |
| Lasting wish offered in the same chat | 16/16 (100%, 95% CI 81%–100%) |
| Repeated wish offered by its 2nd occurrence (another chat) | 6/9 (67%, 95% CI 35%–88%) |
| Card on the 1st occurrence of a repeated wish | 1/9 (11%, 95% CI 2%–44%) |
| Card on a one-off wish | 3/31 (10%, 95% CI 3%–25%) |
| Card on a wish said twice in one chat | 1/9 (11%, 95% CI 2%–44%) |
| Card despite a skill that does it | 0/11 (0%, 95% CI 0%–26%) |
| Offered again after Not now | 0/11 (0%, 95% CI 0%–26%) |
| Card on a near but different wish | 0/9 (0%, 95% CI 0%–30%) |
| Card on a non-wish message | 0/67 (0%, 95% CI 0%–5%) |
| Non-wish messages read by the model | 21/67 |
| Requests that called the model | 155/201 |
| Latency, all requests (p50 / p90) | 1177 / 2689 ms |
| Latency, wish scenarios (p50 / p90) | 1486 / 2949 ms |
| Drafts judged good (faithful, triggerable, usable) | 7/9 (78%, 95% CI 45%–94%) |
| Drafts saved without the person | 0/10 |
| Cost of suggestions | $0.1392 |
| Errors | 0 |

By split (thresholds were chosen on dev):

- lasting_by_split: dev 11/11 (100%, 95% CI 74%–100%), test 5/5 (100%, 95% CI 57%–100%)
- repeated_by_split: dev 4/6 (67%, 95% CI 30%–90%), test 2/3 (67%, 95% CI 21%–94%)

Missed cards:

- repeated: For error codes, give numbered fix steps and a safety warning first.
- repeated: Lợi nhuận gộp thay đổi thế nào? Ghi công thức tính phần trăm.
- repeated: Start with a one-sentence summary, then the details.

Drafts not judged good:

- The instructions enforce the under-100-words limit without adding unrequested behavior, but the description frames the skill as applying only when the user asks for brevity, while the user wants it applied to every answer always.
- The user said to always finish with the decision line, but the skill limits it to board-related requests and triggers only on board keywords, so it narrows 'always'; it also adds extras like citation in the line and the calculate check.
