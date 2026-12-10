"""
Live smoke test for the Anthropic (Claude) LLM provider.
=========================================================

Exercises every code path NexusRAG uses an LLM for, against the real API:

  1. Table captioning        — provider.complete()           (document parser)
  2. Image captioning        — provider.complete() + image   (document parser)
  3. KG-style completion     — provider.acomplete() with a system-role message
                               and history                   (LightRAG adapter)
  4. Thinking                — provider.acomplete(think=True) (/rag/chat)
  5. Agent: document question → search_documents tool call, cited answer
  6. Agent: greeting         → answers directly, no tool call
  7. Agent: thinking on + an image inside the tool result
  8. Agent: force_search     → pre-search path, no tools
  9. Agent: follow-up turn with chat history

Retrieval is stubbed (no Postgres / ChromaDB needed): ``search_documents``
returns a fixed set of fake document sources about a fictional company.

Usage (from backend/)::

    ANTHROPIC_API_KEY=... python scripts/test_anthropic_provider.py claude-haiku-5-5
    ANTHROPIC_API_KEY=... python scripts/test_anthropic_provider.py claude-sonnet-5-5

Exit code is non-zero if any check fails.
"""
from __future__ import annotations

import asyncio
import io
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

MODEL = sys.argv[1] if len(sys.argv) > 1 else "claude-sonnet-5-5"
os.environ["LLM_PROVIDER"] = "anthropic"
os.environ["ANTHROPIC_MODEL"] = MODEL
if not os.environ.get("ANTHROPIC_API_KEY"):
    sys.exit("Set ANTHROPIC_API_KEY first.")

from app.api import chat_agent  # noqa: E402
from app.api.chat_prompt import DEFAULT_SYSTEM_PROMPT, HARD_SYSTEM_PROMPT  # noqa: E402
from app.schemas.rag import ChatImageRef, ChatSourceChunk  # noqa: E402
from app.services.llm import get_llm_provider  # noqa: E402
from app.services.llm.types import LLMImagePart, LLMMessage, LLMResult  # noqa: E402

RESULTS: list[tuple[str, bool, float, str]] = []

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

FAKE_CHUNKS = [
    ("Báo cáo thường niên 2024 của Công ty Sao Mai: Doanh thu thuần năm 2024 đạt "
     "4.850 tỷ VNĐ, tăng 12% so với năm 2023 (4.330 tỷ VNĐ).", 3),
    ("Lợi nhuận sau thuế năm 2024 đạt 612 tỷ VNĐ. ROE, 2023 = 12,8%; ROE, 2024 = 14,1%.", 4),
    ("Công ty Sao Mai có 3 nhà máy: Hải Phòng, Bình Dương và Đà Nẵng. Nhà máy Đà Nẵng "
     "khánh thành tháng 9/2024 với công suất 120.000 tấn/năm.", 7),
]


def _make_chart_png() -> bytes:
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (480, 300), "white")
    d = ImageDraw.Draw(img)
    d.text((140, 10), "Revenue by year (billion VND)", fill="black")
    for i, (year, val) in enumerate([("2022", 3900), ("2023", 4330), ("2024", 4850)]):
        x = 80 + i * 130
        h = int(val / 20)
        d.rectangle([x, 270 - h, x + 70, 270], fill=(40, 90, 200))
        d.text((x + 15, 275), year, fill="black")
        d.text((x + 15, 255 - h), str(val), fill="black")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


CHART_PNG = _make_chart_png()
SEARCH_CALLS: list[str] = []
WITH_IMAGE = {"on": False}


async def fake_search(workspace_id, query, top_k, db, existing_ids, **opts):
    SEARCH_CALLS.append(query)
    if opts.get("extra_queries"):
        SEARCH_CALLS.extend(f"(alt) {q}" for q in opts["extra_queries"])
    sources, parts = [], []
    for content, page in FAKE_CHUNKS:
        cid = chat_agent._generate_citation_id(existing_ids)
        existing_ids.add(cid)
        sources.append(ChatSourceChunk(
            index=cid, chunk_id=f"c-{cid}", content=content, document_id=1, page_no=page,
        ))
        parts.append(f"Source [{cid}] (bao_cao_2024.pdf, page {page}):\n{content}")
    context = "\n\n---\n\n".join(parts)
    images, img_parts = [], []
    if WITH_IMAGE["on"]:
        rid = chat_agent._generate_citation_id(existing_ids)
        existing_ids.add(rid)
        images.append(ChatImageRef(ref_id=rid, image_id="img1", document_id=1, page_no=3,
                                   caption="Revenue bar chart 2022-2024"))
        img_parts.append({"inline_data": {"mime_type": "image/png", "data": CHART_PNG},
                          "img_ref_id": rid, "page_no": 3})
        context += f"\n\nDocument Images:\n- [IMG-{rid}] Page 3: Revenue bar chart 2022-2024"
    return context, sources, images, img_parts


chat_agent._execute_search_documents = fake_search
SYSTEM_PROMPT = DEFAULT_SYSTEM_PROMPT + HARD_SYSTEM_PROMPT


def record(name: str, ok: bool, t0: float, detail: str) -> None:
    dt = time.time() - t0
    RESULTS.append((name, ok, dt, detail))
    mark = "PASS" if ok else "FAIL"
    print(f"[{mark}] {name} ({dt:.1f}s) — {detail}", flush=True)


