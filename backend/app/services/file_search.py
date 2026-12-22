"""
File search sandbox (Claude Code-style grep / glob / read)
==========================================================

Gives the chat agent the raw-text search tools a coding agent uses on a
repository, over a read-only *sandbox* per workspace:

- ``docs/``: a text mirror of every indexed document (its parsed markdown),
  kept in sync with the database (:func:`sync_document_mirror`).
- extra named roots: folders on the server linked to the workspace (local
  folder connectors), searched in place, read-only.

The agent sees virtual paths such as ``docs/helios_annual_report_2024.md`` or
``repo/src/app.py``. Every path is resolved inside its root (no ``..`` or
symlink escapes). Searches use ripgrep when it is installed (fast, respects
``.gitignore``) and a pure-Python engine otherwise; both return the same
shapes.

Beyond grep, two things a document corpus needs: ``accent_insensitive`` (match
"nha may" against "nhà máy") and *hunks*: content matches are grouped per file
into line ranges that become citable sources in the chat.
"""
from __future__ import annotations

import fnmatch
import json
import logging
import os
import re
import shutil
import subprocess
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

logger = logging.getLogger(__name__)

# Output budgets (keep tool results small: they are re-read every step).
DEFAULT_HEAD_LIMIT = 100          # lines / files / counts returned per call
MAX_HEAD_LIMIT = 500
MAX_LINE_CHARS = 400              # longer lines are cut in grep output
DEFAULT_READ_LINES = 400
MAX_READ_LINES = 2000
MAX_READ_CHARS = 60_000
MAX_CONTEXT_LINES = 10
MAX_HUNKS = 20                    # citable hunks per content search
MAX_FILE_BYTES = 20 * 1024 * 1024
RG_TIMEOUT_SECONDS = 15

# File types for the ``type`` filter (subset of ripgrep's names).
FILE_TYPES: dict[str, list[str]] = {
    "md": ["*.md", "*.markdown"],
    "txt": ["*.txt"],
    "csv": ["*.csv", "*.tsv"],
    "json": ["*.json", "*.jsonl"],
    "yaml": ["*.yaml", "*.yml"],
    "html": ["*.html", "*.htm"],
    "xml": ["*.xml"],
    "py": ["*.py"],
    "js": ["*.js", "*.jsx", "*.mjs", "*.cjs"],
    "ts": ["*.ts", "*.tsx"],
    "java": ["*.java"],
    "go": ["*.go"],
    "rust": ["*.rs"],
    "c": ["*.c", "*.h"],
    "cpp": ["*.cpp", "*.cc", "*.hpp", "*.hh"],
    "sql": ["*.sql"],
    "sh": ["*.sh", "*.bash"],
}

# Vietnamese (and common Latin) accent classes for accent-insensitive search.
_ACCENT_CLASSES = {
    "a": "aàáảãạăằắẳẵặâầấẩẫậ", "e": "eèéẻẽẹêềếểễệ", "i": "iìíỉĩị",
    "o": "oòóỏõọôồốổỗộơờớởỡợ", "u": "uùúủũụưừứửữự", "y": "yỳýỷỹỵ", "d": "dđ",
    "c": "cç", "n": "nñ",
}


# Files that commonly hold credentials: never listed, searched or read, even
# inside a linked folder (hidden files such as .env are skipped as well).
_SENSITIVE_NAME = re.compile(
    r"(^id_(rsa|dsa|ecdsa|ed25519)(\.pub)?$|\.(pem|key|p12|pfx|jks|keystore|kdbx|gpg|asc|ppk)$"
    r"|^(credentials|secrets?)(\.[a-z0-9]+)?$|^\.?env(\..*)?$|\.env$|^\.?netrc$|^\.?pgpass$"
    r"|^\.?htpasswd$|^service[-_]?account.*\.json$)",
    re.IGNORECASE,
)
SENSITIVE_GLOBS = ["!*.pem", "!*.key", "!*.p12", "!*.pfx", "!*.jks", "!*.keystore", "!*.kdbx", "!*.gpg",
                   "!*.asc", "!*.ppk", "!id_rsa*", "!id_dsa*", "!id_ecdsa*", "!id_ed25519*",
                   "!credentials", "!credentials.*", "!secret", "!secret.*", "!secrets", "!secrets.*",
                   "!*.env", "!env", "!env.*", "!netrc", "!pgpass", "!htpasswd", "!service*account*.json"]


