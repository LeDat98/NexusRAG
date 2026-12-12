"""
Records of what an agent did (08 §13, C2/C5).

Each finished tool call becomes one ``tool_call`` stream event and is kept
with the answer: what was called, with which arguments, what came back, how
long it took and, for outside tools, how it was approved. Arguments and
results are what the model itself saw or sent, with credentials (and
personal data when PII redaction is on) masked and long text cut, so the
record shows nothing a person could not already get from the answer's
sources.
"""
from __future__ import annotations

import re
from typing import Any

from app.services import safety

ARG_TEXT_MAX = 300
RESULT_MAX = 1200
ARGS_MAX_KEYS = 20
STEPS_PER_TASK_MAX = 40

KINDS = {
    "search_documents": "search",
    "list_documents": "list",
    "read_document": "read",
    "calculate": "calculate",
    "use_skill": "skill",
    "grep": "files",
    "glob": "files",
    "read_file": "files",
    "web_search": "web",
    "code_execution": "code",
}

_FENCE_OPEN = re.compile(r'<untrusted_content source="[^"]*">\n?')
_FENCE_CLOSE = re.compile(r"\n?</untrusted_content>")
_NOTICE = re.compile(r"\n?\[SECURITY NOTICE:[^\]]*\]")


def kind_of(name: str, outside: bool = False) -> str:
    if outside:
        return "outside"
    return KINDS.get(name, "tool")


def _clip(s: str, n: int) -> str:
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def _clean_value(v: Any, pii: bool, depth: int = 0) -> Any:
    if isinstance(v, str):
        return _clip(safety.redact_secrets(v, pii=pii).text, ARG_TEXT_MAX)
    if isinstance(v, bool) or v is None or isinstance(v, (int, float)):
        return v
    if depth >= 2:
        return _clip(safety.redact_secrets(str(v), pii=pii).text, ARG_TEXT_MAX)
    if isinstance(v, dict):
        return {str(k)[:60]: _clean_value(x, pii, depth + 1) for k, x in list(v.items())[:ARGS_MAX_KEYS]}
    if isinstance(v, (list, tuple)):
        return [_clean_value(x, pii, depth + 1) for x in list(v)[:ARGS_MAX_KEYS]]
    return _clip(safety.redact_secrets(str(v), pii=pii).text, ARG_TEXT_MAX)


def clean_args(args: Any, pii: bool = False) -> dict:
    """Arguments as shown to a person: masked, short, at most two levels deep."""
    if not isinstance(args, dict):
        return {"value": _clean_value(args, pii)}
    return _clean_value(args, pii)  # type: ignore[return-value]


def clean_result(text: str | None, pii: bool = False) -> str:
    """A tool's output as shown to a person: without the injection fence or
    the note written for the model, masked, cut to ``RESULT_MAX``."""
    if not text:
        return ""
    t = _NOTICE.sub("", text)
    t = _FENCE_CLOSE.sub("", _FENCE_OPEN.sub("", t))
    t = safety.redact_secrets(t, pii=pii).text.strip()
    return _clip(t, RESULT_MAX)


def _plural(n: int, word: str) -> str:
    if n == 1:
        return f"1 {word}"
    return f"{n} {word}{'es' if word.endswith(('ch', 'sh', 's', 'x')) else 's'}"


