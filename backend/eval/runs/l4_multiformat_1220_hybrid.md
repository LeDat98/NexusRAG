# Eval report: l4_multiformat_1220_hybrid

**label**: l4_multiformat_1220_hybrid | **workspace**: 2 | **datasets**: eval/golden/multiformat.jsonl | **split**: all | **search_mode**: hybrid | **trials**: 1 | **thinking**: False | **judge**: claude-opus-5-5 | **date**: 2026-12-20 09:23 UTC | **wall_s**: 33

## Overview

| metric | value |
|---|---|
| pass rate | 1.000 (95% CI 1.000–1.000) |
| citation precision | 1.000 |
| tool calls per query | 2.625 |
| latency p50 / p95 (s) | 6.8 / 11.3 |
| time to first token p50 (s) | 6.2 |
| cost per query (USD) | 0.0010 |
| chat / judge cost (USD) | 0.0079 / 0.0725 |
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

search_documents: 8, grep: 6, calculate: 4, read_file: 3

## Paired comparison vs baseline

| metric | Δ (candidate − baseline) | 95% CI | p | better / tie / worse |
|---|---|---|---|---|
| pass | +0.0000 | +0.0000 … +0.0000 | 1.000 | 0/8/0 |
| correctness | +0.0000 | +0.0000 … +0.0000 | 1.000 | 0/8/0 |
| latency_s | -2.1037 * | -2.9650 … -1.3350 | 0.000 | 8/0/0 |
| cost_usd | +0.0003 * | +0.0000 … +0.0006 | 0.028 | 1/0/7 |