def is_sensitive_name(name: str) -> bool:
    return bool(_SENSITIVE_NAME.search(name))


class FileSearchError(ValueError):
    """A tool-level error reported back to the model (bad path, bad regex...)."""


def _rg_binary() -> str | None:
    return shutil.which("rg")


def strip_accents(text: str) -> str:
    text = text.replace("đ", "d").replace("Đ", "D")
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


def accent_insensitive_pattern(pattern: str) -> str:
    """Rewrite a regex so plain letters also match their accented forms.

    Letters inside ``[...]`` classes and escape sequences are left alone.
    """
    out: list[str] = []
    i, in_class = 0, False
    while i < len(pattern):
        ch = pattern[i]
        if ch == "\\" and i + 1 < len(pattern):
            out.append(pattern[i:i + 2])
            i += 2
            continue
        if ch == "[" and not in_class:
            in_class = True
        elif ch == "]" and in_class:
            in_class = False
        base = strip_accents(ch).lower()
        if not in_class and base in _ACCENT_CLASSES and ch.isalpha():
            chars = _ACCENT_CLASSES[base]
            out.append("[" + chars + chars.upper() + "]")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------

@dataclass
class Hunk:
    """Consecutive matched (and context) lines of one file."""
    path: str
    start: int
    end: int
    lines: list[tuple[int, str, bool]] = field(default_factory=list)  # (lineno, text, is_match)

    def render(self) -> str:
        return "\n".join(
            f"{n}{':' if m else '-'}{t}" for n, t, m in self.lines
        )


@dataclass
class GrepResult:
    mode: str
    text: str
    hunks: list[Hunk] = field(default_factory=list)
    total: int = 0
    truncated: bool = False


# ---------------------------------------------------------------------------
# Sandbox
# ---------------------------------------------------------------------------

