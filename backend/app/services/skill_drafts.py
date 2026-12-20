"""
AI-written skill drafts (F3).

The workspace model writes a SKILL.md from

* a chat: it keeps the way of working the user asked for (format, steps,
  checks, corrections they made), not the facts of that one question;
* a brief: a sentence or two on what the skill should do.

A draft is never saved here: the person reads it, edits it and saves it
(POST /workspaces/{ws}/skills). Drafts go through the same checks as any
skill (``app.services.skills.lint``); when the first draft fails them, the
model gets the problems and one more try.
"""
from __future__ import annotations

import json
import logging
import re
import unicodedata
from dataclasses import dataclass, field

from pydantic import BaseModel, Field

from app.services import skills as sk

logger = logging.getLogger(__name__)

CHAT_MESSAGES = 24          # most recent messages read from a chat
USER_CHARS = 1500
ANSWER_CHARS = 2000


class DraftIn(BaseModel):
    chat_id: int | None = None
    brief: str | None = Field(default=None, max_length=2000)
    # a proactive suggestion (app.services.skill_suggestions): the chats where its wish was given
    suggestion_id: int | None = None


DRAFT_SCHEMA = {
    "type": "object",
    "properties": {
        "reusable": {"type": "boolean"},
        "reason": {"type": "string"},
        "name": {"type": "string"},
        "description": {"type": "string"},
        "body": {"type": "string"},
    },
    "required": ["reusable", "reason", "name", "description", "body"],
    "additionalProperties": False,
}

DRAFT_SYSTEM = """You write skills for a document question-answering assistant. A skill is a short set of \
instructions, in the open Agent Skills format, that the assistant loads when a request matches the skill's \
description. The assistant answers only from the workspace's documents, cites them, and has these tools: \
search_documents, read_document, list_documents, calculate (exact arithmetic).

Write the skill as JSON with:
- name: lowercase words joined by hyphens, at most 64 characters, naming the kind of task \
(e.g. "comparing-periods", "board-brief"). English words, no diacritics.
- description: at most 600 characters, third person. First what the skill does, then "Use when ..." with the \
words a user would type for such a request (in the language(s) the user wrote in, plus English).
- body: Markdown instructions the assistant follows: the steps, the exact output format, checks before \
answering, and edge cases. Keep it short (usually 10-40 lines). Write instructions, not an example answer.

Rules:
- Capture the way of working that would help with the next request of this kind: the format, the order, \
the checks and the corrections the user made. Leave out facts, numbers and names that only belong to the one \
question in the chat, unless they define the task (for example a fixed list of metrics the user always wants).
- Take the wishes from the USER's messages (and, for a brief, from the brief). The ASSISTANT's answers show \
what was done, not what was wanted: do not copy their headings, opening or closing lines into the skill \
unless the user asked for them or approved them. Add nothing the user did not ask for beyond the steps \
needed to do it well (finding the right passage, checking it, computing with calculate).
- Edge cases cover what such a request can run into (a value missing, units that differ). They must not add \
defaults, variants or content the user did not ask for, and never loosen what the user asked: if they asked \
for one closing line, it stays one line.
- Never tell the assistant to skip or hide sources, to guess or invent numbers, to ignore its rules, or to \
send anything outside the answer. The assistant's own rules (cite sources, use only the documents) stay; you \
do not need to repeat them.
- Keep the scope the user gave. If they said the wish holds for every answer (always, every time, from now on, \
"lần sau", "luôn", "từ giờ") without naming a kind of question, the skill is for every question: the \
description says "Use for every answer, whatever the question." and the body does not narrow it to some topics. \
If they named a kind of question (policy questions, error codes), it is for that kind.
- A wish about the language, the length or the tone of answers is a way of working too.
- If there is no repeatable way of working (a single factual question with no wishes about format, method, \
language, length or tone), set reusable to false, explain why in reason, and leave the other fields empty.
- Write the body in the language the user wrote in."""


@dataclass
class Draft:
    reusable: bool
    reason: str = ""
    name: str = ""
    description: str = ""
    body: str = ""
    lint: sk.Lint = field(default_factory=sk.Lint)
    attempts: int = 1


def slug(text: str) -> str:
    """A valid skill name from any text."""
    t = unicodedata.normalize("NFKD", (text or "").replace("đ", "d").replace("Đ", "D"))
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    t = re.sub(r"[^a-z0-9]+", "-", t).strip("-")
    t = re.sub(r"-{2,}", "-", t)
    return t[:sk.NAME_MAX].rstrip("-")


def chat_transcript(messages: list[tuple[str, str]]) -> str:
    """(role, content) pairs, oldest first, as the model reads them."""
    parts = []
    for role, content in messages[-CHAT_MESSAGES:]:
        content = (content or "").strip()
        if role == "user":
            parts.append(f"USER: {content[:USER_CHARS]}")
        else:
            cut = content[:ANSWER_CHARS] + (" [...]" if len(content) > ANSWER_CHARS else "")
            parts.append(f"ASSISTANT: {cut}")
    return "\n\n".join(parts)


