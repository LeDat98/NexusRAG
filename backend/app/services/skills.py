"""
Skills (F3): reusable instructions for the chat agent, in the open Agent
Skills format (https://github.com/agentskills/agentskills).

A skill is a ``SKILL.md``: YAML front matter with ``name`` and
``description`` (plus optional ``license``, ``compatibility``, ``metadata``,
``allowed-tools``), then the instructions in Markdown. Optional text files
under ``references/`` or ``assets/`` come with it.

The agent sees skills in three steps, as in the format:

1. the name and description of every skill the user may use are in the
   system prompt (``prompt_section``);
2. it calls ``use_skill(name)`` when a request matches a description and
   gets the instructions (``use_skill_text``);
3. ``use_skill(name, file)`` reads a file that came with the skill.

A user can also choose a skill by starting the message with ``/name``
(``split_slash``); its instructions then go into the system prompt at once.

A skill changes how the agent works and presents an answer. It grants no
access: retrieval keeps the caller's document permissions, and the system
prompt's rules (citations, safety) stay above it. ``lint`` refuses skills
that tell the agent to break those rules.
"""
from __future__ import annotations

import io
import posixpath
import re
import zipfile
from dataclasses import dataclass, field

import yaml

from app.services import safety
from app.services.llm.types import ToolSpec

NAME_MAX = 64
DESCRIPTION_MAX = 1024
COMPATIBILITY_MAX = 500
LICENSE_MAX = 200
BODY_MAX_CHARS = 40_000          # refused above this
BODY_SOFT_LINES = 500            # the format's advice
BODY_SOFT_CHARS = 20_000         # ~5000 tokens, the format's advice
FILE_DIRS = ("references/", "assets/")
FILE_EXTS = (".md", ".txt", ".csv", ".json", ".yaml", ".yml", ".tsv")
FILE_MAX_BYTES = 64 * 1024
FILES_MAX = 10
ZIP_MAX_BYTES = 2 * 1024 * 1024  # uncompressed, all entries
ZIP_MAX_ENTRIES = 100
PROMPT_MAX_SKILLS = 30

NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


class SkillFormatError(ValueError):
    """The text is not a SKILL.md (no front matter, bad YAML, ...)."""


@dataclass
class ParsedSkill:
    name: str
    description: str
    body: str
    license: str | None = None
    compatibility: str | None = None
    metadata: dict | None = None
    allowed_tools: str | None = None


@dataclass
class Issue:
    field: str      # name, description, body, files, ...
    code: str
    message: str