class FileSandbox:
    """Read-only view over named root directories, addressed by virtual paths."""

    def __init__(self, roots: dict[str, Path], *, use_ripgrep: bool | None = None,
                 allowed_files: set[str] | None = None):
        """``allowed_files``: if given, only these virtual paths (files) are
        visible: used when a chat is restricted to some documents."""
        self.allowed = {p.strip("/") for p in allowed_files} if allowed_files is not None else None
        self.roots: dict[str, Path] = {}
        for name, path in roots.items():
            if not re.fullmatch(r"[A-Za-z0-9_.\-]+", name) or name in (".", ".."):
                raise ValueError(f"invalid root name {name!r}")
            self.roots[name] = Path(path).resolve()
        self._rg = _rg_binary() if use_ripgrep in (None, True) else None
        if use_ripgrep and not self._rg:
            raise RuntimeError("ripgrep (rg) is not installed")

    # -- paths ---------------------------------------------------------------

    def resolve(self, vpath: str | None) -> tuple[str | None, Path | None]:
        """Virtual path -> (root name, real path). ``None``/"" / "." / "/" is the
        sandbox itself (all roots)."""
        p = (vpath or "").strip().replace("\\", "/")
        p = p.lstrip("/")
        parts = [x for x in PurePosixPath(p).parts if x not in ("", ".")] if p else []
        if not parts:
            return None, None
        if ".." in parts:
            raise FileSearchError(f"'..' is not allowed in paths: {vpath}")
        root = parts[0]
        if root not in self.roots:
            raise FileSearchError(
                f"No such path: {vpath}. Top-level folders: {', '.join(sorted(self.roots)) or '(none)'}"
            )
        base = self.roots[root]
        real = base.joinpath(*parts[1:]).resolve() if len(parts) > 1 else base
        if real != base and base not in real.parents:
            raise FileSearchError(f"Path escapes the sandbox: {vpath}")
        return root, real

    def to_virtual(self, real: Path) -> str:
        real = Path(real)
        for name, base in self.roots.items():
            try:
                rel = real.relative_to(base)
            except ValueError:
                continue
            return str(PurePosixPath(name, *rel.parts)) if rel.parts else name
        raise FileSearchError(f"outside sandbox: {real}")

    def _search_targets(self, vpath: str | None) -> list[Path]:
        root, real = self.resolve(vpath)
        if root is None:
            return [b for b in self.roots.values() if b.exists()]
        if not real.exists():
            raise FileSearchError(f"No such file or directory: {vpath}")
        return [real]

    # -- listing ---------------------------------------------------------------

    def _walk_files(self, targets: list[Path]):
        """Every regular file under ``targets`` (no symlink following below the
        roots, hidden entries skipped)."""
        for target in targets:
            if target.is_file():
                if is_sensitive_name(target.name) or any(p.startswith(".") for p in target.parts[-1:]):
                    continue
                if self.allowed is None or self.to_virtual(target) in self.allowed:
                    yield target
                continue
            for dirpath, dirnames, filenames in os.walk(target, followlinks=False):
                dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
                for fn in sorted(filenames):
                    if fn.startswith(".") or is_sensitive_name(fn):
                        continue
                    fp = Path(dirpath) / fn
                    if fp.is_symlink() or not fp.is_file():
                        continue
                    if self.allowed is not None and self.to_virtual(fp) not in self.allowed:
                        continue
                    yield fp

    def glob(self, pattern: str, path: str | None = None, head_limit: int = DEFAULT_HEAD_LIMIT) -> str:
        """Files matching ``pattern`` (``*.md``, ``**/report*``, ``docs/*.csv``),
        newest first."""
        pattern = (pattern or "").strip()
        if not pattern:
            raise FileSearchError("glob needs a pattern, e.g. '**/*.md'")
        head_limit = _clamp(head_limit, 1, MAX_HEAD_LIMIT, DEFAULT_HEAD_LIMIT)
        targets = self._search_targets(path)
        matches: list[tuple[float, str]] = []
        for fp in self._walk_files(targets):
            vp = self.to_virtual(fp)
            rel_to_target = _rel_from_targets(fp, targets)
            if _glob_match(vp, pattern) or _glob_match(rel_to_target, pattern):
                try:
                    matches.append((fp.stat().st_mtime, vp))
                except OSError:
                    continue
        matches.sort(key=lambda m: (-m[0], m[1]))
        if not matches:
            return f"No files match '{pattern}'."
        shown = [vp for _, vp in matches[:head_limit]]
        more = len(matches) - len(shown)
        return "\n".join(shown) + (f"\n[... {more} more files; narrow the pattern]" if more > 0 else "")

    def overview(self, max_entries: int = 60, max_scan: int = 5000) -> str:
        """Compact listing for the system prompt: each root with up to
        ``max_entries`` files in total (name and size)."""
        lines: list[str] = []
        shown = 0
        for name, base in sorted(self.roots.items()):
            files: list[Path] = []
            if base.exists():
                for fp in self._walk_files([base]):
                    files.append(fp)
                    if len(files) >= max_scan:
                        break
            count = f"{len(files)}+" if len(files) >= max_scan else str(len(files))
            lines.append(f"{name}/  ({count} files)")
            room = max(0, max_entries - shown)
            for fp in files[:room]:
                try:
                    size = fp.stat().st_size
                except OSError:
                    size = 0
                lines.append(f"  {fp.relative_to(base).as_posix()}  ({_human_size(size)})")
            shown += min(room, len(files))
            if len(files) > room:
                lines.append(f"  [... {len(files) - room} more; use glob]")
        return "\n".join(lines) if lines else "(empty)"

    # -- read -------------------------------------------------------------------

    def read(self, vpath: str, offset: int = 1, limit: int = DEFAULT_READ_LINES) -> tuple[str, int, int, str]:
        """Lines ``offset``..``offset+limit-1`` of a file, numbered like ``cat -n``.

        Returns ``(rendered, first_line, last_line, raw_text)``.
        """
        root, real = self.resolve(vpath)
        if root is None or real is None or not real.exists():
            raise FileSearchError(f"No such file: {vpath}")
        if real.is_dir():
            raise FileSearchError(f"{vpath} is a directory; use glob to list it")
        if self.allowed is not None and self.to_virtual(real) not in self.allowed:
            raise FileSearchError(f"No such file: {vpath}")
        rel_parts = real.relative_to(self.roots[root]).parts
        if is_sensitive_name(real.name) or any(x.startswith(".") for x in rel_parts):
            raise FileSearchError(f"Access denied: {vpath} may hold credentials or is hidden")
        if real.stat().st_size > MAX_FILE_BYTES:
            raise FileSearchError(f"{vpath} is too large to read ({_human_size(real.stat().st_size)})")
        data = real.read_bytes()
        if b"\x00" in data[:8192]:
            raise FileSearchError(f"{vpath} is a binary file")
        text = data.decode("utf-8", errors="replace")
        all_lines = text.splitlines()
        total = len(all_lines)
        offset = max(1, int(offset or 1))
        limit = _clamp(limit, 1, MAX_READ_LINES, DEFAULT_READ_LINES)
        if total == 0:
            return f"{vpath} is empty.", 0, 0, ""
        if offset > total:
            raise FileSearchError(f"{vpath} has only {total} lines")
        chunk = all_lines[offset - 1: offset - 1 + limit]
        out, chars, last = [], 0, offset - 1
        for i, line in enumerate(chunk, start=offset):
            if len(line) > 2000:
                line = line[:2000] + " [... line truncated]"
            entry = f"{i:>6}\t{line}"
            if chars + len(entry) > MAX_READ_CHARS and out:
                break
            out.append(entry)
            chars += len(entry) + 1
            last = i
        rendered = "\n".join(out)
        if last < total:
            rendered += f"\n[... lines {last + 1}-{total} not shown; read with offset={last + 1}]"
        raw = "\n".join(all_lines[offset - 1:last])
        return rendered, offset, last, raw

    # -- grep -----------------------------------------------------------------

    def grep(
        self,
        pattern: str,
        *,
        path: str | None = None,
        glob: str | None = None,
        file_type: str | None = None,
        output_mode: str = "files_with_matches",
        case_insensitive: bool = False,
        accent_insensitive: bool = False,
        before: int = 0,
        after: int = 0,
        multiline: bool = False,
        head_limit: int = DEFAULT_HEAD_LIMIT,
        offset: int = 0,
    ) -> GrepResult:
        if not pattern:
            raise FileSearchError("grep needs a pattern")
        if output_mode not in ("files_with_matches", "content", "count"):
            raise FileSearchError("output_mode must be files_with_matches, content or count")
        if file_type and file_type not in FILE_TYPES:
            raise FileSearchError(f"unknown type {file_type!r}; known: {', '.join(sorted(FILE_TYPES))}")
        regex = accent_insensitive_pattern(pattern) if accent_insensitive else pattern
        flags = re.MULTILINE | (re.IGNORECASE if case_insensitive else 0) | (re.DOTALL if multiline else 0)
        try:
            compiled = re.compile(regex, flags)
        except re.error as e:
            raise FileSearchError(f"invalid regex: {e}") from None
        head_limit = _clamp(head_limit, 1, MAX_HEAD_LIMIT, DEFAULT_HEAD_LIMIT)
        offset = max(0, int(offset or 0))
        before = _clamp(before, 0, MAX_CONTEXT_LINES, 0)
        after = _clamp(after, 0, MAX_CONTEXT_LINES, 0)
        targets = self._search_targets(path)
        globs = ([glob] if glob else []) + (FILE_TYPES[file_type] if file_type else [])

        if self._rg and not multiline:
            try:
                matches = self._rg_matches(regex, targets, glob, file_type, case_insensitive, output_mode)
                matches = {f: v for f, v in matches.items()
                           if not is_sensitive_name(f.name)
                           and (self.allowed is None or self.to_virtual(f) in self.allowed)}
            except FileSearchError:
                raise
            except Exception as e:  # pragma: no cover - fall back on any rg trouble
                logger.warning("ripgrep failed (%s); using the Python engine", e)
                matches = self._py_matches(compiled, targets, globs, output_mode, multiline)
        else:
            matches = self._py_matches(compiled, targets, globs, output_mode, multiline)

        return self._format(matches, output_mode, before, after, head_limit, offset, pattern)

    # matches: {real_path: [line numbers]} (content/count) or {real_path: []} (files)

    def _rg_matches(self, regex, targets, glob, file_type, case_insensitive, output_mode):
        args = [self._rg, "--no-config", "--no-messages", "--json" if output_mode != "files_with_matches" else "-l",
                "--max-filesize", str(MAX_FILE_BYTES), "--sort", "path", "--no-ignore"]
        if case_insensitive:
            args.append("-i")
        if glob:
            args += ["--glob", glob]
        for g in FILE_TYPES.get(file_type or "", []):
            args += ["--glob", g]
        for g in SENSITIVE_GLOBS:  # last: a later glob wins in ripgrep
            args += ["--glob", g]
        args += ["-e", regex, "--"] + [str(t) for t in targets]
        try:
            proc = subprocess.run(args, capture_output=True, timeout=RG_TIMEOUT_SECONDS, check=False)
        except subprocess.TimeoutExpired:
            raise FileSearchError("search timed out; narrow the path or pattern") from None
        if proc.returncode == 2 and not proc.stdout:
            err = proc.stderr.decode("utf-8", "replace").strip().splitlines()
            raise FileSearchError(f"invalid search: {err[-1] if err else 'ripgrep error'}")
        out: dict[Path, list[int]] = {}
        if output_mode == "files_with_matches":
            for line in proc.stdout.decode("utf-8", "replace").splitlines():
                if line:
                    out[Path(line)] = []
            return out
        for line in proc.stdout.splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("type") != "match":
                continue
            data = ev["data"]
            fp = Path(data["path"].get("text") or "")
            out.setdefault(fp, []).append(int(data["line_number"]))
        return out

    def _py_matches(self, compiled, targets, globs, output_mode, multiline):
        out: dict[Path, list[int]] = {}
        for fp in self._walk_files(targets):
            vp = self.to_virtual(fp)
            if globs and not any(_glob_match(vp, g) or fnmatch.fnmatch(fp.name, g) for g in globs):
                continue
            try:
                if fp.stat().st_size > MAX_FILE_BYTES:
                    continue
                data = fp.read_bytes()
            except OSError:
                continue
            if b"\x00" in data[:8192]:
                continue
            text = data.decode("utf-8", errors="replace")
            if multiline:
                linenos = sorted({text.count("\n", 0, m.start()) + 1 for m in compiled.finditer(text)})
            else:
                linenos = [i for i, ln in enumerate(text.splitlines(), 1) if compiled.search(ln)]
            if linenos:
                out[fp] = [] if output_mode == "files_with_matches" else linenos
        return out

    def _format(self, matches, mode, before, after, head_limit, offset, pattern) -> GrepResult:
        files = sorted(matches, key=lambda p: self.to_virtual(p))
        if not files:
            return GrepResult(mode, f"No matches for /{pattern}/.")
        if mode == "files_with_matches":
            names = [self.to_virtual(f) for f in files]
            shown = names[offset: offset + head_limit]
            more = len(names) - offset - len(shown)
            text = f"{len(names)} file(s) match:\n" + "\n".join(shown)
            if more > 0:
                text += f"\n[... {more} more; use offset={offset + len(shown)}]"
            return GrepResult(mode, text, total=len(names), truncated=more > 0)
        if mode == "count":
            rows = [(self.to_virtual(f), len(matches[f])) for f in files]
            shown = rows[offset: offset + head_limit]
            total = sum(c for _, c in rows)
            text = f"{total} matching line(s) in {len(rows)} file(s):\n" + "\n".join(f"{p}:{c}" for p, c in shown)
            more = len(rows) - offset - len(shown)
            if more > 0:
                text += f"\n[... {more} more files]"
            return GrepResult(mode, text, total=total, truncated=more > 0)

        # content: group matches (+ context) into hunks per file
        hunks: list[Hunk] = []
        total_matches = sum(len(v) for v in matches.values())
        for fp in files:
            lines = _read_lines(fp)
            spans: list[list[int]] = []
            for ln in sorted(set(matches[fp])):
                s, e = max(1, ln - before), min(len(lines), ln + after)
                if spans and s <= spans[-1][1] + 1:
                    spans[-1][1] = max(spans[-1][1], e)
                else:
                    spans.append([s, e])
            hit = set(matches[fp])
            vp = self.to_virtual(fp)
            for s, e in spans:
                hunk = Hunk(vp, s, e)
                for n in range(s, e + 1):
                    t = lines[n - 1] if n - 1 < len(lines) else ""
                    if len(t) > MAX_LINE_CHARS:
                        t = t[:MAX_LINE_CHARS] + " [...]"
                    hunk.lines.append((n, t, n in hit))
                hunks.append(hunk)
        # head_limit / offset count output lines, like ``grep | head``
        out_hunks: list[Hunk] = []
        skipped = used = 0
        for h in hunks:
            n = len(h.lines)
            if skipped + n <= offset:
                skipped += n
                continue
            if used >= head_limit or len(out_hunks) >= MAX_HUNKS:
                break
            if skipped < offset:  # partially skipped hunk
                cut = offset - skipped
                h = Hunk(h.path, h.lines[cut][0], h.end, h.lines[cut:])
                skipped = offset
            room = head_limit - used
            if len(h.lines) > room:
                h = Hunk(h.path, h.start, h.lines[room - 1][0], h.lines[:room])
            out_hunks.append(h)
            used += len(h.lines)
        truncated = len(out_hunks) < len(hunks) or (out_hunks and out_hunks[-1].end < hunks[-1].end)
        return GrepResult("content", "", hunks=out_hunks, total=total_matches, truncated=bool(truncated))


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _clamp(value, lo: int, hi: int, default: int) -> int:
    try:
        v = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, v))


