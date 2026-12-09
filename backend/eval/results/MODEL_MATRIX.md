# Model matrix — hard question set (25 questions)

Corpus: the 5-document eval corpus in `backend/eval/` (workspace with contextual chunks,
128-token chunks, bge-m3 + bge-reranker-v2-m3, KG off). Answers judged by Claude Opus 5.5
(Sonnet 5.5 as fallback when the judge declines). "all" = every agent tool
(search, read_document, list_documents, calculate); "search" = search tool only.
"low" = low effort / no extended thinking, "thinking" = adaptive thinking.

| run | correctness | faithfulness | false refusals | cross-doc | chat $ (25 q) | s/question |
|---|---|---|---|---|---|---|
| all · Fable 5.2 · low | 1.000 | 0.960 | 0 | 1.00 | 1.212 | 23.4 |
| all · Fable 5.2 · thinking | 1.000 | 0.920 | 0 | 1.00 | 1.443 | 27.5 |
| all · Opus 5.5 · low | 1.000 | 0.920 | 0 | 1.00 | 0.504 | 38.3* |
| all · Opus 5.5 · thinking | 1.000 | 0.920 | 1 | 1.00 | 0.708 | 49.3* |
| all · Sonnet 5.5 · low | 0.979 | 1.000 | 0 | 1.00 | 0.245 | 25.6 |
| all · Sonnet 5.5 · thinking | 1.000 | 0.920 | 1 | 1.00 | 0.303 | 18.4 |
| all · Haiku 5.5 · low | 0.979 | 1.000 | 1 | 1.00 | 0.017 | 26.6 |
| all · Haiku 5.5 · thinking | 1.000 | 0.960 | 0 | 1.00 | 0.024 | 28.7 |
| search · Fable 5.2 · low | 0.938 | 1.000 | 1 | 0.75 | 1.089 | 24.3 |
| search · Opus 5.5 · low | 0.917 | 0.960 | 3 | 0.50 | 0.494 | 22.2 |
| search · Sonnet 5.5 · low | 0.917 | 1.000 | 2 | 0.63 | 0.223 | 20.1 |
| search · Haiku 5.5 · low | 1.000 | 0.960 | 1 | 1.00 | 0.013 | 20.5 |

\* measured while a second API process competed for the 4-core CPU (local embedding and
reranking), so latency is inflated; quality and cost are unaffected.

Takeaways
- With the full tool set every model reaches 0.98–1.00 correctness; differences of
  0.04 in faithfulness are one answer out of 25 and within noise.
- The full tool set matters more than the model: search-only drops cross-document
  correctness to 0.50–0.75 for the larger models, which stop after a few searches and
  hedge instead of reading the documents.
- Haiku 5.5 is 15–80x cheaper than the others at the same quality on this set, so it
  stays the default chat model; Sonnet 5.5 / Opus 5.5 are the step up for harder,
  open-ended corpora.
