"""
Number provenance ("traces") for chat answers.

The model cites sources per sentence (``…72.6 million[a3x9].``). This module
goes one level deeper: for every number in the answer it finds *where* the
number comes from, so the UI can underline it and open the exact place
(design rules 03 §5.2, flow A in 02 §5).

It is deterministic and runs after the answer is written; it never asks the
model again. A number is traced when one of these holds:

* **quote**: the same value appears in a source the sentence cites (or, failing
  that, in another source of the turn). We return the passage, the page and,
  for markdown tables, the header, the row and the column of the cell.
* **calc**: the value is the result of a ``calculate`` tool call. We return
  the expression, the evidence for each input number, and a cross-check when
  a source states the same result.

Numbers that match nothing are left alone (no underline). Sentences that carry
such numbers without any citation are reported as *unsourced statements*, and
```` ```analysis ```` blocks (the model's own inference, see chat_prompt) are
reported separately. Both feed the "statements without a source" check.

Offsets (``start``/``end``) index the answer string exactly as stored, so a
client can wrap ``answer[start:end]`` without re-tokenising.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Iterable

# ---------------------------------------------------------------------------
# Tokenising numbers
# ---------------------------------------------------------------------------

_CURRENCY = r"(?:USD|EUR|GBP|NOK|PLN|JPY|VND|US\$|\$|€|£)"
_SCALE_WORDS = r"(?:million|billion|thousand|trillion|bn|mn|m|k|tỷ|triệu|nghìn)"
_UNIT = rf"(?:%|\s?(?:pp|percentage points?|{_SCALE_WORDS})(?![\w]))"
# Order matters: thousands groups before plain decimals.
_CORE = (
    r"\d{1,3}(?:,\d{3})+(?:\.\d+)?"     # 6,060 · 1,234.5
    r"|\d{1,3}(?:\.\d{3})+,\d+"         # 1.234,5 (vi/eu)
    r"|\d{1,3}(?:\.\d{3}){2,}"          # 1.234.567 (vi/eu)
    r"|\d+[.,]\d+"                      # 72.6 · 39,9
    r"|\d+"
)
NUMBER_RE = re.compile(
    rf"(?<![\w.,])(?<!\w-)(?:(?P<cur>{_CURRENCY})\s?)?(?P<sign>[+−-])?(?P<core>{_CORE})(?P<unit>{_UNIT})?(?![\w])"
)
_YEAR = range(1900, 2101)


@dataclass
class NumToken:
    start: int
    end: int
    text: str
    core: str
    unit: str
    currency: str
    decimals: int
    values: tuple[float, ...]  # candidate readings (en and vi/eu)

    @property
    def is_percent(self) -> bool:
        return self.unit.strip().startswith("%")

    @property
    def is_pp(self) -> bool:
        return self.unit.strip().startswith("p")


def _readings(core: str) -> tuple[tuple[float, ...], int]:
    """Candidate float values of ``core`` and its decimal places (as written)."""
    out: list[tuple[float, int]] = []
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", core):
        v = core.replace(",", "")
        out.append((float(v), len(v.split(".")[1]) if "." in v else 0))
    elif re.fullmatch(r"\d{1,3}(?:\.\d{3})+,\d+", core) or re.fullmatch(r"\d{1,3}(?:\.\d{3}){2,}", core):
        v = core.replace(".", "").replace(",", ".")
        out.append((float(v), len(v.split(".")[1]) if "." in v else 0))
    elif re.fullmatch(r"\d+[.,]\d+", core):
        whole, frac = re.split(r"[.,]", core)
        out.append((float(f"{whole}.{frac}"), len(frac)))
        if len(frac) == 3:  # "1.234" may be a thousands group
            out.append((float(whole + frac), 0))
    else:
        out.append((float(core), 0))
    decimals = out[0][1]
    return tuple(v for v, _ in out), decimals


def tokenize(text: str) -> list[NumToken]:
    toks: list[NumToken] = []
    for m in NUMBER_RE.finditer(text):
        core = m.group("core")
        values, decimals = _readings(core)
        sign = m.group("sign") or ""
        if sign in ("-", "−"):
            values = tuple(-v for v in values)
        toks.append(NumToken(
            start=m.start(), end=m.end(), text=m.group(0), core=core,
            unit=m.group("unit") or "", currency=m.group("cur") or "",
            decimals=decimals, values=values,
        ))
    return toks


def is_traceable(tok: NumToken) -> bool:
    """Numbers worth underlining: not years, not list numbers, not small counts."""
    if tok.unit or tok.currency or tok.decimals or "," in tok.core or "." in tok.core:
        return True
    v = abs(tok.values[0])
    if v in _YEAR:
        return False
    return v >= 100


# ---------------------------------------------------------------------------
# Answer structure: excluded regions, analysis blocks, sentences, citations
# ---------------------------------------------------------------------------

_FENCE_RE = re.compile(r"^```[ \t]*(\w*)[^\n]*\n.*?^```[ \t]*$", re.M | re.S)
# A "$" before a digit is money ("$45M to $229.6M"), not inline math: the
# renderer escapes it, so it neither opens nor closes a math span here.
_MATH_RE = re.compile(r"\$\$.*?\$\$|(?<![\\$])\$(?![\d$])[^$\n]+?(?<![\\$])\$(?!\d)", re.S)
_CITE_RE = re.compile(r"\[(?:IMG-)?[A-Za-z0-9]{4}\]")
_LINK_URL_RE = re.compile(r"\]\([^)]*\)")
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)


@dataclass
class Region:
    start: int
    end: int
    kind: str  # "code" | "analysis" | "math" | "cite" | "url"


def regions(answer: str) -> list[Region]:
    out: list[Region] = []
    for m in _FENCE_RE.finditer(answer):
        lang = (m.group(1) or "").lower()
        if lang == "analysis":
            # inner text stays traceable; only the fence lines are excluded
            first_nl = answer.index("\n", m.start())
            out.append(Region(m.start(), first_nl + 1, "code"))
            last = answer.rfind("```", m.start(), m.end())
            out.append(Region(last, m.end(), "code"))
            out.append(Region(first_nl + 1, last, "analysis"))
        else:
            out.append(Region(m.start(), m.end(), "code"))
    for rx, kind in ((_MATH_RE, "math"), (_CITE_RE, "cite"), (_LINK_URL_RE, "url"), (_HTML_COMMENT_RE, "code")):
        for m in rx.finditer(answer):
            out.append(Region(m.start(), m.end(), kind))
    return out


def _inside(pos: int, end: int, regs: Iterable[Region], kinds: set[str]) -> bool:
    return any(r.kind in kinds and r.start <= pos and end <= r.end for r in regs)


_SENT_END_RE = re.compile(r"(?<=[.!?:;])(?:\[(?:IMG-)?[A-Za-z0-9]{4}\])*(?=\s)|\n")


def sentences(answer: str) -> list[tuple[int, int]]:
    """(start, end) spans; citations that follow a full stop stay with it."""
    spans: list[tuple[int, int]] = []
    pos = 0
    for m in _SENT_END_RE.finditer(answer):
        end = m.end()
        if end > pos:
            spans.append((pos, end))
        pos = end
    if pos < len(answer):
        spans.append((pos, len(answer)))
    return spans


def citations_in(text: str) -> list[str]:
    return [c[1:-1] for c in _CITE_RE.findall(text) if not c.startswith("[IMG-")]


# ---------------------------------------------------------------------------
# Evidence in a source
# ---------------------------------------------------------------------------

_ROWS_LABEL_RE = re.compile(r"\(rows (\d+)-(\d+)\)")


@dataclass
class SourceDoc:
    index: str
    content: str
    document_id: int
    page_no: int = 0
    heading_path: list[str] = field(default_factory=list)
    source_type: str = "vector"
    title: str | None = None
    url: str | None = None
    _tokens: list[NumToken] | None = None

    def tokens(self) -> list[NumToken]:
        if self._tokens is None:
            self._tokens = tokenize(self.content)
        return self._tokens


def _split_row(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    return [c.strip() for c in re.split(r"(?<!\\)\|", s)]


def _table_context(content: str, pos: int) -> dict | None:
    """Header, row and column of the markdown-table cell at ``pos``, if any."""
    line_start = content.rfind("\n", 0, pos) + 1
    line_end = content.find("\n", pos)
    line_end = len(content) if line_end < 0 else line_end
    line = content[line_start:line_end]
    if not line.lstrip().startswith("|"):
        return None
    lines = content.split("\n")
    li = content.count("\n", 0, line_start)
    # walk up to the first row of this table
    top = li
    while top > 0 and lines[top - 1].lstrip().startswith("|"):
        top -= 1
    if top + 1 >= len(lines) or not re.fullmatch(r"\s*\|?[\s:\-|]+\|?\s*", lines[top + 1] or ""):
        return None
    if li in (top, top + 1):
        return None  # the number is in the header
    header = _split_row(lines[top])
    row = _split_row(line)
    # column of the match: count unescaped pipes before pos within the line
    rel = pos - line_start
    prefix = line[:rel]
    col = len(re.findall(r"(?<!\\)\|", prefix)) - (1 if line.lstrip().startswith("|") else 0)
    col = max(0, min(col, len(row) - 1))
    row_idx = li - (top + 2)  # 0-based within this table
    row_no = None
    label = _ROWS_LABEL_RE.search(content[:line_start])
    if label:
        row_no = int(label.group(1)) + row_idx
    else:
        row_no = row_idx + 1
    return {"header": header, "row": row, "col": col, "row_no": row_no}


def _quote(content: str, start: int, end: int, limit: int = 260) -> tuple[str, list[int]]:
    """The sentence (or line) around ``[start, end)``, trimmed, with mark offsets."""
    line_start = content.rfind("\n", 0, start) + 1
    line_end = content.find("\n", end)
    line_end = len(content) if line_end < 0 else line_end
    seg_start, seg_end = line_start, line_end
    # narrow to the sentence inside long lines
    if seg_end - seg_start > limit:
        left = max(content.rfind(". ", seg_start, start), content.rfind("; ", seg_start, start))
        seg_start = left + 2 if left >= seg_start else max(seg_start, start - limit // 2)
        right = content.find(". ", end, seg_end)
        seg_end = right + 1 if right >= 0 else min(seg_end, end + limit // 2)
    raw = content[seg_start:seg_end]
    lead = len(raw) - len(raw.lstrip())
    text = raw.strip()
    mark = [start - seg_start - lead, end - seg_start - lead]
    if len(text) > limit:
        cut_l = max(0, mark[0] - limit // 2)
        text = ("…" if cut_l else "") + text[cut_l:cut_l + limit] + "…"
        shift = cut_l - (1 if cut_l else 0)
        mark = [mark[0] - shift, mark[1] - shift]
    return text, mark


def _values_match(a: NumToken, b: NumToken) -> str | None:
    """'exact', 'rounded' or None. ``a`` is from the answer, ``b`` from a source.

    Signs are ignored: "grew 65.0%" and "+65.0%" state the same figure.
    "Rounded" needs the source to be more precise than the answer (64.96 -> 65.0).
    """
    for va in a.values:
        for vb in b.values:
            if math.isclose(abs(va), abs(vb), rel_tol=0, abs_tol=1e-9):
                return "exact"
    if a.decimals < b.decimals:
        for va in a.values:
            for vb in b.values:
                if abs(va) >= 1 and round(abs(vb), a.decimals) == round(abs(va), a.decimals):
                    return "rounded"
    return None


def _unit_class(t: NumToken) -> str | None:
    u = t.unit.strip().lower()
    if not u:
        return None
    return "pct" if u.startswith(("%", "p")) else "scale"


def _compatible(a: NumToken, b: NumToken) -> bool:
    """Both sides say what the number is and they disagree: 72.6% is not USD 72.6m."""
    ua, ub = _unit_class(a), _unit_class(b)
    if ua and ub and ua != ub:
        return False
    if a.currency and b.currency and a.currency.strip("$") != b.currency.strip("$") \
            and {a.currency, b.currency} - {"$", "US$", "USD"}:
        return False
    return True


def evidence_for(tok: NumToken, src: SourceDoc, cited: bool) -> dict | None:
    best: tuple[int, NumToken, str] | None = None
    for st in src.tokens():
        if not _compatible(tok, st):
            continue
        kind = _values_match(tok, st)
        if not kind:
            continue
        score = (2 if kind == "exact" else 0) + (1 if tok.is_percent == st.is_percent else 0) \
            + (1 if st.core == tok.core else 0)
        if best is None or score > best[0]:
            best = (score, st, kind)
    if best is None:
        return None
    _, st, kind = best
    quote, mark = _quote(src.content, st.start, st.end)
    ev = {
        "source": src.index,
        "document_id": src.document_id,
        "page_no": src.page_no,
        "heading": " > ".join(src.heading_path) if src.heading_path else "",
        "source_type": src.source_type,
        "cited": cited,
        "match": kind,
        "found": st.text,
        "at": [st.start, st.end],  # offsets in the source content
        "quote": quote,
        "mark": mark,
        "table": _table_context(src.content, st.start),
    }
    if src.url:
        ev["url"] = src.url
    return ev


# ---------------------------------------------------------------------------
# Calculations (``calculate`` tool results)
# ---------------------------------------------------------------------------

@dataclass
class Calc:
    expression: str
    value: float


_CALC_OUT_RE = re.compile(r"^(?P<expr>.*) = (?P<val>-?[\d.e+-]+)$", re.S)


def parse_calc_output(text: str) -> Calc | None:
    m = _CALC_OUT_RE.match((text or "").strip())
    if not m:
        return None
    try:
        return Calc(m.group("expr").strip(), float(m.group("val")))
    except ValueError:
        return None


def _calc_matches(tok: NumToken, calc: Calc) -> bool:
    """The answer shows ``calc`` rounded to the answer's precision (ratios may be shown as %)."""
    candidates = [calc.value] + ([calc.value * 100] if tok.is_percent else [])
    return any(
        round(abs(c), tok.decimals) == round(abs(v), tok.decimals)
        for c in candidates for v in tok.values
    )


