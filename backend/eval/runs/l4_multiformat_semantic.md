# Eval report: l4_multiformat_semantic

**label**: l4_multiformat_semantic | **workspace**: 7 | **datasets**: eval/golden/multiformat.jsonl | **split**: all | **search_mode**: semantic | **trials**: 1 | **thinking**: False | **judge**: claude-opus-5-5 | **date**: 2026-12-09 17:53 UTC | **wall_s**: 41

## Overview

| metric | value |
|---|---|
| pass rate | 1.000 (95% CI 1.000–1.000) |
| citation precision | 1.000 |
| tool calls per query | 2.250 |
| latency p50 / p95 (s) | 7.8 / 15.3 |
| time to first token p50 (s) | 7.0 |
| cost per query (USD) | 0.0006 |
| chat / judge cost (USD) | 0.0049 / 0.0659 |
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

search_documents: 9, calculate: 5, read_document: 3, list_documents: 1