def _human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} B"


def _read_lines(fp: Path) -> list[str]:
    try:
        return fp.read_bytes().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return []


def _rel_from_targets(fp: Path, targets: list[Path]) -> str:
    for t in targets:
        if t.is_dir():
            try:
                return fp.relative_to(t).as_posix()
            except ValueError:
                continue
    return fp.name


def _glob_match(path: str, pattern: str) -> bool:
    """Glob with ``**`` (any number of directories); a pattern without ``/``
    matches the file name anywhere, as in ripgrep/gitignore."""
    pattern = pattern.strip().lstrip("/")
    if "/" not in pattern:
        return fnmatch.fnmatchcase(PurePosixPath(path).name, pattern)
    regex = _glob_to_regex(pattern)
    return re.fullmatch(regex, path) is not None


def _glob_to_regex(pattern: str) -> str:
    out, i = [], 0
    while i < len(pattern):
        c = pattern[i]
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif c == "*":
            out.append("[^/]*")
            i += 1
        elif c == "?":
            out.append("[^/]")
            i += 1
        elif c == "[":
            j = pattern.find("]", i)
            if j == -1:
                out.append(re.escape(c))
                i += 1
            else:
                out.append(pattern[i:j + 1])
                i = j + 1
        elif c == "{":
            j = pattern.find("}", i)
            if j == -1:
                out.append(re.escape(c))
                i += 1
            else:
                alts = pattern[i + 1:j].split(",")
                out.append("(?:" + "|".join(re.escape(a) for a in alts) + ")")
                i = j + 1
        else:
            out.append(re.escape(c))
            i += 1
    return "".join(out)


