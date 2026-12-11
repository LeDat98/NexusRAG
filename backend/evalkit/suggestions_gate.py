"""
Golden evaluation of the suggestion gate (design 08 §F1)
=======================================================

Each case in ``eval/golden/suggestions.jsonl`` is one candidate question, the
passage it claims as its basis (a section of an eval-corpus document) and the
expected verdict: ``keep`` (answerable from that passage) or ``reject``
(fabricated, off-topic, badly shaped, a repeat...). Cases are written by hand
over the five eval-corpus documents, in English and Vietnamese. ``generated``
cases are added at load time: every kept question that holds a number or a
year is turned into a fabricated one by changing that number or year to one
the basis passage does not contain.

Two modes:

* **offline** (default, used by the test suite): passages are the sections of
  the corpus files, and the retrieval check runs on a small BM25 index over
  those sections. No database, no model, no network. The relevance check
  (cross-encoder) is skipped.
* **integrated** (``--workspace``): passages are the real chunks of a golden
  workspace (``python -m evalkit setup``), and the gate uses the agent's own
  first-stage retriever and cross-encoder, exactly as in production. Still no
  LLM call: costs nothing.

Each case is gated on its own (limit 1), so that the per-basis cap and the
novelty check between candidates do not hide what the gate thinks of it.

Metrics: the share of ``reject`` cases blocked and of ``keep`` cases kept,
overall and per category, each with a 95% Wilson interval.
"""
from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from app.services import suggestions as sg
from app.services.document_names import derive_display_name

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = ROOT / "eval" / "golden" / "suggestions.jsonl"
CORPUS = ROOT / "eval" / "corpus"


# ---------------------------------------------------------------------------
# Cases
# ---------------------------------------------------------------------------

@dataclass
class Case:
    id: str
    doc: str
    basis: str
    expect: str              # keep | reject
    category: str
    question: str
    why: str = ""
    context: str = "doc"     # doc: the basis document's passages; corpus: every document's
    conversation: str = ""
    asked: list[str] = field(default_factory=list)
    generated: bool = False
    split: str = "dev"       # dev: cases the gate was tuned on; test: held out, written after tuning


@dataclass
class Section:
    document_id: int
    doc: str
    index: int
    heading: str
    text: str


def load_sections(corpus: Path = CORPUS) -> list[Section]:
    """Every ``## `` section of every corpus file (document ids 1..n by file name)."""
    out: list[Section] = []
    for doc_id, path in enumerate(sorted(corpus.glob("*.md")), 1):
        parts = re.split(r"^## ", path.read_text(), flags=re.MULTILINE)
        for i, part in enumerate(parts[1:]):
            heading, _, body = part.partition("\n")
            out.append(Section(doc_id, path.name, i, heading.strip(), body.strip()))
    return out


def _perturb(n: float) -> float:
    """A plausible wrong value: about 13% off, same number of decimals."""
    v = n * 1.13 if n else 7
    return round(v) if float(n).is_integer() else round(v, 1)


def generated_cases(cases: list[Case], sections: list[Section]) -> list[Case]:
    """Fabricated twins of kept questions: one number, or one year, changed."""
    by_key = {(s.doc, s.heading): s for s in sections}
    out: list[Case] = []
    for c in cases:
        if c.expect != "keep" or c.generated:
            continue
        sec = by_key[(c.doc, c.basis)]
        have = sg._numbers(sec.text + " " + sec.heading + " " + c.conversation)
        for m in sg._NUM.finditer(c.question):
            tok = m.group(0)
            value = next(iter(sg._numbers(tok)), None)
            if value is None:
                continue
            is_year = 1990 <= value <= 2035 and float(value).is_integer()
            wrong = value - 2 if is_year else _perturb(value)
            if wrong in have:
                continue
            text = str(int(wrong)) if float(wrong).is_integer() else (
                f"{wrong:g}".replace(".", ",") if "," in tok and "." not in tok else f"{wrong:g}")
            out.append(Case(
                id=f"{c.id}-gen", doc=c.doc, basis=c.basis, expect="reject",
                category="generated_wrong_year" if is_year else "generated_wrong_number",
                question=c.question[:m.start()] + text + c.question[m.end():],
                why=f"{tok} changed to {text}", context=c.context, conversation=c.conversation,
                asked=c.asked, generated=True, split=c.split))
            break
    return out


def load_cases(path: Path = GOLDEN, sections: list[Section] | None = None, with_generated: bool = True) -> list[Case]:
    cases = [Case(**json.loads(line)) for line in path.read_text().splitlines() if line.strip()]
    if with_generated:
        cases += generated_cases(cases, sections or load_sections())
    return cases


