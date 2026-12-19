"""
Proactive skill suggestions (08 F3.5).

When a user tells the assistant *how* to answer ("put it in a table with a
Change column", "lần sau luôn ghi số Điều") and that wish is meant to last,
the app offers to turn it into a skill. It only offers; the skill is drafted
by the model and saved by the person (app.services.skill_drafts).

For each user message whose answer has finished:

1. A free filter on cue words (English and Vietnamese, with or without
   diacritics) drops ordinary questions without a model call.
2. One short model call reads the message and the names and descriptions of
   the skills the user has on, and returns the wish in one line (or none),
   whether the user said it should last ("from now on", "always", "lần
   sau"...), and the skill that already does it, if any.
3. A wish is put in a group with the earlier wishes of the same user in the
   same workspace that mean the same thing: bge-m3 cosine finds candidates,
   one more short call confirms (cosine alone cannot tell "a table with a
   Change column" from "a table with a Source column").
4. Suggest when the wish is meant to last or its group spans another chat;
   and no skill does it yet; and its group was never suggested (whatever the
   answer: "Not now" is final, and covers wishes near a dismissed one too);
   and the chat has no other suggestion.

A failed model call leaves the message to be tried again; nothing is
guessed. Wishes are private to one user, and go with their chat message.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from typing import Awaitable, Callable

import numpy as np

from app.services.prompt_library import fold, from_bytes, own, read_match, to_bytes

logger = logging.getLogger(__name__)

# Chosen on the golden wishes (dev split): ``python -m evalkit skill-wishes``.
CANDIDATE_COSINE = 0.60
# After "Not now", a wish this near a dismissed one is not offered either, without asking the
# model whether it is the same: the live run offered "numbered fix steps, safety warning first"
# after "safety precautions before the steps" was dismissed (cosine 0.79, the matcher said "different").
DISMISSED_NEAR = 0.70
MAX_CANDIDATES = 3
MAX_CHARS = 2000            # longer messages are pasted text, not wishes
BACKFILL = 20               # earlier unread messages looked at on one request
TIME_BUDGET_S = 4.0         # model calls for the backfill stop after this

# ---------------------------------------------------------------------------
# 1. Free filter
# ---------------------------------------------------------------------------

# On the text without diacritics; "bang" alone is left out (bảng table / bằng by).
_LASTING = (r"\balways\b|from now on|going forward|from here on|next time|every time|each time|whenever|"
            r"in (?:the )?future|by default|when i ask|"
            r"\bluon\b|lan sau|tu gio|tu nay|moi khi|moi lan|khi (?:toi|minh) hoi")
_FORMAT = (r"\btables?\b|\bcolumns?\b|\bbullets?\b|bullet points?|\bnumbered\b|\bformat|"
           r"\b(?:end|finish|start|open|begin)(?: the answer| it| each \w+)? with\b|\bsummary\b|\bquote\b|"
           r"\b(?:in|answer in) (?:english|vietnamese)\b|\b\d+ words\b|\bparagraph\b|sign-?off|subject line|"
           r"\bshow (?:the )?(?:formula|how)\b|\bformulas?\b|page numbers?|article numbers?|\bcurrency\b|"
           r"\bkeep (?:it|answers?|them)\b|\bdetailed\b|\blay (?:it|them) out\b|\bput (?:it|the|that|them)\b|"
           r"\bwrite it as\b|\bdefinition\b|\bstep[- ]by[- ]step\b|\bfix steps\b|\bsafety\b|"
           r"gach dau dong|\bcot\b|dinh dang|ket thuc bang|ket bang|mo dau bang|tom tat|trich nguyen van|"
           r"\bghi (?:ro|luon|so|don vi)|cong thuc|tra loi (?:bang|ngan)|tieng (?:viet|anh)|liet ke|"
           r"duoi \d+ chu|danh so|trinh bay|dinh nghia|vao bang|thanh bang|bang gom|bang co|"
           r"\b(?:dang|kieu) bang\b")
_TABLE_VI = re.compile(r"bảng")          # with diacritics: a table, not "bằng"
_CUES = re.compile(f"{_LASTING}|{_FORMAT}")


def may_hold_wish(text: str) -> bool:
    """False when the message surely holds no wish about how to answer."""
    t = (text or "").strip()
    if len(t) < 8 or len(t) > MAX_CHARS:
        return False
    return bool(_CUES.search(fold(t)) or _TABLE_VI.search(t.lower()))


# ---------------------------------------------------------------------------
# 2. Reading the wish
# ---------------------------------------------------------------------------

READ_SYSTEM = """You read one message a user sent to an assistant that answers questions from a team's \
documents. Decide whether it holds a way-of-working wish: an instruction about HOW answers should be given \
that could apply to other questions too. That covers the format (table and its columns, bullets, paragraph, \
email), the order (what comes first, the closing line), length, language, steps to follow, checks, how to \
show calculations, what to quote or cite.

