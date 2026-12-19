# Skill suggestions on simulated histories

Seed 11; judge claude-sonnet-5-5; 97 scenarios.

| Metric | Result |
|---|---|
| Cards that were right | 39/39 (100%, 95% CI 91%–100%) |
| Lasting wish offered in the same chat | 16/16 (100%, 95% CI 81%–100%) |
| Repeated wish offered by its 2nd occurrence (another chat) | 8/9 (89%, 95% CI 56%–98%) |
| Wish lines in another language than the message | 0 |
| Card on the 1st occurrence of a repeated wish | 2/9 (22%, 95% CI 6%–55%) |
| Card on a one-off wish | 2/31 (6%, 95% CI 2%–21%) |
| Card on a wish said twice in one chat | 0/9 (0%, 95% CI 0%–30%) |
| Card despite a skill that does it | 0/11 (0%, 95% CI 0%–26%) |
| Offered again after Not now | 0/11 (0%, 95% CI 0%–26%) |
| Card on a near but different wish | 0/9 (0%, 95% CI 0%–30%) |
| Card on a non-wish message | 0/67 (0%, 95% CI 0%–5%) |
| Non-wish messages read by the model | 21/67 |
| Requests that called the model | 155/201 |
| Latency, all requests (p50 / p90) | 984 / 3351 ms |
| Latency, wish scenarios (p50 / p90) | 1380 / 12159 ms |
| Drafts judged good (faithful, triggerable, usable) | 9/10 (90%, 95% CI 60%–98%) |
| Drafts saved without the person | 0/10 |
| Cost of suggestions | $0.1067 |
| Errors | 0 |

By split (thresholds were chosen on dev):

- lasting_by_split: dev 11/11 (100%, 95% CI 74%–100%), test 5/5 (100%, 95% CI 57%–100%)
- repeated_by_split: dev 6/6 (100%, 95% CI 61%–100%), test 2/3 (67%, 95% CI 21%–94%)

Missed cards:

- repeated: Start with a one-sentence summary, then the details. / Mở đầu bằng một câu tóm tắt in đậm rồi mới đến chi tiết.

Drafts not judged good:

- The instructions match the request, but the description says 'Use for every answer, whatever the question' while the skill only applies when an answer contains a percent change, so it is too broad to tell the assistant when to use it.