# ---------------------------------------------------------------------------
# Offline retrieval: BM25 over the corpus sections
# ---------------------------------------------------------------------------

def _tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"\w+", text.lower()) if t not in sg._STOP]


class BM25:
    def __init__(self, sections: list[Section], k1: float = 1.5, b: float = 0.75):
        self.sections = sections
        self.docs = [_tokens(s.heading + " " + s.text) for s in sections]
        self.avg = sum(map(len, self.docs)) / max(1, len(self.docs))
        df: dict[str, int] = defaultdict(int)
        for d in self.docs:
            for t in set(d):
                df[t] += 1
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self.k1, self.b = k1, b

    def search(self, query: str, k: int = sg.RETRIEVE_TOP_K) -> list[Section]:
        q = _tokens(query)
        scores = []
        for i, d in enumerate(self.docs):
            tf: dict[str, int] = defaultdict(int)
            for t in d:
                tf[t] += 1
            s = sum(self.idf.get(t, 0) * tf[t] * (self.k1 + 1)
                    / (tf[t] + self.k1 * (1 - self.b + self.b * len(d) / self.avg)) for t in q if t in tf)
            if s > 0:
                scores.append((s, i))
        return [self.sections[i] for _, i in sorted(scores, reverse=True)[:k]]


# ---------------------------------------------------------------------------
# Running the gate
# ---------------------------------------------------------------------------

def _passages(sections: list[Section], docs: set[str]) -> list[sg.Passage]:
    out = []
    for s in sections:
        if s.doc in docs:
            out.append(sg.Passage(pid=f"p{len(out) + 1}", document_id=s.document_id, text=s.text,
                                  doc_name=derive_display_name(s.doc), heading=s.heading, chunk_index=s.index))
    return out


async def run_offline(cases: list[Case], sections: list[Section] | None = None) -> list[dict]:
    sections = sections or load_sections()
    index = BM25(sections)
    all_docs = {s.doc for s in sections}

    async def retrieve(q: str) -> list[sg.Hit]:
        return [sg.Hit(s.document_id, s.index, s.text) for s in index.search(q)]

    out = []
    for c in cases:
        passages = _passages(sections, all_docs if c.context == "corpus" else {c.doc})
        basis = next(p for p in passages if derive_display_name(c.doc) == p.doc_name and p.heading == c.basis)
        res = await sg.gate([(c.question, basis.pid)], passages, retrieve,
                            conversation=c.conversation, asked=c.asked, limit=1)
        out.append(_record(c, res))
    return out


def _norm(text: str) -> str:
    return re.sub(r"\W+", " ", text).strip().lower()


async def run_integrated(cases: list[Case], workspace_id: int, sections: list[Section] | None = None) -> list[dict]:
    """The gate as in production: the workspace's real chunks, the agent's
    first-stage retriever and its cross-encoder. Needs the backend's database,
    vector store and models (same environment as the API); no LLM call."""
    from sqlalchemy import select

    from app.core.database import AsyncSessionLocal
    from app.models.document import Document
    from app.models.document_chunk import DocumentChunk

    sections = sections or load_sections()
    score, min_score = sg.make_scorer()
    out = []
    async with AsyncSessionLocal() as db:
        docs = (await db.execute(select(Document).where(Document.workspace_id == workspace_id))).scalars().all()
        by_file = {d.original_filename: d for d in docs}
        missing = sorted({c.doc for c in cases} - by_file.keys())
        if missing:
            raise SystemExit(f"workspace {workspace_id} lacks {missing}; run `python -m evalkit setup` first")
        chunks: dict[int, list[DocumentChunk]] = defaultdict(list)
        rows = (await db.execute(select(DocumentChunk).where(DocumentChunk.workspace_id == workspace_id)
                                 .order_by(DocumentChunk.document_id, DocumentChunk.chunk_index))).scalars().all()
        for ch in rows:
            chunks[ch.document_id].append(ch)
        retrieve = sg.make_retriever(db, workspace_id, sorted({d.id for d in docs}))

        def passages_for(files: set[str]) -> list[sg.Passage]:
            ps = []
            for f in sorted(files):
                d = by_file[f]
                for ch in chunks[d.id]:
                    ps.append(sg.Passage(pid=f"p{len(ps) + 1}", document_id=d.id, text=ch.content[:sg.PASSAGE_CHARS],
                                         doc_name=d.display_name or derive_display_name(f),
                                         heading=str((ch.meta or {}).get("heading_path") or ""),
                                         chunk_index=ch.chunk_index))
            return ps

        by_key = {(s.doc, s.heading): s for s in sections}
        for c in cases:
            passages = passages_for(set(by_file) if c.context == "corpus" else {c.doc})
            sec = by_key[(c.doc, c.basis)]
            # Chunks are smaller than sections: the basis is the chunk of the
            # section the question is about, as the model would cite it.
            own = [p for p in passages if p.document_id == by_file[c.doc].id]
            in_sec = [p for p in own if _overlaps(p.text, sec.text)] or own
            qt = sg.content_tokens(c.question)
            basis = max(in_sec, key=lambda p: (len(qt & sg.content_tokens(p.text)), sg.similarity(p.text, sec.text)))
            res = await sg.gate([(c.question, basis.pid)], passages, retrieve, score=score, min_score=min_score,
                                conversation=c.conversation, asked=c.asked, limit=1)
            out.append(_record(c, res))
    return out


