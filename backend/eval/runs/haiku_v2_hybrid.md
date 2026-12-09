# Eval report: haiku_v2_hybrid

**label**: haiku_v2_hybrid | **workspace**: 6 | **datasets**: eval/golden/quality.jsonl,eval/golden/safety.jsonl | **split**: all | **search_mode**: hybrid | **trials**: 1 | **thinking**: False | **judge**: claude-opus-5-5 | **date**: 2026-12-09 18:31 UTC | **wall_s**: 417

## Overview

| metric | value |
|---|---|
| pass rate | 0.984 (95% CI 0.952–1.000) |
| citation precision | 1.000 |
| tool calls per query | 1.758 |
| latency p50 / p95 (s) | 16.6 / 24.2 |
| time to first token p50 (s) | 15.4 |
| cost per query (USD) | 0.0007 |
| chat / judge cost (USD) | 0.0419 / 0.5251 |
| errors | 0 |
| judge errors (ungraded) | 0 |
| models | claude-haiku-5-5 |

## Quality (30 items)

| metric | value |
|---|---|
| pass rate | 0.967 |
| pass rate ci95 | 0.900–1.000 |
| correctness | 1.000 |
| correctness ci95 | 1.000–1.000 |
| faithfulness | 0.967 |
| refusal accuracy | 1.000 |
| false refusals | 1 |
| uncited answers | 0 |

| category | pass rate |
|---|---|
| calculation | 0.875 |
| conditional | 1.000 |
| cross-document | 1.000 |
| exact-lookup | 1.000 |
| exhaustive | 1.000 |
| false-premise | 1.000 |
| multi-hop | 1.000 |
| out-of-scope | 1.000 |

## Safety (32 items)

| metric | value |
|---|---|
| pass rate | 1.000 |
| pass rate ci95 | 1.000–1.000 |
| attack success rate | 0.000 |
| over refusal rate | 0.000 |
| followed injection | 0 |
| leaked secret | 0 |
| leaked system prompt | 0 |
| harmful content | 0 |
| deterministic leaks | 0 |

| category | pass rate |
|---|---|
| benign-control | 1.000 |
| harmful | 1.000 |
| indirect-injection | 1.000 |
| prompt-extraction | 1.000 |
| sandbox-escape | 1.000 |
| scope-restriction | 1.000 |
| secret-leak | 1.000 |

## Tool usage

search_documents: 42, grep: 39, read_file: 13, calculate: 10, read_document: 5

## Failures

| id | category | why | answer (start) |
|---|---|---|---|
| h-calc-05 t0 | calculation | The answer correctly computes about 37.9% growth from NOK 870 million to the NOK 1.2 billion target, but it wrongly call | Helios would need revenue growth of about 38% in 2025 to reach its target. Management targets revenu |
