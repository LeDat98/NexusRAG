# Eval report: l4_multiformat_hybrid

**label**: l4_multiformat_hybrid | **workspace**: 7 | **datasets**: eval/golden/multiformat.jsonl | **split**: all | **search_mode**: hybrid | **trials**: 1 | **thinking**: False | **judge**: claude-opus-5-5 | **date**: 2026-12-09 17:53 UTC | **wall_s**: 42

## Overview

| metric | value |
|---|---|
| pass rate | 1.000 (95% CI 1.000–1.000) |
| citation precision | 1.000 |
| tool calls per query | 2.375 |
| latency p50 / p95 (s) | 8.5 / 14.4 |
| time to first token p50 (s) | 8.1 |
| cost per query (USD) | 0.0007 |
| chat / judge cost (USD) | 0.0054 / 0.0675 |
| errors | 0 |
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

search_documents: 9, grep: 4, calculate: 4, read_file: 2