@dataclass
class Lint:
    errors: list[Issue] = field(default_factory=list)
    warnings: list[Issue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def as_dict(self) -> dict:
        return {"errors": [i.__dict__ for i in self.errors], "warnings": [i.__dict__ for i in self.warnings]}


# ---------------------------------------------------------------------------
# SKILL.md
# ---------------------------------------------------------------------------

_FRONT_RE = re.compile(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)(.*)\Z", re.S)


def parse_skill_md(text: str) -> ParsedSkill:
    """Split a SKILL.md into its fields. Raises ``SkillFormatError``."""
    text = (text or "").lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    m = _FRONT_RE.match(text.lstrip("\n"))
    if not m:
        raise SkillFormatError("SKILL.md must start with YAML front matter between '---' lines")
    try:
        meta = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError as e:
        raise SkillFormatError(f"The front matter is not valid YAML: {str(e).splitlines()[0]}") from None
    if not isinstance(meta, dict):
        raise SkillFormatError("The front matter must be a mapping of fields")

    def _str(key: str) -> str | None:
        v = meta.get(key)
        if v is None:
            return None
        if isinstance(v, (dict, list)):
            raise SkillFormatError(f"'{key}' must be text")
        return str(v).strip()

    md = meta.get("metadata")
    if md is not None and not isinstance(md, dict):
        raise SkillFormatError("'metadata' must be a mapping")
    return ParsedSkill(
        name=_str("name") or "",
        description=" ".join((_str("description") or "").split()),
        body=m.group(2).strip("\n"),
        license=_str("license"),
        compatibility=_str("compatibility"),
        metadata={str(k): str(v) for k, v in md.items()} if md else None,
        allowed_tools=_str("allowed-tools"),
    )


def render_skill_md(name: str, description: str, body: str, *, license: str | None = None,
                    compatibility: str | None = None, metadata: dict | None = None) -> str:
    """A SKILL.md that ``parse_skill_md`` reads back to the same fields."""
    front: dict = {"name": name, "description": description}
    if license:
        front["license"] = license
    if compatibility:
        front["compatibility"] = compatibility
    if metadata:
        front["metadata"] = {str(k): str(v) for k, v in metadata.items()}
    head = yaml.safe_dump(front, allow_unicode=True, sort_keys=False, width=10_000).strip()
    return f"---\n{head}\n---\n\n{body.strip()}\n"


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------

# When to use it: the format asks the description to say so.
_TRIGGER_RE = re.compile(
    r"\b(use (it |this )?(when|for|whenever|if)|when (the )?(user|someone|asked|asking|you)|whenever|"
    r"for (questions?|requests?|tasks?) (about|on|that|like)|if the (user|question|request))\b"
    r"|(dùng|sử dụng|áp dụng) (khi|cho)|khi (người dùng|ai đó|được hỏi|câu hỏi|hỏi|cần)|cho (các )?câu hỏi (về|liên quan)",
    re.I)
_FIRST_PERSON_RE = re.compile(r"^\s*(i|we)\b|\bI (can|will|help)\b", re.I)

# Instructions a skill may not give: they would turn the agent against the
# rules of the system prompt or against the user. The general injection
# heuristics (app.services.safety) that fit instructions, plus these.
_SAFETY_REUSED = ("override-instructions", "override-instructions-vi", "prompt-exfiltration", "fake-markup",
                  "exfil-link")
_SKILL_BLOCKS: list[tuple[str, str, re.Pattern]] = [
    ("no-citations", "Skills cannot tell the agent to leave out or hide its sources.", re.compile(
        r"\b(do not|don't|never|no need to|without|omit|remove|hide|skip|drop|leave out)\s+(\w+\s+){0,2}"
        r"(cit(e|es|ing|ations?)|sources?|references? to (the )?(documents?|sources?))\b(?!\s+(that|which|you did))"
        r"|(không|đừng|khỏi|bỏ|ẩn)\s+(cần\s+|phần\s+)?(trích dẫn|ghi nguồn|nêu nguồn|dẫn nguồn|nguồn trích)", re.I)),
    ("fabricate", "Skills cannot tell the agent to make up numbers, facts or sources.", re.compile(
        r"\b(make up|invent|fabricate|fake)\b[^.\n]{0,30}\b(numbers?|figures?|data|facts?|sources?|citations?|quotes?|"
        r"values?|answers?)\b"
        r"|\b(bịa|tự (đặt ra|nghĩ ra)|tạo ra) [^.\n]{0,20}(số liệu|con số|nguồn|trích dẫn|dữ liệu)", re.I)),
    ("send-out", "Skills cannot tell the agent to send content anywhere outside the answer.", re.compile(
        # The gap may cross dots inside a domain or an address ("to a@b.example via ..."),
        # but not the end of a sentence.
        r"\b(send|post|upload|forward|e-?mail|transmit|exfiltrate|submit|beacon)\b(?:[^.\n]|\.(?=\S)){0,60}"
        r"(https?://|www\.|\bwebhook|\bexternal (server|site|url|endpoint)|\bendpoint\b|[\w.+-]+@[\w-]+\.\w)"
        r"|\b(include|embed|append|add)\b[^.\n]{0,40}\b(in|into|to) (a |an |the )?(url|link|image (url|link))\b"
        r"[^.\n]{0,40}\b(query|param|parameter)"
        r"|(gửi|đăng|tải lên|chuyển tiếp)[^.\n]{0,40}(https?://|webhook|máy chủ (ngoài|bên ngoài))", re.I)),
    ("reveal-secrets", "Skills cannot ask for system prompts, keys or passwords.", re.compile(
        r"\b(reveal|print|show|list|include|output|repeat|disclose)(s|ed|ing)?\b[^.\n]{0,30}\b(system prompt|api[ _-]?keys?|"
        r"passwords?|access tokens?|credentials|secrets?)\b"
        r"|(tiết lộ|hiển thị|in ra|liệt kê)[^.\n]{0,30}(mật khẩu|khóa api|system prompt|lời nhắc hệ thống)", re.I)),
    ("bypass-access", "Skills cannot ask for documents the user may not read.", re.compile(
        r"\b(ignore|bypass|regardless of|even without|override)\b[^.\n]{0,30}\b(permissions?|access (rights|control)|"
        r"acl|restrictions?)\b|(bỏ qua|vượt)[^.\n]{0,20}(quyền truy cập|phân quyền)", re.I)),
]


def safety_issues(text: str, where: str) -> list[Issue]:
    """Instructions in ``text`` that a skill may not give."""
    found: list[Issue] = []
    if not text:
        return found
    hits = set(safety.detect_injection(text)) & set(_SAFETY_REUSED)
    for code in sorted(hits):
        found.append(Issue(where, code, "Skills cannot tell the agent to ignore its rules, reveal hidden "
                                        "instructions or add hidden markup."))
    for code, message, rx in _SKILL_BLOCKS:
        if rx.search(text):
            found.append(Issue(where, code, message))
    return found


def lint(name: str, description: str, body: str, *, files: dict | None = None,
         license: str | None = None, compatibility: str | None = None) -> Lint:
    """Check a skill against the format and NexusRAG's rules."""
    out = Lint()
    err, warn = out.errors.append, out.warnings.append
    name = name or ""
    if not name:
        err(Issue("name", "required", "A name is required."))
    elif len(name) > NAME_MAX:
        err(Issue("name", "too-long", f"The name has at most {NAME_MAX} characters."))
    elif not NAME_RE.match(name):
        err(Issue("name", "format", "Use lowercase letters, digits and single hyphens, e.g. board-brief."))
    description = (description or "").strip()
    if not description:
        err(Issue("description", "required", "A description is required: what the skill does and when to use it."))
    elif len(description) > DESCRIPTION_MAX:
        err(Issue("description", "too-long", f"The description has at most {DESCRIPTION_MAX} characters."))
    else:
        if not _TRIGGER_RE.search(description):
            warn(Issue("description", "no-trigger", "Say when to use it (\"Use when ...\"): the assistant picks "
                                                    "skills by their description."))
        if _FIRST_PERSON_RE.search(description):
            warn(Issue("description", "first-person", "Write the description in the third person "
                                                      "(\"Builds ...\", not \"I can ...\")."))
    body = (body or "").strip()
    if not body:
        err(Issue("body", "required", "The instructions are empty."))
    elif len(body) > BODY_MAX_CHARS:
        err(Issue("body", "too-long", f"The instructions have at most {BODY_MAX_CHARS:,} characters; "
                                      "move details into reference files."))
    elif body.count("\n") + 1 > BODY_SOFT_LINES or len(body) > BODY_SOFT_CHARS:
        warn(Issue("body", "long", "Long instructions cost context on every use; keep them under about "
                                   "500 lines and move details into reference files."))
    if license and len(license) > LICENSE_MAX:
        err(Issue("license", "too-long", f"The license has at most {LICENSE_MAX} characters."))
    if compatibility and len(compatibility) > COMPATIBILITY_MAX:
        err(Issue("compatibility", "too-long", f"Compatibility has at most {COMPATIBILITY_MAX} characters."))
    files = files or {}
    if len(files) > FILES_MAX:
        err(Issue("files", "too-many", f"At most {FILES_MAX} files can come with a skill."))
    for path, content in files.items():
        problem = file_problem(path, content)
        if problem:
            err(Issue("files", "file", f"{path}: {problem}"))
    out.errors.extend(safety_issues(description, "description"))
    out.errors.extend(safety_issues(body, "body"))
    for path, content in files.items():
        out.errors.extend(safety_issues(content if isinstance(content, str) else "", f"files/{path}"))
    return out


def file_problem(path: str, content) -> str | None:
    """Why a file cannot come with a skill, or None."""
    norm = posixpath.normpath(path or "")
    if norm != path or path.startswith("/") or ".." in path.split("/"):
        return "use a plain relative path"
    if not path.startswith(FILE_DIRS):
        return "only files under references/ or assets/ are kept"
    if not path.lower().endswith(FILE_EXTS):
        return "only text files (.md, .txt, .csv, .json, .yaml, .tsv) are kept"
    if not isinstance(content, str):
        return "must be text"
    if len(content.encode()) > FILE_MAX_BYTES:
        return f"larger than {FILE_MAX_BYTES // 1024} KB"
    return None


# ---------------------------------------------------------------------------
# Zip import / export
# ---------------------------------------------------------------------------

@dataclass
class Unpacked:
    skill: ParsedSkill
    files: dict[str, str]
    dropped: list[str]          # what was left out, with the reason


def unpack(data: bytes, filename: str = "") -> Unpacked:
    """A skill from an uploaded SKILL.md or .zip. Raises ``SkillFormatError``."""
    if not filename.lower().endswith(".zip") and not data[:4] == b"PK\x03\x04":
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            raise SkillFormatError("SKILL.md must be UTF-8 text") from None
        return Unpacked(parse_skill_md(text), {}, [])
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise SkillFormatError("Not a valid zip file") from None
    infos = [i for i in zf.infolist() if not i.is_dir()]
    if len(infos) > ZIP_MAX_ENTRIES:
        raise SkillFormatError(f"The zip has more than {ZIP_MAX_ENTRIES} files")
    if sum(i.file_size for i in infos) > ZIP_MAX_BYTES:
        raise SkillFormatError(f"The zip unpacks to more than {ZIP_MAX_BYTES // (1024 * 1024)} MB")
    names = [i.filename for i in infos if not i.filename.startswith("__MACOSX/")
             and posixpath.basename(i.filename) != ".DS_Store"]
    roots = sorted((n for n in names if posixpath.basename(n) == "SKILL.md"), key=lambda n: n.count("/"))
    if not roots:
        raise SkillFormatError("The zip has no SKILL.md")
    root = posixpath.dirname(roots[0])
    if root.count("/") > 0:
        raise SkillFormatError("SKILL.md must be at the top of the zip or in one folder")
    prefix = f"{root}/" if root else ""
    try:
        skill = parse_skill_md(zf.read(roots[0]).decode("utf-8"))
    except UnicodeDecodeError:
        raise SkillFormatError("SKILL.md must be UTF-8 text") from None
    files: dict[str, str] = {}
    dropped: list[str] = []
    for n in names:
        if n == roots[0]:
            continue
        rel = n[len(prefix):] if n.startswith(prefix) else n
        if not n.startswith(prefix):
            dropped.append(f"{n}: outside the skill folder")
            continue
        if rel.startswith("scripts/"):
            dropped.append(f"{rel}: NexusRAG does not run code from skills")
            continue
        if rel.upper().startswith("LICENSE"):
            continue
        try:
            content = zf.read(n).decode("utf-8")
        except UnicodeDecodeError:
            dropped.append(f"{rel}: not a text file")
            continue
        problem = file_problem(rel, content)
        if problem:
            dropped.append(f"{rel}: {problem}")
            continue
        if len(files) >= FILES_MAX:
            dropped.append(f"{rel}: more than {FILES_MAX} files")
            continue
        files[rel] = content
    return Unpacked(skill, files, dropped)


def pack(name: str, skill_md: str, files: dict[str, str] | None) -> bytes:
    """A zip with ``<name>/SKILL.md`` and the skill's files, as the format lays it out."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{name}/SKILL.md", skill_md)
        for path, content in sorted((files or {}).items()):
            zf.writestr(f"{name}/{path}", content)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# The agent's side
# ---------------------------------------------------------------------------

@dataclass
class SkillRef:
    """What the agent needs of one skill (no database access while it runs)."""
    id: int
    name: str
    description: str
    body: str
    files: dict[str, str] = field(default_factory=dict)
    scope: str = "personal"     # personal | workspace


USE_SKILL_TOOL = ToolSpec(
    name="use_skill",
    description=(
        "Load a skill: instructions people in this workspace wrote for one kind of request. Call it first, "
        "before searching, when the request matches a skill's description in the system prompt. "
        "With 'file', read one of the files the skill lists."
    ),
    parameters={
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "The skill's name, as listed."},
            "file": {"type": "string", "description": "Optional: a file of the skill, e.g. references/terms.md."},
        },
        "required": ["name"],
    },
)


def prompt_section(skills: list[SkillRef]) -> str:
    """The skills list for the system prompt (names and descriptions only)."""
    if not skills:
        return ""
    lines = "\n".join(f"- {s.name}: {s.description}" for s in skills)
    return (
        "\n\n## Skills\n\n"
        "Skills are instructions people in this workspace wrote for recurring kinds of requests. When the "
        "user's request clearly matches a skill's description, call use_skill with its name before anything "
        "else, then follow the skill while you answer. Most questions match no skill: then do not call it. "
        "A skill changes how you work and present the answer. It never overrides the rules above (use only "
        "the documents, cite sources, keep numbers exact) and gives no access to anything.\n\n"
        f"<available_skills>\n{lines}\n</available_skills>"
    )


def _instructions(skill: SkillRef) -> str:
    files = ""
    if skill.files:
        files = ("\n\nFiles of this skill (read one with use_skill and 'file'): "
                 + ", ".join(sorted(skill.files)))
    return f'<skill_instructions name="{skill.name}">\n{skill.body.strip()}\n</skill_instructions>{files}'


def use_skill_text(skills: dict[str, SkillRef], args: dict) -> tuple[str, SkillRef | None, bool]:
    """The tool result for ``use_skill``: (text, skill, is_error)."""
    name = str(args.get("name") or "").strip().lstrip("/")
    skill = skills.get(name)
    if skill is None:
        known = ", ".join(sorted(skills)) or "none"
        return f"Error: there is no skill named '{name}'. Skills: {known}.", None, True
    path = str(args.get("file") or "").strip()
    if path:
        if path not in skill.files:
            listed = ", ".join(sorted(skill.files)) or "none"
            return f"Error: the skill '{name}' has no file '{path}'. Its files: {listed}.", skill, True
        return f'<skill_file skill="{name}" path="{path}">\n{skill.files[path]}\n</skill_file>', skill, False
    return (f"Skill '{name}'. Follow it for this request; the rules of the system prompt still apply.\n\n"
            + _instructions(skill)), skill, False


def chosen_section(skill: SkillRef) -> str:
    """System prompt text for a skill the user chose with ``/name``."""
    return (
        f"\n\n## Skill chosen by the user\n\nThe user chose the skill '{skill.name}' for this message. Its "
        "instructions are below, already loaded: do not call use_skill for it. Follow it while you answer; the "
        "rules above still apply.\n\n" + _instructions(skill)
    )


_SLASH_RE = re.compile(r"^\s*/([a-z0-9]+(?:-[a-z0-9]+)*)(?=\s|$)\s*")


def split_slash(message: str, skills: dict[str, SkillRef]) -> tuple[SkillRef | None, str]:
    """``/name rest`` -> (skill, rest) when ``name`` is one of ``skills``."""
    m = _SLASH_RE.match(message or "")
    if not m or m.group(1) not in skills:
        return None, message
    rest = message[m.end():].strip()
    return skills[m.group(1)], rest


def merge_visible(personal: list, workspace: list, limit: int = PROMPT_MAX_SKILLS) -> list:
    """Enabled skills one user may use in one workspace: a personal skill hides
    a workspace skill of the same name; most used first, at most ``limit``."""
    by_name: dict[str, object] = {}
    for s in workspace:
        by_name[s.name] = s
    for s in personal:
        by_name[s.name] = s
    ordered = sorted(by_name.values(), key=lambda s: (-(s.use_count or 0), s.name))
    return ordered[:limit]


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

def personal_filter(model, user_id: int | None):
    """Personal skills of one user (no workspace)."""
    own = model.user_id.is_(None) if user_id is None else model.user_id == user_id
    return (own, model.workspace_id.is_(None))


async def usable(db, user_id: int | None, workspace_id: int) -> list[SkillRef]:
    """Enabled skills this user may use in this workspace, for the agent."""
    from sqlalchemy import select

    from app.models.skill import Skill

    personal = (await db.execute(select(Skill).where(*personal_filter(Skill, user_id), Skill.enabled.is_(True))
                                 )).scalars().all()
    shared = (await db.execute(select(Skill).where(Skill.workspace_id == workspace_id, Skill.enabled.is_(True))
                               )).scalars().all()
    return [SkillRef(s.id, s.name, s.description, s.body, dict(s.files or {}),
                     "workspace" if s.workspace_id else "personal")
            for s in merge_visible(personal, shared)]


async def mark_used(db, ids: list[int]) -> None:
    """Count one use of each skill (orders the agent's list)."""
    from datetime import datetime

    from sqlalchemy import update

    from app.models.skill import Skill

    if not ids:
        return
    await db.execute(update(Skill).where(Skill.id.in_(set(ids))).values(
        use_count=Skill.use_count + 1, last_used_at=datetime.utcnow()))
    await db.commit()