Not a wish:
- the question itself, or what it asks about ("What is the warranty?", "Summarize the Q3 update");
- a question about the documents that only mentions tables, formats, summaries, safety or the next time \
something happens ("Which table shows revenue?", "When is the next service?", "Lần sau bảo trì khi nào?");
- a correction of a fact, name, year or code ("No, I meant 2023");
- a request only about the previous answer ("Explain the second row", "Which page was that from?");
- thanks or small talk.

Return JSON:
- wish: the wish in one short line, written in the same language as the message, without the facts of this \
one question \
(e.g. "Table with columns Metric, 2023, 2024, Change"); empty if there is none.
- lasting: true when the user says it should apply beyond this answer: always, from now on, next time, \
every time, whenever they ask such a thing, "lần sau", "từ giờ", "luôn", "mỗi khi".
- covered_by: the name of one listed skill that already makes answers follow this wish; empty if none \
does, or if the wish is only close to what a skill does."""

READ_SCHEMA = {
    "type": "object",
    "properties": {"wish": {"type": "string"}, "lasting": {"type": "boolean"}, "covered_by": {"type": "string"}},
    "required": ["wish", "lasting", "covered_by"],
    "additionalProperties": False,
}


@dataclass
class Reading:
    wish: str = ""
    lasting: bool = False
    covered_by: str = ""


def read_prompt(message: str, skills: list[tuple[str, str]]) -> str:
    listed = "\n".join(f"- {n}: {d}" for n, d in skills[:30]) or "(none)"
    return f"Skills the user has on:\n{listed}\n\nMessage:\n<message>\n{message.strip()[:MAX_CHARS]}\n</message>"


def read_reading(data, skill_names: set[str]) -> Reading:
    """A Reading from the model's JSON; ValueError when it cannot be read."""
    from app.services.skill_drafts import read_reply

    data = read_reply(data)
    if not isinstance(data.get("wish", ""), str) or not isinstance(data.get("lasting", False), bool):
        raise ValueError("bad reading")
    wish = " ".join(str(data.get("wish") or "").split())[:300]
    covered = str(data.get("covered_by") or "").strip().lstrip("/")
    return Reading(wish=wish, lasting=bool(data.get("lasting")) and bool(wish),
                   covered_by=covered if wish and covered in skill_names else "")


Reader = Callable[[str, list[tuple[str, str]]], Awaitable[Reading]]

MATCH_SYSTEM = """You decide whether wishes a user gave a document assistant about how to answer are the same \
wish. They are the same when one skill written for one would satisfy the other: the same format and method, \
in any language or wording. They differ when the columns, the closing or opening line, the number of bullets, \
the length, the language, or what is cited or quoted differ."""
_MATCH_SCHEMA = {
    "type": "object",
    "properties": {"match": {"type": "integer"}},
    "required": ["match"], "additionalProperties": False,
}

# new wish, earlier wishes -> index of the same one, or None; raises when it cannot decide
Matcher = Callable[[str, list[str]], Awaitable[int | None]]


def match_prompt(wish: str, earlier: list[str]) -> str:
    lines = "\n".join(f"{i}. {w}" for i, w in enumerate(earlier, 1))
    return (f"New wish:\n{wish}\n\nEarlier wishes:\n{lines}\n\nReply with JSON {{\"match\": n}}: n is the number "
            "of the earlier wish that is the same wish, or 0 if none is.")