# ---------------------------------------------------------------------------
# Workspace sandbox: document mirror + linked folders
# ---------------------------------------------------------------------------

# Extensions kept as-is in the mirror (the parsed text *is* the file's text);
# any other document is mirrored as "<original name>.md".
DOCS_ROOT = "docs"


def workspace_files_dir(workspace_id: int) -> Path:
    """The workspace's mirror: ``data/files/db_<database>/kb_<id>``, so two
    databases with the same workspace id never share one (app.core.instance).
    The mirror is rebuilt from the database whenever it is missing."""
    from app.core import instance
    from app.core.config import settings

    return instance.workspace_dir(settings.BASE_DIR / "data" / "files", workspace_id, rebuildable=True)


def _mirror_name(original: str, doc_id: int, taken: set[str]) -> str:
    name = re.sub(r"[\x00-\x1f/\\:]+", "_", original or f"document-{doc_id}").strip(" .") or f"document-{doc_id}"
    if name.startswith("."):
        name = "_" + name[1:]
    if Path(name).suffix.lower() not in (".md", ".markdown", ".txt"):
        name += ".md"  # the mirror holds parsed Markdown, whatever the source format
    if name.lower() in taken:
        p = Path(name)
        name = f"{p.stem}-{doc_id}{p.suffix}"
    taken.add(name.lower())
    return name