def _fmt(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else f"{v:.10g}"


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def _src(s) -> SourceDoc:
    get = s.get if isinstance(s, dict) else (lambda k, d=None: getattr(s, k, d))
    return SourceDoc(
        index=str(get("index")), content=get("content") or "", document_id=int(get("document_id") or 0),
        page_no=int(get("page_no") or 0), heading_path=list(get("heading_path") or []),
        source_type=get("source_type") or "vector", title=get("title"), url=get("url"),
    )


_SCALES = {100.0, 1000.0, 1_000_000.0}


def _is_scale_constant(expression: str, tok: NumToken) -> bool:
    """A bare 100 / 1000 that scales a result ("*100" for a percentage), not a sourced input."""
    if tok.currency or tok.unit.strip() or tok.values[0] not in _SCALES:
        return False
    prev = expression[:tok.start].rstrip()[-1:]
    nxt = expression[tok.end:].lstrip()[:1]
    if prev in ("*", "/"):
        return True
    return tok.values[0] == 100.0 and nxt == "*"


def build_provenance(answer: str, sources: list, calculations: list[str] | None = None) -> dict:
    """Traces, analysis blocks and unsourced statements for one answer.

    ``sources``: ChatSourceChunk models or dicts. ``calculations``: raw outputs
    of the ``calculate`` tool (``"<expr> = <value>"``).
    """
    srcs = [_src(s) for s in sources or []]
    by_index = {s.index: s for s in srcs}
    calcs = [c for c in (parse_calc_output(t) for t in calculations or []) if c]
    regs = regions(answer)
    sents = sentences(answer)
    analysis = [r for r in regs if r.kind == "analysis"]

    def sentence_of(pos: int) -> tuple[int, int]:
        for a, b in sents:
            if a <= pos < b:
                return a, b
        return pos, pos

    traces: list[dict] = []
    traced_sentences: set[tuple[int, int]] = set()
    numeric_sentences: dict[tuple[int, int], int] = {}
    for tok in tokenize(answer):
        if _inside(tok.start, tok.end, regs, {"code", "math", "cite", "url"}):
            continue
        if not is_traceable(tok):
            continue
        span = sentence_of(tok.start)
        numeric_sentences[span] = numeric_sentences.get(span, 0) + 1
        cited_ids = [c for c in citations_in(answer[span[0]:span[1]]) if c in by_index]
        order = [by_index[c] for c in cited_ids] + [s for s in srcs if s.index not in cited_ids]

        quote_ev = None
        for s in order:
            quote_ev = evidence_for(tok, s, cited=s.index in cited_ids)
            if quote_ev:
                break
        calc = next((c for c in reversed(calcs) if _calc_matches(tok, c)), None)

        trace: dict = {
            "id": f"t{len(traces) + 1}", "start": tok.start, "end": tok.end, "text": tok.text,
            "value": tok.values[0], "unit": tok.unit.strip(), "currency": tok.currency,
            "in_analysis": _inside(tok.start, tok.end, analysis, {"analysis"}),
        }
        if calc:
            inputs = []
            for itok in tokenize(calc.expression):
                if _is_scale_constant(calc.expression, itok):
                    continue  # "*100" for a percentage is arithmetic, not a figure from a source
                ev = None
                for s in order:
                    ev = evidence_for(itok, s, cited=s.index in cited_ids)
                    if ev:
                        break
                inputs.append({"text": itok.text, "value": itok.values[0], "evidence": ev})
            trace.update({
                "kind": "calc",
                "calc": {
                    "expression": calc.expression,
                    "result": _fmt(calc.value),
                    "inputs": inputs,
                    "check": quote_ev,
                },
            })
        elif quote_ev:
            trace.update({"kind": "quote", "evidence": quote_ev})
        else:
            continue
        traces.append(trace)
        traced_sentences.add(span)

    unsourced = []
    for span, n in numeric_sentences.items():
        if span in traced_sentences:
            continue
        text = answer[span[0]:span[1]]
        if citations_in(text):
            continue
        if any(a.start <= span[0] < a.end for a in analysis):
            continue
        unsourced.append({"start": span[0], "end": span[1], "text": text.strip()[:300]})

    numbers = sum(numeric_sentences.values())
    return {
        "version": 1,
        "traces": traces,
        "analysis_blocks": [{"start": a.start, "end": a.end} for a in analysis],
        "unsourced": unsourced,
        "summary": {
            "numbers": numbers,
            "traced": len(traces),
            "calculated": sum(1 for t in traces if t["kind"] == "calc"),
            "unsourced_statements": len(unsourced) + len(analysis),
        },
    }


# ---------------------------------------------------------------------------
# "Not found" signal
# ---------------------------------------------------------------------------

def not_found_signal(answer: str, sources: list, searched: list[str] | None) -> dict | None:
    """The turn searched the documents but the answer cites none of them.

    The UI then says so plainly (03 §5.5) instead of leaving an uncited answer
    that looks like any other: it lists what was searched so the reader can
    judge the miss, and the caller adds how many documents are still being
    indexed (they may hold the answer).
    """
    if not searched:
        return None
    ids = {str((s.get("index") if isinstance(s, dict) else getattr(s, "index", "")) or "") for s in sources or []}
    if any(c in ids for c in citations_in(answer)):
        return None
    return {"searched": list(dict.fromkeys(q.strip() for q in searched if q and q.strip()))[:6],
            "sources_seen": len(ids - {""})}
