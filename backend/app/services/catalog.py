"""
The organization's catalog of skills (F5, docs/design/08_FEATURES.md §8):
snapshots, their hash and the differences shown before an update.

A snapshot is the part of a skill that tells the agent what to do: the
SKILL.md fields and the files that come with it. ``enabled`` and usage
counts are the workspace's own and are not part of it.
"""
from __future__ import annotations

import difflib
import hashlib
import json

from app.services import skills as sk

FIELDS = ("name", "description", "body", "license", "compatibility", "metadata", "files")
DIFF_MAX_LINES = 400


def snapshot_of(skill) -> dict:
    """The content of a ``Skill`` row as a snapshot."""
    return normalize({"name": skill.name, "description": skill.description, "body": skill.body,
                      "license": skill.license, "compatibility": skill.compatibility,
                      "metadata": skill.meta, "files": skill.files})


def normalize(snap: dict) -> dict:
    """Empty and missing optional fields are the same thing."""
    out = {}
    for f in FIELDS:
        v = snap.get(f)
        if f in ("metadata", "files"):
            v = {str(k): str(x) for k, x in v.items()} if v else None
        elif f in ("license", "compatibility"):
            v = v or None
        else:
            v = v or ""
        out[f] = v
    return out


def content_hash(snap: dict) -> str:
    data = json.dumps(normalize(snap), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def lint(snap: dict) -> sk.Lint:
    s = normalize(snap)
    return sk.lint(s["name"], s["description"], s["body"], files=s["files"], license=s["license"],
                   compatibility=s["compatibility"])


def skill_md(snap: dict) -> str:
    s = normalize(snap)
    return sk.render_skill_md(s["name"], s["description"], s["body"], license=s["license"],
                              compatibility=s["compatibility"], metadata=s["metadata"])


def _unified(a: str, b: str, path: str) -> str:
    lines = list(difflib.unified_diff(a.splitlines(), b.splitlines(), fromfile=f"a/{path}", tofile=f"b/{path}",
                                      lineterm=""))
    if len(lines) > DIFF_MAX_LINES:
        lines = lines[:DIFF_MAX_LINES] + [f"... {len(lines) - DIFF_MAX_LINES} more lines"]
    return "\n".join(lines)


def diff(old: dict | None, new: dict) -> list[dict]:
    """What changes from ``old`` to ``new``, file by file: SKILL.md first, then
    each added, removed or changed file. ``old`` None means everything is new."""
    old_n = normalize(old) if old is not None else None
    new_n = normalize(new)
    out: list[dict] = []
    a = skill_md(old_n) if old_n else ""
    b = skill_md(new_n)
    if a != b:
        out.append({"path": "SKILL.md", "change": "added" if old_n is None else "changed",
                    "diff": _unified(a, b, "SKILL.md")})
    old_files = (old_n or {}).get("files") or {}
    new_files = new_n["files"] or {}
    for path in sorted(set(old_files) | set(new_files)):
        x, y = old_files.get(path), new_files.get(path)
        if x == y:
            continue
        change = "added" if x is None else "removed" if y is None else "changed"
        out.append({"path": path, "change": change, "diff": _unified(x or "", y or "", path)})
    return out