def _load_manifest(base: Path) -> dict:
    try:
        return json.loads((base / ".manifest.json").read_text())
    except (OSError, ValueError):
        return {}


async def sync_document_mirror(db, workspace_id: int) -> dict[str, int]:
    """Bring ``docs/`` in line with the workspace's parsed documents.

    Writes new or changed documents, removes deleted ones. Returns the
    mapping ``mirror file name -> document id``. Cheap when nothing changed:
    one query for (id, name, updated_at) and no file writes.
    """
    from sqlalchemy import select

    from app.models.document import Document

    base = workspace_files_dir(workspace_id)
    docs_dir = base / DOCS_ROOT
    docs_dir.mkdir(parents=True, exist_ok=True)
    manifest = _load_manifest(base)  # {doc_id: {"name":..., "updated":...}}

    rows = (await db.execute(
        select(Document.id, Document.original_filename, Document.updated_at)
        .where(Document.workspace_id == workspace_id, Document.markdown_content.is_not(None))
        .order_by(Document.id)
    )).all()

    taken: set[str] = set()
    wanted: dict[str, dict] = {}
    for doc_id, original, updated in rows:
        prev = manifest.get(str(doc_id))
        # Keep an existing name stable while it stays unique.
        if prev and prev["name"].lower() not in taken:
            name = prev["name"]
            taken.add(name.lower())
        else:
            name = _mirror_name(original, doc_id, taken)
        wanted[str(doc_id)] = {"name": name, "updated": updated.isoformat() if updated else ""}

    changed = [d for d, info in wanted.items()
               if manifest.get(d) != info or not (docs_dir / info["name"]).exists()]
    if changed:
        contents = dict((await db.execute(
            select(Document.id, Document.markdown_content).where(Document.id.in_([int(d) for d in changed]))
        )).all())
        for d in changed:
            target = docs_dir / wanted[d]["name"]
            old = manifest.get(d)
            if old and old["name"] != wanted[d]["name"]:
                (docs_dir / old["name"]).unlink(missing_ok=True)
            tmp = target.with_name("." + target.name + ".tmp")
            tmp.write_text(contents.get(int(d)) or "", encoding="utf-8")
            tmp.replace(target)
    for d, old in manifest.items():
        if d not in wanted:
            (docs_dir / old["name"]).unlink(missing_ok=True)
    if changed or set(manifest) != set(wanted):
        (base / ".manifest.json").write_text(json.dumps(wanted, ensure_ascii=False, indent=1))
    return {info["name"]: int(d) for d, info in wanted.items()}


async def linked_folders(db, workspace_id: int) -> dict[str, Path]:
    """Server folders linked to the workspace (local-folder connectors that
    expose their files), as ``{root name: path}``."""
    try:
        from app.services.connectors import exposed_folders
    except ImportError:  # connectors not installed
        return {}
    return await exposed_folders(db, workspace_id)


async def workspace_sandbox(db, workspace_id: int) -> tuple[FileSandbox, dict[str, int]]:
    """The workspace's sandbox and ``docs/<name> -> document id``."""
    names = await sync_document_mirror(db, workspace_id)
    roots: dict[str, Path] = {DOCS_ROOT: workspace_files_dir(workspace_id) / DOCS_ROOT}
    for name, path in (await linked_folders(db, workspace_id)).items():
        if name != DOCS_ROOT:
            roots[name] = path
    return FileSandbox(roots), {f"{DOCS_ROOT}/{n}": d for n, d in names.items()}


def remove_workspace_files(workspace_id: int) -> None:
    shutil.rmtree(workspace_files_dir(workspace_id), ignore_errors=True)