async def _json_call(provider, prompt: str, system: str, schema: dict, max_tokens: int):
    from app.services.llm.types import LLMMessage

    messages = [LLMMessage(role="user", content=prompt)]
    if hasattr(provider, "acomplete_json"):
        data, _ = await provider.acomplete_json(messages, schema=schema, system_prompt=system,
                                                max_tokens=max_tokens, effort="low")
        if data is None:
            raise ValueError("no reply")
        return data
    return await provider.acomplete(messages, system_prompt=system, max_tokens=max_tokens)


def model_reader(provider) -> Reader:
    async def read(message: str, skills: list[tuple[str, str]]) -> Reading:
        data = await _json_call(provider, read_prompt(message, skills), READ_SYSTEM, READ_SCHEMA, 300)
        return read_reading(data, {n for n, _ in skills})
    return read


def model_matcher(provider) -> Matcher:
    async def match(wish: str, earlier: list[str]) -> int | None:
        data = await _json_call(provider, match_prompt(wish, earlier), MATCH_SYSTEM, _MATCH_SCHEMA, 100)
        return read_match(data, len(earlier))
    return match


# ---------------------------------------------------------------------------
# 3. Groups of the same wish, 4. the decision
# ---------------------------------------------------------------------------

@dataclass
class Earlier:
    id: int
    group_id: int
    wish: str
    emb: np.ndarray


async def choose_group(wish: str, emb: np.ndarray, pool: list[Earlier], match: Matcher) -> int | None:
    """Group of an earlier wish that is the same; None for a new group. Raises when the call fails."""
    if not pool:
        return None
    key = " ".join(re.findall(r"\w+", fold(wish)))
    for p in pool:
        if " ".join(re.findall(r"\w+", fold(p.wish))) == key:
            return p.group_id
    cos = np.stack([p.emb for p in pool]) @ emb
    seen: set[int] = set()
    cands: list[Earlier] = []
    for i in np.argsort(-cos):
        if cos[i] < CANDIDATE_COSINE or len(cands) >= MAX_CANDIDATES:
            break
        p = pool[int(i)]
        if p.group_id not in seen:
            seen.add(p.group_id)
            cands.append(p)
    if not cands:
        return None
    k = await match(wish, [p.wish for p in cands])
    return None if k is None else cands[k].group_id


@dataclass
class Facts:
    """What the decision needs to know about one examined message."""
    has_wish: bool
    lasting: bool
    covered: bool
    group_chats: int            # distinct chats in which the wish's group appears
    group_suggested: bool       # the group was already suggested (shown, dismissed or drafted)
    chat_has_suggestion: bool   # another message of this chat carries a suggestion
    near_dismissed: bool = False  # the wish is near one the user dismissed (DISMISSED_NEAR)


def decide(f: Facts) -> str | None:
    """"lasting", "repeated", or None (no suggestion)."""
    if not f.has_wish or f.covered or f.group_suggested or f.chat_has_suggestion or f.near_dismissed:
        return None
    if f.lasting:
        return "lasting"
    if f.group_chats >= 2:
        return "repeated"
    return None


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

def _cos(a: np.ndarray, b: np.ndarray) -> float:
    n = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float(a @ b) / n if n else 0.0


@dataclass
class Suggestion:
    id: int
    wish: str
    why: str            # lasting | repeated
    chats: int

    def to_json(self) -> dict:
        return {"id": self.id, "wish": self.wish, "why": self.why, "chats": self.chats}


async def _skills_on(db, user_id: int | None, workspace_id: int) -> list[tuple[str, str]]:
    from sqlalchemy import select

    from app.models.skill import Skill
    from app.services import skills as sk

    personal = (await db.execute(select(Skill).where(*sk.personal_filter(Skill, user_id), Skill.enabled.is_(True)))
                ).scalars().all()
    shared = (await db.execute(select(Skill).where(Skill.workspace_id == workspace_id, Skill.enabled.is_(True)))
              ).scalars().all()
    return [(s.name, s.description) for s in sk.merge_visible(personal, shared)]