async def run_agent(message, *, history=None, thinking=False, force_search=False):
    SEARCH_CALLS.clear()
    events: dict[str, list] = {}
    async for ev in chat_agent.agent_chat_stream(
        workspace_id=1, message=message, history=history or [],
        enable_thinking=thinking, db=None, system_prompt=SYSTEM_PROMPT,
        force_search=force_search,
    ):
        events.setdefault(ev["event"], []).append(ev["data"])
    complete = events.get("complete", [{}])[-1]
    return events, complete


def cited_ids(answer: str) -> set[str]:
    return set(re.findall(r"\[([a-z0-9]{4})\]", answer))


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

async def main() -> int:
    provider = get_llm_provider()
    print(f"=== Model: {MODEL} | provider: {type(provider).__name__} ===", flush=True)

    # 1. Table captioning (sync complete, as used by the parser)
    t0 = time.time()
    table = "| Năm | Doanh thu |\n|---|---|\n| 2023 | 4.330 |\n| 2024 | 4.850 |"
    out = await asyncio.to_thread(provider.complete, [LLMMessage(
        role="user",
        content="Summarize this table in 1-2 sentences (purpose, key values):\n" + table,
    )])
    record("table caption (complete)", isinstance(out, str) and "4" in out, t0, out[:120])

    # 2. Image captioning (vision)
    t0 = time.time()
    out = await asyncio.to_thread(provider.complete, [LLMMessage(
        role="user",
        content="Describe this image in one sentence, including the specific numbers shown.",
        images=[LLMImagePart(data=CHART_PNG, mime_type="image/png")],
    )])
    record("image caption (vision)", "4850" in out.replace(",", "").replace(".", ""), t0, out[:140])

    # 3. KG-style call: system-role message + history (LightRAG adapter path)
    t0 = time.time()
    out = await provider.acomplete([
        LLMMessage(role="system", content=(
            "Extract entities. Output one per line as: entity<|>type. No other text.")),
        LLMMessage(role="user", content="Text: Công ty Sao Mai opened a factory in Đà Nẵng in 2024."),
    ], temperature=0.0, max_tokens=4096)
    record("KG extraction (system msg)", "<|>" in out and "Sao Mai" in out, t0,
           out.replace("\n", " | ")[:140])

    # 4. Thinking (LLMResult)
    t0 = time.time()
    res = await provider.acomplete(
        [LLMMessage(role="user", content=(
            "A factory produces 120,000 tonnes/year and runs 300 days. Another runs at "
            "2/3 of that daily rate for 360 days. Total yearly output of both? Answer with the number."))],
        max_tokens=8000, think=True,
    )
    ok = isinstance(res, LLMResult) and "216" in res.content.replace(",", "").replace(".", "")
    record("thinking (acomplete think=True)", ok, t0,
           f"answer={res.content.strip()[:60]!r} thinking_chars={len(res.thinking)}")

    # 5. Agent: document question → tool call + citations
    t0 = time.time()
    events, done = await run_agent("Doanh thu năm 2024 của Sao Mai là bao nhiêu và tăng bao nhiêu?")
    ans = done.get("answer", "")
    src_ids = {s["index"] for s in done.get("sources", [])}
    ok = bool(SEARCH_CALLS) and "4.850" in ans.replace("4850", "4.850") and bool(cited_ids(ans) & src_ids)
    record("agent: tool call + cited answer", ok, t0,
           f"search={SEARCH_CALLS} cites={sorted(cited_ids(ans) & src_ids)} | {ans[:120]!r}")

    # 6. Agent: greeting → no tool call
    t0 = time.time()
    events, done = await run_agent("Xin chào!")
    ans = done.get("answer", "")
    record("agent: greeting, no search", not SEARCH_CALLS and len(ans) > 0, t0,
           f"search={SEARCH_CALLS} | {ans[:80]!r}")

    # 7. Agent: thinking on + image in tool result
    WITH_IMAGE["on"] = True
    t0 = time.time()
    events, done = await run_agent(
        "Biểu đồ doanh thu cho thấy xu hướng gì qua các năm 2022-2024? Kèm hình minh hoạ.",
        thinking=True)
    WITH_IMAGE["on"] = False
    ans = done.get("answer", "")
    n_think = len(events.get("thinking", []))
    has_img = bool(re.search(r"\[IMG-[a-z0-9]{4}\]", ans))
    ok = bool(SEARCH_CALLS) and len(ans) > 50 and "error" not in events
    record("agent: thinking + image tool_result", ok, t0,
           f"thinking_events={n_think} img_ref={has_img} | {ans[:100]!r}")

    # 8. force_search path (no tools)
    t0 = time.time()
    events, done = await run_agent("Sao Mai có bao nhiêu nhà máy?", force_search=True)
    ans = done.get("answer", "")
    record("agent: force_search", "3" in ans and bool(cited_ids(ans)), t0, f"{ans[:120]!r}")

    # 9. Follow-up with history
    t0 = time.time()
    history = [
        {"role": "user", "content": "Doanh thu 2024 của Sao Mai?"},
        {"role": "assistant", "content": "Doanh thu thuần năm 2024 đạt 4.850 tỷ VNĐ."},
    ]
    events, done = await run_agent("Còn ROE năm đó thì sao?", history=history)
    ans = done.get("answer", "")
    record("agent: follow-up with history", bool(SEARCH_CALLS) and "14,1" in ans.replace("14.1", "14,1"),
           t0, f"search={SEARCH_CALLS} | {ans[:120]!r}")

    failed = [r for r in RESULTS if not r[1]]
    total = sum(r[2] for r in RESULTS)
    print(f"=== {MODEL}: {len(RESULTS) - len(failed)}/{len(RESULTS)} passed, {total:.1f}s total ===")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
