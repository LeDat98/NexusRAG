"""
Agent tools beyond ``search_documents``
=======================================

Provider-neutral tool definitions (:class:`ToolSpec`) and their executors for
the chat agent:

- ``list_documents``: the workspace's documents (id, name, size, status).
- ``read_document``: a document's outline, or the full text of one section,
  returned as a citable source.
- ``calculate``: exact arithmetic, so computed numbers (differences, ratios,
  growth rates) do not depend on the model's mental arithmetic.

Executors return plain text for the model. Anything a user should be able to
open (a section read) is also returned as a :class:`ChatSourceChunk` so the
answer can cite it like a search result.
"""
from __future__ import annotations

import ast
import math
import operator
import re
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.rag import ChatSourceChunk
from app.services.llm.types import ToolSpec

# ---------------------------------------------------------------------------
# Tool definitions
# ---------------------------------------------------------------------------

LIST_DOCUMENTS_TOOL = ToolSpec(
    name="list_documents",
    description=(
        "List the documents in this knowledge base: id, file name, pages, number of "
        "indexed chunks and status. Use it when the user asks what documents are "
        "available, or when you need a document id for read_document."
    ),
    parameters={"type": "object", "properties": {}},
)

READ_DOCUMENT_TOOL = ToolSpec(
    name="read_document",
    description=(
        "Read one document. Without 'section' it returns the document's outline "
        "(its headings). With 'section' (a heading, or part of one) it returns that "
        "whole section as a citable source. Use it when a search result is cut off or "
        "the answer needs the surrounding section: a full table, a list of rules, or "
        "conditions and exceptions that sit next to the passage you found."
    ),
    parameters={
        "type": "object",
        "properties": {
            "document_id": {
                "type": "integer",
                "description": "Document id, from list_documents or a search result.",
            },
            "section": {
                "type": "string",
                "description": "Heading of the section to read, e.g. 'Warranty' or 'Chương III'.",
            },
        },
        "required": ["document_id"],
    },
)

CALCULATE_TOOL = ToolSpec(
    name="calculate",
    description=(
        "Evaluate an arithmetic expression exactly. Use it for every number you compute "
        "from document figures (differences, sums, ratios, percentages, growth rates, "
        "per-unit values) instead of calculating in your head. Supports + - * / // % **, "
        "parentheses and round, abs, min, max, sum, sqrt, log, exp. Write plain numbers "
        "without thousands separators, e.g. '(870 - 580) / 580 * 100'."
    ),
    parameters={
        "type": "object",
        "properties": {
            "expression": {"type": "string", "description": "The expression to evaluate."},
        },
        "required": ["expression"],
    },
)

# ---------------------------------------------------------------------------
# calculate
# ---------------------------------------------------------------------------

_BIN_OPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod, ast.Pow: operator.pow,
}
_UNARY_OPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_FUNCS = {
    "round": round, "abs": abs, "min": min, "max": max, "sum": sum,
    "sqrt": math.sqrt, "log": math.log, "log10": math.log10, "exp": math.exp,
}
_CONSTS = {"pi": math.pi, "e": math.e}
_MAX_EXPRESSION_CHARS = 500
_MAX_MAGNITUDE = 1e100
# Python reads "4,850" as the pair (4, 850): thousands separators are the usual cause.
_LIST_HINT = ("got a list of numbers, not one number: write numbers without thousands "
              "separators (4850, not 4,850 or 4.850) and combine lists with sum(), min() or max()")


class CalculationError(ValueError):
    pass