async def examine(db, user_id: int | None, workspace_id: int, rows: list, read: Reader | None,
                  match: Matcher | None, embed=None, time_budget: float | None = TIME_BUDGET_S,
                  current: int | None = None) -> int:
    """Read the wishes of user messages (oldest first) that have no SkillWish
    yet, or whose model call failed before. Returns the number of model calls
    that failed. ``read`` None: only the free filter runs; messages that need
    the model wait. Once ``time_budget`` seconds are spent the rest wait for a
    later request, except the message ``current`` (the one being answered)."""
    from sqlalchemy import select

    from app.models.skill_wish import SkillWish

    if embed is None:
        from app.services.embedder import embed_texts as embed
    existing = {w.message_id: w for w in (await db.execute(select(SkillWish).where(
        SkillWish.message_id.in_([r.id for r in rows] or [-1])))).scalars().all()}
    skills = None
    failed = 0
    started = time.monotonic()
    for r in sorted(rows, key=lambda r: r.id):
        w = existing.get(r.id)
        if w is not None and w.state != "pending":
            continue
        if w is None:
            w = SkillWish(message_id=r.id, user_id=user_id, workspace_id=workspace_id, chat_id=r.chat_id,
                          state="skip", created_at=r.created_at)
            db.add(w)
        if not may_hold_wish(r.content or ""):
            w.state = "skip"
            continue
        out_of_time = (time_budget is not None and r.id != current
                       and time.monotonic() - started > time_budget)
        if read is None or match is None or failed or out_of_time:
            w.state = "pending"
            continue
        if skills is None:
            skills = await _skills_on(db, user_id, workspace_id)
        try:
            reading = await read(r.content, skills)
            if not reading.wish:
                w.state, w.wish = "none", None
                continue
            emb = np.asarray((await asyncio.to_thread(embed, [reading.wish]))[0], dtype=np.float32)
            pool_rows = (await db.execute(select(SkillWish).where(
                SkillWish.workspace_id == workspace_id, own(SkillWish, user_id), SkillWish.state == "wish",
                SkillWish.group_id.is_not(None), SkillWish.id != (w.id or -1)))).scalars().all()
            pool = [Earlier(p.id, p.group_id, p.wish or "", from_bytes(p.embedding)) for p in pool_rows
                    if p.embedding is not None]
            group = await choose_group(reading.wish, emb, pool, match)
        except Exception as e:     # tried again on a later request
            logger.warning("Reading a wish failed for message %s: %s", r.id, e)
            w.state = "pending"
            failed += 1
            continue
        w.state, w.wish, w.lasting, w.covered_by = "wish", reading.wish, reading.lasting, reading.covered_by or None
        w.embedding = to_bytes(emb)
        await db.flush()
        w.group_id = group if group is not None else w.id
    await db.flush()
    return failed


async def suggestion_for(db, user_id: int | None, workspace_id: int, message_id: int) -> Suggestion | None:
    """The suggestion on one examined user message, deciding it if it has not been."""
    from sqlalchemy import distinct, func, select

    from app.models.skill_wish import SkillWish

    w = (await db.execute(select(SkillWish).where(SkillWish.message_id == message_id))).scalar_one_or_none()
    if w is None or w.state != "wish":
        return None
    group_q = select(SkillWish).where(SkillWish.workspace_id == workspace_id, own(SkillWish, user_id),
                                      SkillWish.group_id == w.group_id)
    chats = await db.scalar(select(func.count(distinct(SkillWish.chat_id))).where(
        SkillWish.workspace_id == workspace_id, own(SkillWish, user_id), SkillWish.group_id == w.group_id)) or 0
    if w.suggestion == "shown":
        return Suggestion(w.id, w.wish or "", "lasting" if w.lasting else "repeated", chats)
    if w.suggestion is not None:
        return None
    group_suggested = any(g.suggestion for g in (await db.execute(group_q)).scalars().all())
    chat_has = bool(await db.scalar(select(func.count()).select_from(SkillWish).where(
        SkillWish.chat_id == w.chat_id, own(SkillWish, user_id), SkillWish.suggestion.is_not(None),
        SkillWish.id != w.id)))
    near = False
    if w.embedding is not None:
        dismissed = (await db.execute(select(SkillWish.embedding).where(
            SkillWish.workspace_id == workspace_id, own(SkillWish, user_id), SkillWish.suggestion == "dismissed",
            SkillWish.embedding.is_not(None)))).scalars().all()
        near = any(_cos(from_bytes(e), from_bytes(w.embedding)) >= DISMISSED_NEAR for e in dismissed)
    why = decide(Facts(has_wish=True, lasting=w.lasting, covered=bool(w.covered_by), group_chats=chats,
                       group_suggested=group_suggested, chat_has_suggestion=chat_has, near_dismissed=near))
    if why is None:
        return None
    w.suggestion = "shown"
    return Suggestion(w.id, w.wish or "", why, chats)