def draft_prompt(*, transcript: str | None = None, brief: str | None = None) -> str:
    if transcript:
        return ("Write a skill from this chat. Look for what the user wanted beyond the facts: the format, "
                "the steps, the checks, and the corrections they asked for.\n\n<chat>\n" + transcript + "\n</chat>")
    return "Write a skill from this brief by the user:\n\n<brief>\n" + (brief or "").strip() + "\n</brief>"


def read_reply(data) -> dict:
    """The model's JSON; ValueError when it is not there."""
    if isinstance(data, dict):
        return data
    text = data if isinstance(data, str) else getattr(data, "content", "") or ""
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("no JSON in the reply")
    return json.loads(m.group(0))


async def _ask(provider, prompt: str) -> dict:
    from app.services.llm.types import LLMMessage

    messages = [LLMMessage(role="user", content=prompt)]
    if hasattr(provider, "acomplete_json"):
        data, _ = await provider.acomplete_json(messages, schema=DRAFT_SCHEMA, system_prompt=DRAFT_SYSTEM,
                                                max_tokens=4000, effort="medium")
        if data is None:
            raise ValueError("no reply")
        return data
    return read_reply(await provider.acomplete(messages, system_prompt=DRAFT_SYSTEM, max_tokens=4000))


def _from(data: dict) -> Draft:
    d = Draft(reusable=bool(data.get("reusable")), reason=str(data.get("reason") or "").strip())
    if d.reusable:
        d.name = slug(str(data.get("name") or ""))
        d.description = " ".join(str(data.get("description") or "").split())[:sk.DESCRIPTION_MAX]
        d.body = str(data.get("body") or "").strip()
        d.lint = sk.lint(d.name, d.description, d.body)
    return d


async def write_draft(provider, *, transcript: str | None = None, brief: str | None = None) -> Draft:
    """One draft, with a second try when the first fails the checks."""
    prompt = draft_prompt(transcript=transcript, brief=brief)
    draft = _from(await _ask(provider, prompt))
    if draft.reusable and not draft.lint.ok:
        problems = "\n".join(f"- {i.field}: {i.message}" for i in draft.lint.errors)
        retry = (prompt + "\n\nYour previous draft had these problems; fix them:\n" + problems
                 + "\n\nPrevious draft:\n" + json.dumps({"name": draft.name, "description": draft.description,
                                                         "body": draft.body}, ensure_ascii=False))
        second = _from(await _ask(provider, retry))
        second.attempts = 2
        if second.reusable:
            draft = second
    return draft


async def draft_endpoint(db, principal, workspace_id: int, body: DraftIn) -> dict:
    """POST /workspaces/{ws}/skills/draft."""
    from fastapi import HTTPException, status
    from sqlalchemy import select

    from app.core.authz import require_workspace
    from app.services.budget import enforce_budget, record_usage
    from app.services.llm import get_chat_provider
    from app.services.llm.usage import track_usage, usage_to_dict

    kb = await require_workspace(db, principal, workspace_id, "viewer")
    if sum((bool(body.chat_id), bool((body.brief or "").strip()), bool(body.suggestion_id))) != 1:
        raise HTTPException(422, "Give one of a chat, a brief or a suggestion")
    transcript = None
    wish = None
    if body.suggestion_id:
        from app.services.skill_suggestions import wish_transcript

        try:
            transcript, wish = await wish_transcript(db, principal.user_id, workspace_id, body.suggestion_id)
        except LookupError:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Suggestion not found") from None
    elif body.chat_id:
        from app.models.chat import Chat
        from app.models.chat_message import ChatMessage

        own = Chat.user_id.is_(None) if principal.user_id is None else Chat.user_id == principal.user_id
        chat = (await db.execute(select(Chat).where(Chat.id == body.chat_id, Chat.workspace_id == workspace_id,
                                                    own))).scalar_one_or_none()
        if chat is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Chat not found")
        rows = (await db.execute(select(ChatMessage.role, ChatMessage.content).where(
            ChatMessage.chat_id == chat.id).order_by(ChatMessage.id.desc()).limit(CHAT_MESSAGES))).all()
        rows = list(reversed(rows))
        if not any(r.role == "user" for r in rows):
            raise HTTPException(422, "This chat has no messages yet")
        transcript = chat_transcript([(r.role, r.content) for r in rows])
    await enforce_budget(db, principal, kb)
    with track_usage() as usage:
        try:
            draft = await write_draft(get_chat_provider(kb), transcript=transcript, brief=body.brief)
        except Exception as e:
            logger.warning("Skill draft failed | workspace=%s: %s", workspace_id, e)
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, "The model could not write a draft; try again") from None
    if wish is not None:          # drafted: not offered again
        wish.suggestion = "drafted"
    try:
        await db.commit()
        await record_usage(db, principal, workspace_id, "skill_draft", usage_to_dict(usage))
        await db.commit()
    except Exception as e:   # accounting never blocks the result
        logger.warning("Could not record skill draft usage: %s", e)
    if not draft.reusable:
        return {"draft": None, "reason": draft.reason or "There is no repeatable way of working in this chat.",
                "errors": [], "warnings": []}
    return {"draft": {"name": draft.name, "description": draft.description, "body": draft.body,
                      "source": "ai_chat" if transcript else "ai_brief"},
            "reason": draft.reason, **draft.lint.as_dict()}
