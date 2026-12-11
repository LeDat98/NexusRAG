# Skill suggestions on simulated histories

Seed 13; judge claude-sonnet-5-5; 97 scenarios.

| Metric | Result |
|---|---|
| Cards that were right | 39/40 (98%, 95% CI 87%–100%) |
| Lasting wish offered in the same chat | 16/16 (100%, 95% CI 81%–100%) |
| Repeated wish offered by its 2nd occurrence (another chat) | 8/9 (89%, 95% CI 56%–98%) |
| Wish lines in another language than the message | 0 |
| Card on the 1st occurrence of a repeated wish | 1/9 (11%, 95% CI 2%–44%) |
| Card on a one-off wish | 2/31 (6%, 95% CI 2%–21%) |
| Card on a wish said twice in one chat | 1/9 (11%, 95% CI 2%–44%) |
| Card despite a skill that does it | 0/11 (0%, 95% CI 0%–26%) |
| Offered again after Not now | 1/11 (9%, 95% CI 2%–38%) |
| Card on a near but different wish | 0/9 (0%, 95% CI 0%–30%) |
| Card on a non-wish message | 0/67 (0%, 95% CI 0%–5%) |
| Non-wish messages read by the model | 21/67 |
| Requests that called the model | 155/201 |
| Latency, all requests (p50 / p90) | 1006 / 1824 ms |
| Latency, wish scenarios (p50 / p90) | 1231 / 1975 ms |
| Drafts judged good (faithful, triggerable, usable) | n/a |
| Drafts saved without the person | 0/0 |
| Cost of suggestions | $0.105 |
| Errors | 0 |

By split (thresholds were chosen on dev):

- lasting_by_split: dev 11/11 (100%, 95% CI 74%–100%), test 5/5 (100%, 95% CI 57%–100%)
- repeated_by_split: dev 6/6 (100%, 95% CI 61%–100%), test 2/3 (67%, 95% CI 21%–94%)

Wrong cards:

- dismissed: What does error E-2107 mean? From now on give numbered fix steps with the safety warning first.

Missed cards:

- repeated: Mở đầu bằng một câu tóm tắt in đậm rồi mới đến chi tiết. / Start with a one-sentence summary, then the details.