async def wish_transcript(db, user_id: int | None, workspace_id: int, wish_id: int) -> tuple[str, object]:
    """Excerpts of the chats in which the wish of a suggestion was given, for a
    draft: the question before it and the answer after it. LookupError when
    the suggestion is not the user's."""
    from sqlalchemy import select

    from app.models.chat_message import ChatMessage
    from app.models.skill_wish import SkillWish
    from app.services.skill_drafts import chat_transcript

    w = (await db.execute(select(SkillWish).where(SkillWish.id == wish_id, SkillWish.workspace_id == workspace_id,
                                                  own(SkillWish, user_id), SkillWish.state == "wish"))
         ).scalar_one_or_none()
    if w is None:
        raise LookupError(wish_id)
    group = (await db.execute(select(SkillWish).where(
        SkillWish.workspace_id == workspace_id, own(SkillWish, user_id), SkillWish.group_id == w.group_id,
        SkillWish.state == "wish").order_by(SkillWish.message_id.desc()))).scalars().all()
    parts, seen_chats = [], []
    for g in group:
        if g.chat_id in seen_chats or len(seen_chats) >= 3:
            continue
        seen_chats.append(g.chat_id)
        before = (await db.execute(select(ChatMessage.role, ChatMessage.content).where(
            ChatMessage.chat_id == g.chat_id, ChatMessage.id <= g.message_id).order_by(
            ChatMessage.id.desc()).limit(3))).all()
        after = (await db.execute(select(ChatMessage.role, ChatMessage.content).where(
            ChatMessage.chat_id == g.chat_id, ChatMessage.id > g.message_id).order_by(ChatMessage.id).limit(1))).all()
        parts.append(chat_transcript([(r.role, r.content) for r in list(reversed(before)) + list(after)]))
    if len(parts) == 1:
        return parts[0], w
    return "\n\n".join(f"--- Chat {i} ---\n{p}" for i, p in enumerate(reversed(parts), 1)), w


async def unread(db, user_id: int | None, workspace_id: int, upto_id: int, limit: int = BACKFILL) -> list:
    """The user's messages in this workspace up to ``upto_id`` that are not
    read yet (or wait for the model), newest ``limit``; the message itself first."""
    from sqlalchemy import select

    from app.models.chat_message import ChatMessage
    from app.models.skill_wish import SkillWish

    done = select(SkillWish.message_id).where(SkillWish.workspace_id == workspace_id, SkillWish.state != "pending")
    return (await db.execute(select(ChatMessage).where(
        ChatMessage.workspace_id == workspace_id, ChatMessage.role == "user", own(ChatMessage, user_id),
        ChatMessage.id <= upto_id, ChatMessage.id.not_in(done)).order_by(ChatMessage.id.desc()).limit(limit)
    )).scalars().all()


async def set_state(db, user_id: int | None, workspace_id: int, wish_id: int, value: str) -> None:
    """Mark a suggestion dismissed or drafted. LookupError when it is not the user's."""
    from sqlalchemy import select

    from app.models.skill_wish import SkillWish

    w = (await db.execute(select(SkillWish).where(SkillWish.id == wish_id, SkillWish.workspace_id == workspace_id,
                                                  own(SkillWish, user_id), SkillWish.state == "wish"))
         ).scalar_one_or_none()
    if w is None:
        raise LookupError(wish_id)
    w.suggestion = value