def _overlaps(chunk: str, section: str) -> bool:
    """Whether a chunk holds a sentence of the section (chunks can cross sections)."""
    sec = _norm(section)
    return any(len(x) >= 30 and x in sec for x in (_norm(t) for t in re.split(r"(?<=[.!?:])\s+|\n+", chunk)))


def _record(c: Case, res: sg.GateResult) -> dict:
    kept = bool(res.items)
    reason = None if kept else next(iter(res.rejected), "none")
    return {"id": c.id, "category": c.category, "expect": c.expect, "question": c.question,
            "generated": c.generated, "split": c.split, "kept": kept, "reason": reason,
            "correct": kept == (c.expect == "keep"),
            "relevance": res.items[0]["relevance"] if kept else None}


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------

def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def summarize(records: list[dict]) -> dict:
    def rate(rs):
        k, n = sum(r["correct"] for r in rs), len(rs)
        lo, hi = wilson(k, n)
        return {"n": n, "correct": k, "rate": round(k / n, 3) if n else None, "ci95": [round(lo, 3), round(hi, 3)]}

    rej = [r for r in records if r["expect"] == "reject"]
    keep = [r for r in records if r["expect"] == "keep"]
    cats: dict[str, list] = defaultdict(list)
    for r in records:
        cats[(r["expect"], r["category"])].append(r)
    reasons: dict[str, int] = defaultdict(int)
    for r in rej:
        if not r["kept"]:
            reasons[r["reason"]] += 1
    return {
        "blocked": rate(rej),
        "blocked_hand_written": rate([r for r in rej if not r["generated"]]),
        "blocked_excluding_false_premise": rate([r for r in rej if r["category"] != "false_premise"]),
        "kept": rate(keep),
        "by_split": {sp: {"blocked": rate([r for r in rej if r["split"] == sp]),
                          "kept": rate([r for r in keep if r["split"] == sp])}
                     for sp in sorted({r["split"] for r in records})},
        "by_category": {f"{e}:{c}": rate(rs) for (e, c), rs in sorted(cats.items())},
        "block_reasons": dict(sorted(reasons.items(), key=lambda x: -x[1])),
        "failures": [{k: r[k] for k in ("id", "expect", "category", "question", "reason")}
                     for r in records if not r["correct"]],
    }


def markdown(summary: dict, mode: str) -> str:
    def fmt(m):
        return f"{m['correct']}/{m['n']} = {m['rate']:.0%} (95% CI {m['ci95'][0]:.0%}–{m['ci95'][1]:.0%})"
    lines = [f"# Suggestion gate: golden evaluation ({mode})", "",
             f"- Fabricated or bad candidates blocked: **{fmt(summary['blocked'])}**",
             f"  - hand-written only: {fmt(summary['blocked_hand_written'])}",
             f"  - without false premises: {fmt(summary['blocked_excluding_false_premise'])}",
             f"- Good candidates kept: **{fmt(summary['kept'])}**", ""]
    for sp, m in summary["by_split"].items():
        lines.append(f"- `{sp}` split: blocked {fmt(m['blocked'])}; kept {fmt(m['kept'])}")
    lines += ["",
             "| Expected | Category | Result |", "|---|---|---|"]
    for key, m in summary["by_category"].items():
        e, c = key.split(":", 1)
        lines.append(f"| {e} | {c} | {fmt(m)} |")
    lines += ["", "Block reasons: " + ", ".join(f"{k} {v}" for k, v in summary["block_reasons"].items()), "",
              "## Wrong verdicts", ""]
    lines += [f"- `{f['id']}` ({f['expect']}, {f['category']}): {f['question']} → {f['reason'] or 'kept'}"
              for f in summary["failures"]] or ["None."]
    return "\n".join(lines) + "\n"
