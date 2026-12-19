# Frequent-question grouping — golden evaluation (claude-sonnet-5-5)

156 questions in 64 golden groups, logged one by one (seed 7).
Settings: candidate cosine ≥ 0.7, at most 3 candidates per model call.

| Split | Merge precision (95% CI) | Merge recall (95% CI) | Wrong merges (siblings) | Missed pairs |
|---|---|---|---|---|
| dev | 100.0% (95.1%–100.0%) | 81.5% (72.4%–88.1%) | 0 (0) | 17 |
| test | 100.0% (88.3%–100.0%) | 93.5% (79.3%–98.2%) | 0 (0) | 2 |
| all | 100.0% (96.4%–100.0%) | 84.6% (77.1%–89.9%) | 0 (0) | 19 |

Golden groups found together: 52/64; clusters with a single golden group: 77/77.

By language: en P 100.0% R 89.2%, vi P 100.0% R 77.8%, mixed P 100.0% R 75.0%

Decisions: {'none': 45, 'rejected': 32, 'model': 79}. Candidate step reaches dev 92.4%, test 93.5% of same-question pairs (the recall ceiling).

Model calls: 111, cost $0.1261, latency p50 719 ms, p90 1048 ms.
