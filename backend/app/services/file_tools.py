"""
File-search agent tools (Claude-Code style)
===========================================

``grep`` / ``glob`` / ``read_file`` over the workspace sandbox
(:mod:`app.services.file_search`): the parsed text of every document under
``docs/`` plus any linked folders. They complement semantic search: exact
keywords, identifiers, numbers, codes and file names are found exhaustively
and cheaply, and the model can read whole files with line numbers.

Matches (``grep`` in content mode) and reads are returned as citable sources,
so answers cite ``docs/report.md:12-18`` the same way as a vector hit.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from app.schemas.rag import ChatSourceChunk
from app.services.file_search import (
    DEFAULT_HEAD_LIMIT,
    FILE_TYPES,
    MAX_CONTEXT_LINES,
    FileSandbox,
    FileSearchError,
    workspace_sandbox,
)
from app.services.llm.types import ToolSpec

MAX_SOURCE_CHARS = 6000  # text kept in a citable source

GREP_TOOL = ToolSpec(
    name="grep",
    description=(
        "Search file contents with a regular expression (ripgrep syntax), like `rg`. "
        "Exhaustive and exact: use it for specific keywords, names, codes, numbers, ids, "
        "error messages, or to find every place something is mentioned, and to check "
        "that something does NOT appear. Default output lists matching files; use "
        "output_mode='content' to see matching lines with line numbers (these are "
        "citable sources), or 'count' for counts per file. For Vietnamese, set "
        "accent_insensitive=true so 'doanh thu' also matches 'Doanh Thu'/'doanh thú'."
    ),
    parameters={
        "type": "object",
        "properties": {
            "pattern": {"type": "string", "description": "Regular expression, e.g. 'EBITDA|lợi nhuận', 'HD-\\d{4}'."},
            "path": {"type": "string", "description": "File or folder to search, e.g. 'docs' or 'docs/report.md'. Default: everything."},
            "glob": {"type": "string", "description": "Only files matching this glob, e.g. '*.md', '**/*2024*'."},
            "type": {"type": "string", "enum": sorted(FILE_TYPES), "description": "Only files of this type."},
            "output_mode": {"type": "string", "enum": ["files_with_matches", "content", "count"],
                            "description": "Default files_with_matches."},
            "case_insensitive": {"type": "boolean", "description": "Ignore case (-i)."},
            "accent_insensitive": {"type": "boolean", "description": "Ignore Vietnamese/Latin diacritics."},
            "context": {"type": "integer", "description": f"Lines of context around each match (-C), max {MAX_CONTEXT_LINES}."},
            "before": {"type": "integer", "description": "Lines before each match (-B)."},
            "after": {"type": "integer", "description": "Lines after each match (-A)."},
            "multiline": {"type": "boolean", "description": "Let the pattern span lines ('.' matches newlines)."},
            "head_limit": {"type": "integer", "description": f"Max output lines/files (default {DEFAULT_HEAD_LIMIT})."},
            "offset": {"type": "integer", "description": "Skip this many output lines/files (paging)."},
        },
        "required": ["pattern"],
    },
)

GLOB_TOOL = ToolSpec(
    name="glob",
    description=(
        "Find files by name pattern, like `find`/glob: '*.csv', '**/*report*', "
        "'docs/*2024*.md'. Returns paths, newest first. Use it to locate files by name "
        "or type before reading or grepping them."
    ),
    parameters={
        "type": "object",
        "properties": {
            "pattern": {"type": "string", "description": "Glob pattern; without '/' it matches file names anywhere."},
            "path": {"type": "string", "description": "Folder to search in. Default: everything."},
        },
        "required": ["pattern"],
    },
)

READ_FILE_TOOL = ToolSpec(
    name="read_file",
    description=(
        "Read a file from the sandbox with line numbers (like `cat -n`). Reads up to "
        "400 lines by default; use offset/limit to page through long files. The text "
        "read is a citable source. Read the relevant region of a file after grep finds "
        "it, when you need full tables, lists, conditions or surrounding context."
    ),
    parameters={
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "File path, e.g. 'docs/report.md'."},
            "offset": {"type": "integer", "description": "First line to read (1-based)."},
            "limit": {"type": "integer", "description": "Number of lines to read (max 2000)."},
        },
        "required": ["path"],
    },
)

FILE_TOOLS = [GREP_TOOL, GLOB_TOOL, READ_FILE_TOOL]
FILE_TOOL_NAMES = {t.name for t in FILE_TOOLS}


def file_tools_prompt(overview: str, *, with_semantic: bool) -> str:
    both = (
        "\nChoosing a search: use search_documents for questions phrased in natural "
        "language or about concepts (it finds paraphrases and other languages); use grep "
        "for exact terms, names, codes, numbers and exhaustive 'find every mention' "
        "checks, and glob for file names. Combine them: grep to confirm or complete what "
        "semantic search found, or search_documents when grep finds nothing because the "
        "wording differs. "
    ) if with_semantic else (
        "\nSearch strategy: start broad with grep (case_insensitive and, for Vietnamese, "
        "accent_insensitive; alternatives with '|', e.g. 'doanh thu|revenue'), then read "
        "the relevant lines with read_file. If grep finds nothing, try synonyms, the "
        "other language, or shorter patterns before concluding the answer is absent. "
    )
    return (
        "\n\n## Workspace files\n"
        "The documents are also available as text files in a read-only sandbox "
        "(grep / glob / read_file). Paths are relative to the sandbox root:\n"
        f"```\n{overview}\n```\n"
        + both
        + "Cite grep matches and read_file results with their source id like any other source."
    )


@dataclass
class FileToolOutput:
    text: str
    sources: list[ChatSourceChunk] = field(default_factory=list)
    detail: str = ""


def _int(args: dict, key: str, default: int | None = None) -> int | None:
    v = args.get(key)
    if v is None or v == "":
        return default
    try:
        return int(v)
    except (TypeError, ValueError):
        raise FileSearchError(f"{key} must be an integer") from None


def _bool(args: dict, key: str) -> bool:
    v = args.get(key)
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes")
    return bool(v)


class FileToolRunner:
    """Runs file tools for one chat turn (the sandbox is built once, lazily)."""

    def __init__(self, db, workspace_id: int, document_ids: list[int] | None = None):
        self.db = db
        self.workspace_id = workspace_id
        self.document_ids = set(document_ids) if document_ids else None
        self._sandbox: FileSandbox | None = None
        self._paths: dict[str, int] = {}

    async def sandbox(self) -> FileSandbox:
        if self._sandbox is None:
            sb, paths = await workspace_sandbox(self.db, self.workspace_id)
            if self.document_ids is not None:
                allowed = {p for p, d in paths.items() if d in self.document_ids}
                # linked folders are not documents: hidden when the chat is
                # restricted to some documents
                sb = FileSandbox({"docs": sb.roots["docs"]}, allowed_files=allowed)
            self._sandbox, self._paths = sb, paths
        return self._sandbox

    async def overview(self) -> str:
        sb = await self.sandbox()
        return await asyncio.to_thread(sb.overview)

    def _source(self, cid: str, path: str, start: int, end: int, content: str, score: float = 1.0) -> ChatSourceChunk:
        if len(content) > MAX_SOURCE_CHARS:
            content = content[:MAX_SOURCE_CHARS] + "\n[...]"
        return ChatSourceChunk(
            index=cid,
            chunk_id=f"file:{path}:{start}-{end}",
            content=content,
            document_id=self._paths.get(path, 0),
            page_no=0,
            heading_path=[path, f"lines {start}-{end}"],
            score=score,
            source_type="file",
        )

    async def run(self, name: str, args: dict, new_cid) -> FileToolOutput:
        """Execute one file tool. ``new_cid()`` returns a fresh citation id.
        Raises :class:`FileSearchError` for bad arguments."""
        sb = await self.sandbox()
        if name == GLOB_TOOL.name:
            pattern = str(args.get("pattern") or "")
            text = await asyncio.to_thread(sb.glob, pattern, args.get("path"))
            return FileToolOutput(text, detail=f"Finding files: {pattern[:60]}")

        if name == READ_FILE_TOOL.name:
            path = str(args.get("path") or "").strip()
            offset = _int(args, "offset", 1)
            limit = _int(args, "limit", None)
            rendered, first, last, raw = await asyncio.to_thread(
                sb.read, path, offset, limit if limit is not None else 400)
            vpath = path.strip().lstrip("/")
            if last == 0:
                return FileToolOutput(rendered, detail=f"Reading {vpath}")
            cid = new_cid()
            src = self._source(cid, vpath, first, last, raw)
            return FileToolOutput(f"[{cid}] {vpath} lines {first}-{last}\n{rendered}", [src],
                                  detail=f"Reading {vpath}:{first}-{last}")

        if name == GREP_TOOL.name:
            pattern = str(args.get("pattern") or "")
            ctx = _int(args, "context", 0) or 0
            before, after = _int(args, "before", ctx) or 0, _int(args, "after", ctx) or 0
            # Context lines only mean something next to matching lines: a call
            # that asks for them wants content (like ``rg -C``), not file names.
            # Without this the model saw file names, repeated the same call and
            # ran out of steps.
            mode = str(args.get("output_mode") or ("content" if before or after else "files_with_matches"))
            res = await asyncio.to_thread(
                sb.grep, pattern,
                path=args.get("path") or None,
                glob=args.get("glob") or None,
                file_type=args.get("type") or None,
                output_mode=mode,
                case_insensitive=_bool(args, "case_insensitive") or _bool(args, "-i"),
                accent_insensitive=_bool(args, "accent_insensitive"),
                before=before,
                after=after,
                multiline=_bool(args, "multiline"),
                head_limit=_int(args, "head_limit", DEFAULT_HEAD_LIMIT),
                offset=_int(args, "offset", 0) or 0,
            )
            detail = f"Grep: {pattern[:70]}"
            if not res.total and (args.get("path") or args.get("glob") or args.get("type")):
                # A search narrowed to the file the question seems to be about
                # found nothing; the model then answered "not in the documents"
                # although another document had it. Say where it does match.
                elsewhere = await asyncio.to_thread(
                    sb.grep, pattern, output_mode="files_with_matches", head_limit=5,
                    case_insensitive=_bool(args, "case_insensitive") or _bool(args, "-i"),
                    accent_insensitive=_bool(args, "accent_insensitive"), multiline=_bool(args, "multiline"))
                if elsewhere.total:
                    files = [x.strip() for x in elsewhere.text.splitlines()[1:] if x.strip()]
                    return FileToolOutput(
                        f"No matches for /{pattern}/ in the files searched, but {elsewhere.total} other file(s) "
                        f"match: {', '.join(files)}. Search them (without path/glob) before concluding the "
                        "documents do not say.", detail=detail)
            if res.mode == "files_with_matches" and res.total:
                return FileToolOutput(
                    res.text + "\n(File names only. To see the matching lines, call grep again with "
                    "output_mode='content', or read_file one of these files.)", detail=detail)
            if res.mode != "content":
                return FileToolOutput(res.text, detail=detail)
            if not res.hunks:
                return FileToolOutput(f"No matches for /{pattern}/.", detail=detail)
            parts, sources = [], []
            for h in res.hunks:
                cid = new_cid()
                body = h.render()
                sources.append(self._source(cid, h.path, h.start, h.end,
                                            "\n".join(t for _, t, _ in h.lines)))
                parts.append(f"[{cid}] {h.path}:{h.start}-{h.end}\n{body}")
            head = f"{res.total} match(es)"
            if res.truncated:
                head += " (output truncated; narrow the pattern/path or page with offset)"
            return FileToolOutput(head + "\n\n" + "\n\n".join(parts), sources, detail=detail)

        raise FileSearchError(f"unknown file tool {name}")