def _eval_node(node: ast.AST):
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) \
            and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.Name) and node.id in _CONSTS:
        return _CONSTS[node.id]
    if isinstance(node, (ast.List, ast.Tuple)):
        return [_eval_node(e) for e in node.elts]
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval_node(node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left, right = _eval_node(node.left), _eval_node(node.right)
        if not all(isinstance(v, (int, float)) for v in (left, right)):
            raise CalculationError(_LIST_HINT)
        if isinstance(node.op, ast.Pow) and (abs(right) > 64 or abs(left) > 1e6):
            raise CalculationError("exponent too large")
        value = _BIN_OPS[type(node.op)](left, right)
        if isinstance(value, (int, float)) and abs(value) > _MAX_MAGNITUDE:
            raise CalculationError("result too large")
        return value
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
            and node.func.id in _FUNCS and not node.keywords:
        args = [_eval_node(a) for a in node.args]
        return _FUNCS[node.func.id](*args)
    raise CalculationError(f"unsupported syntax: {ast.dump(node)[:60]}")


def _format_number(value) -> str:
    if isinstance(value, float):
        if value.is_integer() and abs(value) < 1e15:
            return str(int(value))
        return f"{value:.10g}"
    return str(value)


def calculate(expression: str) -> str:
    """Evaluate ``expression`` safely; returns ``"<expr> = <value>"``.

    Raises :class:`CalculationError` for anything but arithmetic.
    """
    expr = (expression or "").strip()
    if not expr:
        raise CalculationError("empty expression")
    if len(expr) > _MAX_EXPRESSION_CHARS:
        raise CalculationError("expression too long")
    expr_py = expr.replace("×", "*").replace("÷", "/").replace("^", "**")
    try:
        tree = ast.parse(expr_py, mode="eval")
    except SyntaxError as e:
        raise CalculationError(f"invalid expression: {e.msg}") from None
    try:
        value = _eval_node(tree)
    except ZeroDivisionError:
        raise CalculationError("division by zero") from None
    except (TypeError, OverflowError, ValueError) as e:
        if isinstance(e, CalculationError):
            raise
        raise CalculationError(str(e)) from None
    if isinstance(value, list):
        raise CalculationError(_LIST_HINT)
    return f"{expr} = {_format_number(value)}"


# ---------------------------------------------------------------------------
# list_documents / read_document
# ---------------------------------------------------------------------------

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
MAX_SECTION_CHARS = 8000


@dataclass
class Section:
    level: int
    title: str
    start: int  # line index of the heading
    end: int  # exclusive line index
    path: list[str] = field(default_factory=list)


def parse_sections(markdown: str) -> tuple[list[str], list[Section]]:
    """Split markdown into heading sections (each runs to the next heading of
    the same or a higher level)."""
    lines = markdown.splitlines()
    heads: list[tuple[int, int, str]] = []
    in_code = False
    for i, line in enumerate(lines):
        if line.lstrip().startswith("```"):
            in_code = not in_code
            continue
        m = None if in_code else _HEADING.match(line)
        if m:
            heads.append((i, len(m.group(1)), m.group(2).strip()))
    sections: list[Section] = []
    stack: list[tuple[int, str]] = []
    for n, (i, level, title) in enumerate(heads):
        end = len(lines)
        for j, lvl, _ in heads[n + 1:]:
            if lvl <= level:
                end = j
                break
        while stack and stack[-1][0] >= level:
            stack.pop()
        path = [t for _, t in stack] + [title]
        stack.append((level, title))
        sections.append(Section(level=level, title=title, start=i, end=end, path=path))
    return lines, sections


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def find_section(sections: list[Section], query: str) -> Section | None:
    """Best heading match: exact title, then prefix, then substring (the most
    specific — deepest — match wins ties)."""
    q = _norm(query).lstrip("#").strip()
    if not q:
        return None
    for test in (
        lambda t: t == q,
        lambda t: t.startswith(q),
        lambda t: q in t,
    ):
        hits = [s for s in sections if test(_norm(s.title))]
        if hits:
            return max(hits, key=lambda s: s.level)
    # Every query word present in the title
    words = q.split()
    hits = [s for s in sections if all(w in _norm(s.title) for w in words)]
    return max(hits, key=lambda s: s.level) if hits else None


async def list_documents(
    db: AsyncSession, workspace_id: int, allowed_ids: list[int] | None = None,
) -> str:
    from app.models.document import Document

    stmt = select(Document).where(Document.workspace_id == workspace_id).order_by(Document.id)
    if allowed_ids:
        stmt = stmt.where(Document.id.in_(allowed_ids))
    docs = (await db.execute(stmt)).scalars().all()
    if not docs:
        return "This knowledge base has no documents."
    lines = [f"{len(docs)} document(s):"]
    for d in docs:
        status = getattr(d.status, "value", d.status)
        parts = [f"id={d.id}", f'"{d.original_filename}"', f"status={status}"]
        if d.page_count:
            parts.append(f"{d.page_count} pages")
        parts.append(f"{d.chunk_count} chunks")
        if d.table_count:
            parts.append(f"{d.table_count} tables")
        if d.image_count:
            parts.append(f"{d.image_count} images")
        if d.custom_metadata:
            meta = ", ".join(f"{k}={v}" for k, v in list(d.custom_metadata.items())[:6])
            parts.append(f"metadata: {meta}")
        lines.append("- " + ", ".join(parts))
    return "\n".join(lines)


@dataclass
class ReadResult:
    text: str
    source: ChatSourceChunk | None = None


async def read_document(
    db: AsyncSession,
    workspace_id: int,
    document_id: int,
    section: str | None,
    citation_id: str,
    allowed_ids: list[int] | None = None,
) -> ReadResult:
    """Outline of a document, or one section as a citable source."""
    from app.models.document import Document

    doc = await db.get(Document, document_id)
    if doc is None or doc.workspace_id != workspace_id or (allowed_ids and document_id not in allowed_ids):
        return ReadResult(f"No document with id {document_id} in this knowledge base. "
                          "Use list_documents to see the ids.")
    markdown = doc.markdown_content or ""
    if not markdown.strip():
        return ReadResult(f'Document {document_id} ("{doc.original_filename}") has no readable text yet.')
    lines, sections = parse_sections(markdown)
    outline = "\n".join(f"{'  ' * (s.level - 1)}- {s.title}" for s in sections[:200]) or "(no headings)"

    if not section:
        return ReadResult(f'Outline of document {document_id} ("{doc.original_filename}"):\n{outline}')

    found = find_section(sections, section)
    if found is None:
        return ReadResult(
            f'No section matching "{section}" in document {document_id} '
            f'("{doc.original_filename}"). Its headings are:\n{outline}'
        )
    body = "\n".join(lines[found.start:found.end]).strip()
    truncated = len(body) > MAX_SECTION_CHARS
    if truncated:
        body = body[:MAX_SECTION_CHARS].rsplit("\n", 1)[0] + "\n[... section truncated ...]"
    heading = " > ".join(found.path)
    source = ChatSourceChunk(
        index=citation_id,
        chunk_id=f"doc_{document_id}_section_{found.start}",
        content=body,
        document_id=document_id,
        page_no=0,
        heading_path=found.path,
        score=0.0,
        source_type="section",
    )
    note = " (truncated; read a sub-section for the rest)" if truncated else ""
    text = f"Source [{citation_id}] ({doc.original_filename}, {heading}){note}:\n{body}"
    return ReadResult(text, source)
