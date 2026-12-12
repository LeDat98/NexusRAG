"""Short display names for documents ("Annual report 2024", not
"helios_annual_report_2024_FINAL(1).pdf"): design 06 §7 item 5.

The name is derived from the file name until a user renames the document.
"""
from __future__ import annotations

import re
from pathlib import PurePath

MAX_LEN = 80
_COPY_MARKERS = re.compile(r"(?:\s*\(\d+\)|\s+-\s*copy(?:\s*\d+)?|\s+copy(?:\s*\d+)?)+$", re.I)
_LEADING_COPY = re.compile(r"^copy of\s+", re.I)
_NOISE = re.compile(r"(?:\s+(?:final|v\d+(?:\.\d+)*|draft))+$", re.I)


def derive_display_name(filename: str) -> str:
    stem = PurePath(filename or "").name
    if "." in stem.strip(".") and len(stem.rsplit(".", 1)[1]) <= 5:
        stem = stem.rsplit(".", 1)[0]
    name = re.sub(r"[_\s]+", " ", stem)
    if " " not in name.strip():  # one-word names use - or . as separators
        name = re.sub(r"(?<=\w)-(?=\w)|(?<=[^\W\d])\.(?=[^\W\d])", " ", name)
    name = _LEADING_COPY.sub("", name.strip())
    for rx in (_COPY_MARKERS, _NOISE, _COPY_MARKERS):
        trimmed = rx.sub("", name).strip()
        name = trimmed or name
    name = re.sub(r"\s{2,}", " ", name).strip(" -.")
    if not name:
        return (filename or "Untitled")[:MAX_LEN]
    if name == name.lower():
        name = name[0].upper() + name[1:]
    return name if len(name) <= MAX_LEN else name[:MAX_LEN - 1].rstrip() + "…"
