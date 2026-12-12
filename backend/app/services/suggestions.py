"""
Grounded question suggestions
=============================

Two kinds, one pipeline:

* **follow-ups**: after an answer, up to three questions the reader could ask
  next, written from the passages that answer retrieved;
* **starters**: for an empty chat, questions sampled from the workspace's
  documents.

A suggestion is only shown when the system can answer it. The model proposes
candidates, each tied to one passage (its *basis*); a deterministic gate then
keeps a candidate only if

1. its basis is a real passage the caller may read;
2. every number, period and name in it appears in that passage, the
   document's name or the conversation (nothing invented);
3. the agent's retriever can find it: the first search stage (vector +
   keyword) run on the question returns the basis passage, or a passage that
   holds all of those terms, in its top results, and the cross-encoder the
   agent reranks with scores that evidence at or above the agent's own
   relevance threshold (``NEXUSRAG_MIN_RELEVANCE_SCORE``). The agent will
   find the evidence when the user clicks;
4. it is new: not a near-repeat of a question already asked or of another
   suggestion;
5. it has the shape of a short standalone question that names no passage ids.

No candidate is ever replaced with a generic question: when nothing passes,
nothing is shown.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Iterable

from app.services.llm.types import LLMMessage

logger = logging.getLogger(__name__)

MAX_SHOWN = 3
MAX_CANDIDATES = 5
MAX_PASSAGES = 12
PASSAGE_CHARS = 1200
RETRIEVE_TOP_K = 10
MIN_OVERLAP = 0.3
MAX_SIMILARITY = 0.6
MAX_PER_BASIS = 2
VERSION = 1


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------

@dataclass
class Passage:
    pid: str                    # id shown to the model
    document_id: int
    text: str
    doc_name: str = ""
    page_no: int = 0
    heading: str = ""
    chunk_index: int | None = None


@dataclass
class Hit:
    """One retrieved chunk."""
    document_id: int
    chunk_index: int | None
    text: str


Retriever = Callable[[str], Awaitable[list[Hit]]]
# (question, evidence texts) -> relevance score of each text
Scorer = Callable[[str, list[str]], Awaitable[list[float]]]


@dataclass
class GateResult:
    items: list[dict] = field(default_factory=list)
    candidates: int = 0
    rejected: dict[str, int] = field(default_factory=dict)
    timings_ms: dict[str, int] = field(default_factory=dict)
    # what was dropped and why, for measurement (not shown to users)
    dropped: list[dict] = field(default_factory=list)
    # the model call failed or its reply was unreadable: nothing was judged,
    # so the caller must not store this as "no suggestions"
    failed: bool = False

    def reject(self, reason: str, question: str = "") -> None:
        self.rejected[reason] = self.rejected.get(reason, 0) + 1
        if question and len(self.dropped) < MAX_CANDIDATES + 1:
            self.dropped.append({"text": question, "reason": reason})

    def to_json(self) -> dict:
        return {"version": VERSION, "items": self.items,
                "stats": {"candidates": self.candidates, "kept": len(self.items), "rejected": self.rejected,
                          "timings_ms": self.timings_ms, "dropped": self.dropped}}


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------

_STOP = set("""
a an the and or but of to in on at by for from with without about into over under than then that this these
those it its is are was were be been being do does did done have has had having what which who whom whose
when where why how much many more most less least any some all each every per vs versus via as if not no
can could would should will shall may might must there their they them we our you your i me my he she his her
also only just very between among within across after before during since until while both either neither
other another such same so too up down out off again further once here
là và của các những cho với trong trên dưới theo từ đến tại bởi về như thì mà nào gì sao bao nhiêu không có
được đã đang sẽ này đó kia khi nơi đâu ai vì nên hay hoặc cũng rất nhiều ít mỗi mọi một hai ba
""".split())

_QUESTION_WORDS = {"what", "which", "who", "whom", "whose", "when", "where", "why", "how", "is", "are", "was",
                   "were", "do", "does", "did", "can", "could", "would", "should", "will", "has", "have", "had"}

_FORBIDDEN = re.compile(
    r"\b(passages?|excerpts?|snippets?|citations?|đoạn trích|trích dẫn)\b|\[[A-Za-z0-9]{4}\]|\bbasis\b",
    re.IGNORECASE)

# numbers, but not the digits of a code such as "Atlas-7" or "Q3"
_NOT_CODE = r"(?<![\w.])(?<![^\W\d_]-)"
_NUM = re.compile(_NOT_CODE + r"\d{1,3}(?:,\d{3})+(?:\.\d+)?(?!\w)|" + _NOT_CODE + r"\d+(?:[.,]\d+)?(?![\w])")


def _value(tok: str) -> float | None:
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", tok):
        tok = tok.replace(",", "")
    else:
        tok = tok.replace(",", ".")
    try:
        return round(float(tok), 6)
    except ValueError:
        return None


def _numbers(text: str) -> set[float]:
    return {v for m in _NUM.finditer(text) if (v := _value(m.group(0))) is not None}


# What a number counts: "36.2%" is not "36.2 million". A question's number
# must appear in the passage with the same kind when it states one.
_KIND = re.compile(
    r"\s*(?:(%|percent\b|per cent\b|percentage points?\b|phần trăm\b|điểm phần trăm\b)|"
    r"(million\b|mn\b|m\b|triệu\b)|(billion\b|bn\b|tỷ\b|tỉ\b)|(thousand\b|k\b|nghìn\b|ngàn\b))",
    re.IGNORECASE)
_KIND_NAMES = ("%", "million", "billion", "thousand")


def _kinded_numbers(text: str) -> set[tuple[float, str | None]]:
    out: set[tuple[float, str | None]] = set()
    for m in _NUM.finditer(text):
        v = _value(m.group(0))
        if v is None:
            continue
        k = _KIND.match(text, m.end())
        kind = next((_KIND_NAMES[i] for i in range(4) if k and k.group(i + 1)), None)
        out.add((v, kind))
    return out


# Currencies written next to a number must be the passage's own: "EUR 870
# million" is false when the passage says NOK, even if EUR appears elsewhere.
_CURRENCY_ALIASES = {
    "$": ("$", "usd", "us dollar"), "usd": ("$", "usd", "us dollar"),
    "€": ("€", "eur", "euro"), "eur": ("€", "eur", "euro"),
    "£": ("£", "gbp", "pound"), "gbp": ("£", "gbp", "pound"),
    "¥": ("¥", "jpy", "yen"), "jpy": ("¥", "jpy", "yen"),
    "₫": ("₫", "vnd", "đồng"), "vnd": ("₫", "vnd", "đồng"),
}


_ISO_CURRENCIES = {"USD", "EUR", "GBP", "JPY", "CNY", "CHF", "NOK", "SEK", "DKK", "ISK", "PLN", "CZK", "HUF",
                   "VND", "THB", "SGD", "KRW", "INR", "AUD", "CAD", "NZD", "HKD", "IDR", "MYR", "PHP", "BRL"}


def _currencies(text: str) -> set[str]:
    """Currency codes and symbols written right before or after a number."""
    out: set[str] = set()
    for m in _NUM.finditer(text):
        before, after = text[max(0, m.start() - 5):m.start()], text[m.end():m.end() + 16]
        for frag, rx in ((before, r"(?:\b([A-Z]{3})|([$€£¥₫]))\s*$"),
                         (after, r"^\s*(?:(?:million|billion|thousand|bn|mn|m|k)\s+)?(?:([A-Z]{3})\b|([$€£¥₫]))")):
            c = re.search(rx, frag)
            if c and (c.group(2) or c.group(1) in _ISO_CURRENCIES):
                out.add((c.group(1) or c.group(2)).lower())
    return out


# Claims of change: "Why did X fall?" presupposes that X fell. The passage
# must say so too (any word of the same group), or the question rests on a
# false premise the reader would take as fact.
_CLAIMS = {
    "decrease": r"fall|falls|fell|fallen|falling|drop\w*|declin\w*|decreas\w*|cut|cuts|cutting|lower(?:ed|ing|s)?|"
                r"reduc\w*|shr[ia]nk\w*|shrunk|slow\w*|giảm|sụt|cắt",
    "increase": r"rise|rises|rising|risen|rose|grow\w*|grew|increas\w*|improv\w*|boost\w*|tăng",
    "close": r"clos(?:e|ed|es|ing|ure)|shut\w*|đóng cửa",
    "stop": r"stop\w*|halt\w*|discontinu\w*|ceas\w*|abandon\w*|scrap\w*|ngừng|dừng|bỏ",
    "open": r"open(?:ed|s|ing)?|launch\w*|introduc\w*|khánh thành|khai trương|ra mắt",
    "acquire": r"acqui\w*|merg\w*|bought|buy(?:s|ing)? out|sáp nhập|mua lại",
}
_CLAIM_RX = {g: re.compile(r"(?<!\w)(?:" + rx + r")(?!\w)", re.IGNORECASE) for g, rx in _CLAIMS.items()}


def unsupported_claims(question: str, haystack: str) -> list[str]:
    """Kinds of change the question asserts that ``haystack`` never mentions."""
    return [g for g, rx in _CLAIM_RX.items() if rx.search(question) and not rx.search(haystack)]


def _stem(tok: str) -> str:
    for suf in ("ing", "ies", "es", "ed", "s"):
        if len(tok) > 4 and tok.endswith(suf):
            return tok[: -len(suf)] + ("y" if suf == "ies" else "")
    return tok


def content_tokens(text: str) -> set[str]:
    toks = re.findall(r"\w+", text.lower())
    return {_stem(t) for t in toks if len(t) >= 3 and t not in _STOP and not t.isdigit()}


def similarity(a: str, b: str) -> float:
    ta, tb = content_tokens(a), content_tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def anchors(question: str) -> tuple[set[float], list[str]]:
    """Numbers, and names / codes / acronyms, that the question asserts exist."""
    nums = _numbers(question)
    words: list[str] = []
    raw = re.findall(r"[\w][\w'’\-./&]*", question)
    for i, tok in enumerate(raw):
        tok = re.sub(r"['’]s$", "", tok).strip(".-/&'’")
        if not tok or tok.isdigit() or re.fullmatch(r"[\d.,]+%?", tok):
            continue
        if len(tok) == 1:  # "I", "A": not a name
            continue
        has_digit = any(ch.isdigit() for ch in tok)
        is_acronym = len(tok) >= 2 and tok.isupper()
        is_proper = tok[0].isupper() and i > 0 and tok.lower() not in _QUESTION_WORDS
        if has_digit or is_acronym or is_proper:
            words.append(tok)
    for q in re.findall(r"[\"“”']([^\"“”']{3,60})[\"“”']", question):
        words.append(q.strip())
    return nums, words


def _has_word(haystack_lower: str, word: str) -> bool:
    return re.search(r"(?<!\w)" + re.escape(word.lower()) + r"(?!\w)", haystack_lower) is not None


def missing_anchors(question: str, haystack: str, names_haystack: str = "") -> list[str]:
    """Anchors of ``question`` that ``haystack`` does not contain.

    Names may also come from ``names_haystack`` (the other passages: an entity
    that exists in the documents), numbers only from ``haystack``: a figure
    borrowed from another passage would put a false premise in the question."""
    nums, words = anchors(question)
    have = _kinded_numbers(haystack)
    values = {v for v, _ in have}
    missing = []
    for v, kind in sorted(_kinded_numbers(question), key=lambda x: (x[0], x[1] or "")):
        if v not in values or (kind is not None and (v, kind) not in have):
            missing.append(f"{v:g}{kind or ''}" if kind == "%" else f"{v:g}" + (f" {kind}" if kind else ""))
    hay = haystack.lower()
    currencies = _currencies(question)
    for c in currencies:
        if not any(a in hay for a in _CURRENCY_ALIASES.get(c, (c,))):
            missing.append(c.upper())
    low = (haystack + "\n" + names_haystack).lower()
    missing += [w for w in words if w.lower() not in currencies   # judged above, aliases included
                and not _has_word(low, w) and w.lower() not in {m.lower() for m in missing}]
    return missing


def normalize_question(text: str) -> str:
    q = re.sub(r"\s+", " ", str(text or "")).strip().strip('"“”').strip()
    if q and q[-1] not in "?？":
        q = q.rstrip(".!") + "?"
    return q


def shape_problem(q: str) -> str | None:
    words = q.split()
    if len(words) < 3:
        return "too_short"
    if len(words) > 30 or len(q) > 180:
        return "too_long"
    if _FORBIDDEN.search(q):
        return "mentions_source"
    return None


def _chunk_key(chunk_id: str | None) -> tuple[int, int] | None:
    m = re.fullmatch(r"doc_(\d+)_chunk_(\d+)", chunk_id or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


# ---------------------------------------------------------------------------
# Passages
# ---------------------------------------------------------------------------

def passages_from_sources(sources: Iterable, doc_names: dict[int, str], allowed_docs: set[int] | None) -> list[Passage]:
    """Passages an answer retrieved (cited or not), document sources only."""
    out: list[Passage] = []
    seen: set[str] = set()
    for s in sources or []:
        s = s if isinstance(s, dict) else s.model_dump()
        doc = int(s.get("document_id") or 0)
        if doc <= 0 or s.get("source_type") in ("web", "data", "kg"):
            continue
        if allowed_docs is not None and doc not in allowed_docs:
            continue
        text = str(s.get("content") or "").strip()
        if len(text) < 40 or text[:200] in seen:
            continue
        seen.add(text[:200])
        key = _chunk_key(s.get("chunk_id"))
        heading = " > ".join(h for h in (s.get("heading_path") or []) if h)
        out.append(Passage(
            pid=str(s.get("index") or f"p{len(out) + 1}"), document_id=doc, text=text[:PASSAGE_CHARS],
            doc_name=doc_names.get(doc, ""), page_no=int(s.get("page_no") or 0), heading=heading,
            chunk_index=key[1] if key else None,
        ))
        if len(out) >= MAX_PASSAGES:
            break
    return out


def _density(text: str) -> float:
    """Prefer passages with facts: numbers, tables, enough text."""
    n = len(_numbers(text))
    table = text.count("|") >= 6
    length = len(text)
    return n + (3 if table else 0) + (2 if 300 <= length <= 2500 else 0) - (4 if length < 150 else 0)


def sample_passages(chunks_by_doc: dict[int, list[tuple[int, str]]], doc_names: dict[int, str],
                    per_doc: int = 2) -> list[Passage]:
    """A few fact-dense passages from each document, round-robin across documents."""
    picks: list[list[Passage]] = []
    for doc, chunks in chunks_by_doc.items():
        ranked = sorted(chunks, key=lambda c: -_density(c[1]))[:per_doc]
        picks.append([Passage(pid="", document_id=doc, text=t[:PASSAGE_CHARS], doc_name=doc_names.get(doc, ""),
                              chunk_index=idx) for idx, t in ranked])
    out: list[Passage] = []
    for rank in range(per_doc):
        for group in picks:
            if rank < len(group) and len(out) < MAX_PASSAGES:
                out.append(group[rank])
    for i, p in enumerate(out, 1):
        p.pid = f"p{i}"
    return out


def docs_fingerprint(docs: Iterable[tuple[int, object]]) -> str:
    """Key of a set of documents and their versions (starters are cached per key)."""
    raw = ";".join(f"{d}:{v}" for d, v in sorted(docs, key=lambda x: x[0]))
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


# ---------------------------------------------------------------------------
# Generation
# ---------------------------------------------------------------------------

_RULES = """\
Each question must:
- be answerable from ONE passage on its own; put that passage's id in "basis";
- use names, products, periods and terms exactly as that passage writes them, and never add a name, \
number or period the passage does not contain;
- stand alone (no "it", "they", "this"), with at most 15 words, in LANG;
- not mention passages, excerpts, sources or ids.
Return fewer questions rather than a weak or generic one; an empty list is fine.
Return JSON: {"suggestions": [{"question": "...", "basis": "<passage id>"}]}"""

_FOLLOWUP_SYSTEM = """\
You suggest what a user could ask next about their documents. You get the question they asked, \
the answer they just read, and passages from their documents.
Write up to MAX questions that a reader of this answer would plausibly want next: a detail, cause, \
comparison, related figure or consequence that the answer does NOT already state.
Stay on what the user is asking about (the same company, product, metric, rule or procedure): go one \
step deeper or to the next obvious question, never to an unrelated topic just because a passage about \
it is there. Passages marked (cited) are the ones the answer used; build on them first.
""" + _RULES

_STARTER_SYSTEM = """\
You suggest first questions a user could ask about their documents. You get passages from those \
documents. Write up to MAX questions about the most useful facts in them (figures, dates, causes, \
obligations, decisions), spread across different documents when possible.
""" + _RULES

_SCHEMA = {
    "type": "object",
    "properties": {"suggestions": {"type": "array", "items": {
        "type": "object",
        "properties": {"question": {"type": "string"}, "basis": {"type": "string"}},
        "required": ["question", "basis"], "additionalProperties": False,
    }}},
    "required": ["suggestions"], "additionalProperties": False,
}


def _format_passages(passages: list[Passage], cited: set[str] = frozenset()) -> str:
    parts = []
    for p in passages:
        where = " · ".join(x for x in (p.doc_name, f"p.{p.page_no}" if p.page_no else "", p.heading) if x)
        parts.append(f"[{p.pid}]{' (cited)' if p.pid in cited else ''} {where}\n{p.text}")
    return "\n\n".join(parts)


def parse_candidates(raw) -> list[tuple[str, str]]:
    return _parse(raw) or []


def _parse(raw) -> list[tuple[str, str]] | None:
    """Candidates in a reply; None when the reply has no readable JSON object
    with a ``suggestions`` list (an empty list is a valid answer)."""
    if isinstance(raw, dict):
        data = raw
    else:
        text = raw if isinstance(raw, str) else getattr(raw, "content", "") or ""
        m = re.search(r"\{.*\}", text, re.DOTALL)
        if not m:
            return None
        try:
            data = json.loads(m.group(0))
        except json.JSONDecodeError:
            return None
    items = data.get("suggestions") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return None
    out = []
    for it in items or []:
        if isinstance(it, dict) and it.get("question") and it.get("basis"):
            out.append((str(it["question"]), str(it["basis"]).strip().strip("[]")))
    return out[:MAX_CANDIDATES]


async def propose(provider, system: str, prompt: str) -> list[tuple[str, str]] | None:
    """One model call; never raises. None when the call failed or the reply
    could not be read."""
    messages = [LLMMessage(role="user", content=prompt)]
    try:
        if hasattr(provider, "acomplete_json"):
            data, _ = await provider.acomplete_json(messages, schema=_SCHEMA, system_prompt=system,
                                                    max_tokens=800, effort="low")
            candidates = _parse(data or {})
        else:
            candidates = _parse(await provider.acomplete(messages, system_prompt=system, max_tokens=800))
    except Exception as e:  # suggestions are optional
        logger.warning("Suggestion generation failed: %s", e)
        return None
    if candidates is None:
        logger.warning("Suggestion reply could not be read")
    return candidates


def _language_hint(text: str) -> str:
    vi = re.search(r"[ăâđêôơưạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹ]", text.lower())
    return "Vietnamese" if vi else "the language of the user's question"


# ---------------------------------------------------------------------------
# Gate
# ---------------------------------------------------------------------------

async def gate(
    candidates: list[tuple[str, str]],
    passages: list[Passage],
    retrieve: Retriever | None,
    *,
    score: Scorer | None = None,
    min_score: float = 0.0,
    conversation: str = "",
    asked: Iterable[str] = (),
    limit: int = MAX_SHOWN,
) -> GateResult:
    res = GateResult(candidates=len(candidates))
    by_id = {p.pid: p for p in passages}
    corpus = "\n".join(f"{p.doc_name}\n{p.text}" for p in passages)
    asked = [a for a in asked if a]
    used_basis: dict[str, int] = {}
    for raw_q, pid in candidates:
        if len(res.items) >= limit:
            break
        q = normalize_question(raw_q)
        problem = shape_problem(q)
        if problem:
            res.reject(problem, q)
            continue
        p = by_id.get(pid)
        if p is None:
            res.reject("unknown_basis", q)
            continue
        if used_basis.get(pid, 0) >= MAX_PER_BASIS:
            res.reject("same_basis", q)
            continue
        strict = "\n".join((p.text, p.doc_name, p.heading, conversation))
        if missing_anchors(q, strict, corpus):
            res.reject("ungrounded_terms", q)
            continue
        if unsupported_claims(q, strict):
            res.reject("unsupported_claim", q)
            continue
        qt = content_tokens(q)
        if not qt or len(qt & content_tokens(p.text + " " + p.heading)) / len(qt) < MIN_OVERLAP:
            res.reject("off_basis", q)
            continue
        if any(similarity(q, a) >= MAX_SIMILARITY for a in asked) or \
                any(similarity(q, s["text"]) >= MAX_SIMILARITY for s in res.items):
            res.reject("repeat", q)
            continue
        found = await _retrievable(q, p, retrieve)
        if found is None:
            res.reject("not_retrievable", q)
            continue
        rank, evidence = found
        relevance = None
        if score is not None:
            try:
                relevance = max(await score(q, evidence))
            except Exception as e:
                logger.warning("Suggestion relevance check failed: %s", e)
                res.reject("not_relevant", q)
                continue
            if relevance < min_score:
                res.reject("not_relevant", q)
                continue
        used_basis[pid] = used_basis.get(pid, 0) + 1
        res.items.append({
            "text": q,
            "basis": {"document_id": p.document_id, "doc_name": p.doc_name, "page_no": p.page_no,
                      "heading": p.heading, "chunk_index": p.chunk_index},
            "rank": rank,
            "relevance": round(relevance, 3) if relevance is not None else None,
        })
    return res


async def _retrievable(q: str, p: Passage, retrieve: Retriever | None) -> tuple[int, list[str]] | None:
    """(1-based rank of the first evidence for ``q`` among the retriever's
    results, evidence texts), or None when nothing is found."""
    if retrieve is None:
        return None
    try:
        hits = await retrieve(q)
    except Exception as e:
        logger.warning("Suggestion retrieval check failed: %s", e)
        return None
    nums, words = anchors(q)
    rank, evidence = None, []
    for i, h in enumerate(hits[:RETRIEVE_TOP_K], 1):
        if h.document_id == p.document_id and p.chunk_index is not None and h.chunk_index == p.chunk_index:
            ok = True
        elif nums or words:
            ok = not missing_anchors(q, h.text) and (
                h.document_id == p.document_id or similarity(h.text[:PASSAGE_CHARS], p.text) > 0.3)
        else:
            ok = h.document_id == p.document_id and similarity(h.text[:PASSAGE_CHARS], p.text) > 0.5
        if ok:
            rank = rank or i
            evidence.append(h.text)
            if len(evidence) == 2:
                break
    return (rank, evidence) if rank else None


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------

async def followups(provider, retrieve: Retriever | None, *, question: str, answer: str,
                    passages: list[Passage], asked: list[str], score: Scorer | None = None,
                    min_score: float = 0.0) -> GateResult:
    if not passages or not question.strip():
        return GateResult()
    cited = {p.pid for p in passages if f"[{p.pid}]" in answer}
    prompt = (f"Question: {question.strip()[:1000]}\n\nAnswer:\n{answer.strip()[:4000]}\n\n"
              f"Passages:\n{_format_passages(passages, cited)}\n\nJSON:")
    system = _FOLLOWUP_SYSTEM.replace("MAX", str(MAX_CANDIDATES)).replace("LANG", _language_hint(question))
    t0 = time.monotonic()
    candidates = await propose(provider, system, prompt)
    t1 = time.monotonic()
    if candidates is None:
        return GateResult(failed=True, timings_ms={"generate": int((t1 - t0) * 1000)})
    res = await gate(candidates, passages, retrieve, score=score, min_score=min_score,
                     conversation=question + "\n" + answer, asked=[question, *asked])
    res.timings_ms = {"generate": int((t1 - t0) * 1000), "verify": int((time.monotonic() - t1) * 1000)}
    return res


async def starters(provider, retrieve: Retriever | None, *, passages: list[Passage], limit: int = 4,
                   score: Scorer | None = None, min_score: float = 0.0) -> GateResult:
    if not passages:
        return GateResult()
    sample = " ".join(p.text[:300] for p in passages[:4])
    lang = "Vietnamese" if _language_hint(sample) == "Vietnamese" else "the language of the passages"
    system = _STARTER_SYSTEM.replace("MAX", str(MAX_CANDIDATES + 1)).replace("LANG", lang)
    t0 = time.monotonic()
    candidates = await propose(provider, system, f"Passages:\n{_format_passages(passages)}\n\nJSON:")
    t1 = time.monotonic()
    if candidates is None:
        return GateResult(failed=True, timings_ms={"generate": int((t1 - t0) * 1000)})
    res = await gate(candidates, passages, retrieve, score=score, min_score=min_score, limit=limit)
    res.timings_ms = {"generate": int((t1 - t0) * 1000), "verify": int((time.monotonic() - t1) * 1000)}
    return res


# ---------------------------------------------------------------------------
# Wiring to the real retriever
# ---------------------------------------------------------------------------

def make_retriever(db, workspace_id: int, document_ids: list[int]) -> Retriever | None:
    """The first search stage of the chat agent's retriever (vector +
    keyword, fused), limited to ``document_ids``: explicit ids keep the
    caller's access rules and skip the knowledge-graph lookup."""
    if not document_ids:
        return None
    from app.services.nexus_rag_service import NexusRAGService
    from app.services.rag_service import get_rag_service

    svc = get_rag_service(db, workspace_id)
    if not isinstance(svc, NexusRAGService):
        return None

    async def retrieve(q: str) -> list[Hit]:
        chunks = await svc.retriever.first_stage(q, document_ids, limit=RETRIEVE_TOP_K)
        return [Hit(int(c.document_id), getattr(c, "chunk_index", None), str(c.content or "")) for c in chunks]

    return retrieve


def make_scorer() -> tuple[Scorer | None, float]:
    """The agent's cross-encoder and its relevance threshold."""
    from app.core.config import settings
    from app.services.reranker import get_reranker_service

    reranker = get_reranker_service()

    async def score(q: str, texts: list[str]) -> list[float]:
        results = await asyncio.to_thread(reranker.rerank, q, texts)
        return [r.score for r in results]

    return score, settings.NEXUSRAG_MIN_RELEVANCE_SCORE


_locks: dict[str, asyncio.Lock] = {}


def lock_for(key: str) -> asyncio.Lock:
    """One generation at a time per message / starter set (in this process)."""
    if len(_locks) > 2000:
        for k in [k for k, lk in _locks.items() if not lk.locked()][:1000]:
            _locks.pop(k, None)
    return _locks.setdefault(key, asyncio.Lock())
