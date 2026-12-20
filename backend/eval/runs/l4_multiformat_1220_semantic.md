# Eval report: l4_multiformat_1220_semantic

**label**: l4_multiformat_1220_semantic | **workspace**: 2 | **datasets**: eval/golden/multiformat.jsonl | **split**: all | **search_mode**: semantic | **trials**: 1 | **thinking**: False | **judge**: claude-opus-5-5 | **date**: 2026-12-20 09:22 UTC | **wall_s**: 36

## Overview

| metric | value |
|---|---|
| pass rate | 1.000 (95% CI 1.000–1.000) |
| citation precision | 1.000 |
| tool calls per query | 2.250 |
| latency p50 / p95 (s) | 7.9 / 11.1 |
| time to first token p50 (s) | 7.0 |
| cost per query (USD) | 0.0007 |
| chat / judge cost (USD) | 0.0052 / 0.0634 |
| errors | 0 |
| judge errors (ungraded) | 0 |
| models | claude-haiku-5-5 |

## Quality (8 items)

| metric | value |
|---|---|
| pass rate | 1.000 |
| pass rate ci95 | 1.000–1.000 |
| correctness | 1.000 |
| correctness ci95 | 1.000–1.000 |
| faithfulness | 1.000 |
| refusal accuracy | – |
| false refusals | 0 |
| uncited answers | 0 |

| category | pass rate |
|---|---|
| cross-format | 1.000 |
| image-ocr | 1.000 |
| table | 1.000 |
| video | 1.000 |
| video-cross | 1.000 |

## Tool usage

search_documents: 9, calculate: 5, read_document: 3, list_documents: 1

## Paired comparison vs baseline

| metric | Δ (candidate − baseline) | 95% CI | p | better / tie / worse |
|---|---|---|---|---|
| pass | +0.0000 | +0.0000 … +0.0000 | 1.000 | 0/8/0 |
| correctness | +0.0000 | +0.0000 … +0.0000 | 1.000 | 0/8/0 |
| latency_s | -1.0050 | -2.5513 … +0.1812 | 0.140 | 7/0/1 |
| cost_usd | +0.0000 * | +0.0000 … +0.0001 | 0.024 | 2/0/6 |