def summarize(name: str, kind: str, *, ok: bool, text: str, sources: list | None = None) -> str:
    """One line in the user's words for what came back."""
    if not ok:
        first = (text or "").strip().splitlines()[0] if (text or "").strip() else "failed"
        return _clip(first.removeprefix("Error: "), 160)
    srcs = sources or []
    if kind == "search":
        if not srcs:
            return "No matching passages"
        docs = len({getattr(s, "document_id", None) for s in srcs})
        return f"{_plural(len(srcs), 'passage')} from {_plural(docs, 'document')}"
    if kind == "read":
        return "Read 1 section" if srcs else "Read the outline"
    if kind == "list":
        n = len(re.findall(r"id=\d+", text or ""))
        return f"{_plural(n, 'document')} listed" if n else "Listed the documents"
    if kind == "calculate":
        return _clip((text or "").strip(), 160)
    if kind == "skill":
        return "Read the skill's instructions"
    if kind == "files" and name == "read_file":
        n = len(re.findall(r"^\s*\d+\t", text or "", flags=re.M))
        if n:
            return f"Read {_plural(n, 'line')}"
    if kind == "files":
        return f"{_plural(len(srcs), 'match')} with text" if srcs else _clip(
            (text or "").strip().splitlines()[0] if (text or "").strip() else "Done", 160)
    if kind == "outside":
        return f"Returned {_plural(len(text or ''), 'character')}"
    return "Done"


def call_record(cid: str, name: str, args: Any, *, ok: bool, ms: int, text: str, sources: list | None = None,
                outside: bool = False, label: str | None = None, approval: str | None = None,
                pii: bool = False) -> dict:
    kind = kind_of(name, outside)
    rec = {
        "id": cid,
        "name": name,
        "kind": kind,
        "label": label or name,
        "args": clean_args(args, pii),
        "ok": bool(ok),
        "ms": max(0, int(ms)),
        "summary": summarize(name, kind, ok=ok, text=text, sources=sources),
        "result": clean_result(text, pii),
        "sources": [s.index for s in (sources or []) if getattr(s, "index", None)][:20],
    }
    if approval:
        rec["approval"] = approval
    return rec


def server_tool_steps(content: list, *, task: str, start: int = 0, pii: bool = False) -> list[dict]:
    """Steps of a worker that ran Anthropic's server tools (web search, code
    execution), rebuilt from the response: each ``server_tool_use`` and its
    result. They have no time of their own."""
    uses: dict[str, dict] = {}
    order: list[str] = []
    for block in content or []:
        btype = getattr(block, "type", None)
        if btype == "server_tool_use":
            bid = getattr(block, "id", None) or f"#anon{len(order)}"  # never one a result names
            name = getattr(block, "name", "") or "tool"
            if name in ("bash_code_execution", "text_editor_code_execution"):
                name = "code_execution"
            uses[bid] = {"name": name, "args": getattr(block, "input", None) or {}, "text": "", "ok": True,
                         "n": 0}
            order.append(bid)
        elif btype == "web_search_tool_result":
            u = uses.get(getattr(block, "tool_use_id", None))
            if u is None:
                continue
            inner = getattr(block, "content", None)
            if not isinstance(inner, list):
                u["ok"], u["text"] = False, f"Error: {getattr(inner, 'error_code', 'web_search_error')}"
                continue
            u["n"] = len(inner)
            u["text"] = "\n".join(f"{getattr(i, 'title', '') or ''} <{getattr(i, 'url', '')}>" for i in inner)
        elif btype in ("bash_code_execution_tool_result", "code_execution_tool_result",
                       "text_editor_code_execution_tool_result"):
            u = uses.get(getattr(block, "tool_use_id", None))
            if u is None:
                continue
            res = getattr(block, "content", None)
            out = (getattr(res, "stdout", None) or "") + (getattr(res, "stderr", None) or "")
            code = getattr(res, "return_code", 0)
            u["ok"] = not code
            u["text"] = out
    steps = []
    for n, bid in enumerate(order[:STEPS_PER_TASK_MAX]):
        u = uses[bid]
        kind = kind_of(u["name"])
        rec = call_record(f"{task}.{start + n + 1}", u["name"], u["args"], ok=u["ok"], ms=0, text=u["text"],
                          pii=pii)
        if kind == "web" and u["ok"]:
            rec["summary"] = f"{_plural(u['n'], 'result')}" if u["n"] else "No results"
        elif kind == "code" and u["ok"]:
            rec["summary"] = "Ran code" + (" with output" if u["text"].strip() else "")
        rec["task"] = task
        steps.append(rec)
    return steps
