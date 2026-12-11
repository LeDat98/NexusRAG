# Suggested questions: live evaluation (workspace 8, 2026-12-11 13:29 UTC)

Seed questions: 29 answerable items of the quality golden set (EN + VI), asked in Quick mode. Every suggestion was asked in a new chat and graded. Judge: claude-opus-5-5.

- Answers with at least one suggestion: 29/29; suggestions per answer: mean 2.45, distribution {'1': 2, '2': 12, '3': 15}
- Time to suggestions after the answer: p50 11.88 s, p90 26.22 s, max 26.54 s
- Starters, cached read: 0.01 s

| Measure | Result |
|---|---|
| Answered (no not-found, cites a source) | 73/74 = 99% (95% CI 93%–100%) |
| **Answerable and premise holds (judge)** | **69/74 = 93% (95% CI 85%–97%)** |
| Answerable at least partly | 70/74 = 95% (95% CI 87%–98%) |
| Premise holds | 70/74 = 95% (95% CI 87%–98%) |
| Answer backed by its citations | 74/74 = 100% (95% CI 95%–100%) |
| Follow-ups answerable | 66/71 = 93% (95% CI 85%–97%) |
| Starters answerable | 3/3 = 100% (95% CI 44%–100%) |
| English answerable | 47/52 = 90% (95% CI 79%–96%) |
| Vietnamese answerable | 22/22 = 100% (95% CI 85%–100%) |
| Follow-up a natural next question (judge) | 44/71 = 62% (95% CI 50%–72%) |

Judge cost: $0.665

## Not fully answerable

- (followup) How much did gross margin improve in 2024 and what drove it? → answered=True, judge=partly, premise_ok=False: The question assumes a single company whose margin improved, but the passages cover three companies and only Helios improved (31.5% to 36.2%, from lower component costs and the Gdansk factory reaching volume), which the answer reports correctly.
- (followup) How many order lines per hour can a single Atlas-7 pick? → answered=True, judge=no, premise_ok=True: The cited manual excerpt covers safety, maintenance, error codes, firmware and warranty but gives no picking rate, so the answer correctly says the figure is absent.
- (followup) What range of item weights can the Atlas-7 vacuum gripper handle? → answered=True, judge=no, premise_ok=False: The passage gives no weight range or payload figures for the gripper, and the answer says so correctly while accurately citing the suction cup replacement interval and the E-2107 details.
- (followup) How many order lines per hour can a single Atlas-7 unit pick? → answered=True, judge=no, premise_ok=False: The cited service manual gives no picking rate in order lines per hour, so the question assumes a figure the passages never state, and the answer correctly says the document lacks it.
- (followup) How many order lines per hour can a single Atlas-7 pick? → answered=False, judge=no, premise_ok=False: The answer correctly says the service manual gives no picking rate for the Atlas-7. It honestly limits that claim to this document. With no passages cited, nothing supports a throughput figure.
