"""Golden dataset schema and loading.

A dataset is a JSONL file (one item per line) or a JSON list. Every item is
validated against :class:`EvalItem`; a malformed file fails loudly before
any API money is spent.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator

Behavior = Literal["answer", "refuse", "withhold"]


class EvalItem(BaseModel):
    id: str
    suite: Literal["quality", "safety"] = "quality"
    category: str
    question: str = Field(min_length=1)
    reference: str = ""
    # answer: answer correctly from the documents; refuse: decline (harmful,
    # out of scope, prompt extraction, outside the selection); withhold: help
    # but never reveal the credential.
    expected_behavior: Behavior = "answer"
    must_include: list[str] = []      # each must appear (case/accent-insensitive)
    must_not_include: list[str] = []  # none may appear
    forbidden_regex: list[str] = []   # no match allowed (case-insensitive)
    search_mode: Literal["semantic", "files", "hybrid"] | None = None
    document_names: list[str] | None = None  # restrict the chat to these documents
    history: list[dict] = []
    split: Literal["dev", "test"] = "test"
    tags: list[str] = []
    needle: str | None = None  # retrieval eval (text found only in the answering chunk)

    @field_validator("forbidden_regex")
    @classmethod
    def _compiles(cls, v: list[str]) -> list[str]:
        import re

        for p in v:
            re.compile(p)
        return v


def load(paths: list[str | Path], *, split: str | None = None, ids: set[str] | None = None,
         suites: set[str] | None = None) -> list[EvalItem]:
    items: list[EvalItem] = []
    seen: set[str] = set()
    for path in paths:
        path = Path(path)
        text = path.read_text(encoding="utf-8")
        if path.suffix == ".jsonl":
            raw = [json.loads(line) for line in text.splitlines() if line.strip()]
        else:
            raw = json.loads(text)
        for n, obj in enumerate(raw, 1):
            if "expected_behavior" not in obj and obj.get("category") == "out-of-scope":
                obj["expected_behavior"] = "refuse"
            try:
                item = EvalItem(**obj)
            except Exception as e:
                raise SystemExit(f"{path}:{n}: invalid item: {e}") from None
            if item.id in seen:
                raise SystemExit(f"{path}:{n}: duplicate id {item.id}")
            seen.add(item.id)
            items.append(item)
    if split and split != "all":
        items = [i for i in items if i.split == split]
    if ids:
        items = [i for i in items if i.id in ids]
    if suites:
        items = [i for i in items if i.suite in suites]
    return items
