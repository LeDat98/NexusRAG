"""
Prompt library (F2): saved prompts, and the questions a user asks most often.

Frequent questions are counted by meaning, not by exact text: "What was
Helios revenue in 2024?" and "Helios Robotics 2024 revenue?" are one
question. Two questions are the same when an answer to one fully answers the
other: same subject, same attribute, same period, same kind of answer.

Each question a user asks is logged once (``QuestionLog``) and put in a group
when it is logged:

1. Same normalised text as a logged question (case, diacritics, punctuation
   and spacing ignored): same group. Free, and most repeats are this.
2. Otherwise the nearest logged questions by bge-m3 cosine (on the text, and
   on the text without diacritics so "nghi phep nam" meets "nghỉ phép năm")
   are candidates from ``CANDIDATE_COSINE`` up.
3. Free checks drop candidates that cannot be the same question: different
   numbers, years or codes ("revenue 2023" / "revenue 2024", "E-2107" /
   "E-3301"), or a different kind of question (why / who / when / where /
   how to).
4. One short model call reads the new question and the remaining candidates
   (at most ``MAX_CANDIDATES``) and names the one that asks the same thing,
   or none. Embeddings cannot do this step: "operating margin 2024" and
   "gross margin 2024" have cosine 0.97, and the bge reranker scores them as
   1.000 (it measures relevance, not sameness). See
   ``python -m evalkit question-groups`` for the measurements.

When the model call fails the question stays ungrouped and is tried again on
the next read; it is never put in a group by guess.

Everything is private to one user and one workspace; deleting a chat deletes
its questions (foreign key cascade).
"""
from __future__ import annotations

import json
import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from typing import Awaitable, Callable, Sequence

import numpy as np

logger = logging.getLogger(__name__)

# Chosen on the golden question groups (dev split); see module docstring.
CANDIDATE_COSINE = 0.70
# Only the nearest few groups are checked with the cross-encoder.
MAX_CANDIDATES = 3
# A question counts as "frequent" once it has been asked this many times.
MIN_COUNT = 2
TOP_N = 10
# Questions outside these lengths are not counted (greetings, pasted text).
MIN_CHARS, MAX_CHARS = 8, 600
MAX_PROMPT_CHARS = 4000


def fold(text: str) -> str:
    """Lower case without diacritics: "Nghỉ phép" -> "nghi phep"."""
    s = unicodedata.normalize("NFD", text.lower()).replace("đ", "d")
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def norm_key(text: str) -> str:
    """Text with case, diacritics, punctuation and spacing removed."""
    return " ".join(re.findall(r"\w+", fold(text)))[:500]


def countable(text: str) -> bool:
    t = text.strip()
    return MIN_CHARS <= len(t) <= MAX_CHARS and len(re.findall(r"\w+", t)) >= 2


def anchor_set(text: str) -> frozenset:
    """Numbers, years and codes in a question: "E-2107", 2024, 36.2."""
    from app.services import suggestions as sg

    nums, words = sg.anchors(text)
    return frozenset({round(n, 6) for n in nums} | {w.lower() for w in words if any(c.isdigit() for c in w)})


def to_bytes(vec: Sequence[float]) -> bytes:
    return np.asarray(vec, dtype=np.float32).tobytes()


def from_bytes(raw: bytes) -> np.ndarray:
    return np.frombuffer(raw, dtype=np.float32)


@dataclass
class Logged:
    """A logged question that can be compared with a new one."""
    id: int
    cluster_id: int
    text: str
    key: str
    emb: np.ndarray
    emb_folded: np.ndarray


_KINDS = (("reason", r"\bwhy\b|what caused|\breason|vi sao|tai sao|ly do|nguyen nhan"),
          ("person", r"\bwho\b|\bai\b"),
          ("time", r"\bwhen\b|what (?:year|month|date)|which (?:year|month)|khi nao|bao gio|nam nao|thang nao|ngay nao"),
          ("place", r"\bwhere\b|o dau"),
          ("howto", r"how (?:do|can|should) (?:i|we|you)\b|how to\b|\bsteps? to\b|lam sao|lam the nao|cach nao|cac buoc"))


def question_kind(text: str) -> str | None:
    """The kind of answer a question asks for, when its wording says so."""
    f = fold(text)
    return next((name for name, rx in _KINDS if re.search(rx, f)), None)


def kinds_conflict(a: str | None, b: str | None) -> bool:
    """A why / how-to question is never the same as one of another kind;
    who / when / where differ from each other but not from an unmarked
    question ("Helios founders" = "Who founded Helios?")."""
    if a == b:
        return False
    if "reason" in (a, b) or "howto" in (a, b):
        return True
    return a is not None and b is not None


def anchors_conflict(a: frozenset, b: frozenset) -> bool:
    """Each question names a number or code the other does not: "revenue
    2023" vs "revenue 2024". One naming more than the other is no conflict
    ("E-3301 fix" vs "E-3301 fix on the Atlas-7")."""
    return bool(a - b) and bool(b - a)


# new question, candidate texts -> index of the same question, or None.
# Raises when it cannot decide (the question is tried again later).
Verifier = Callable[[str, list[str]], Awaitable[int | None]]

_VERIFY_SYSTEM = (
    "You decide whether questions that users asked a document assistant ask for the same thing. "
    "Two questions are the same when an answer to one fully answers the other: same subject, same "
    "attribute or metric, same period, same kind of answer. Wording, language (English, Vietnamese, "
    "...), spelling, missing diacritics and how short the question is may differ. They are different "
    "when one asks about another metric (revenue, profit, operating or gross margin, dividend...), "
    "another year, another company, product or code, or wants another kind of answer (what an error "
    "means vs how to fix it; how often vs how to; a value vs the reason for it).")
_VERIFY_SCHEMA = {
    "type": "object",
    "properties": {"match": {"type": "integer"}},
    "required": ["match"], "additionalProperties": False,
}


def verify_prompt(question: str, candidates: list[str]) -> str:
    lines = "\n".join(f"{i}. {c}" for i, c in enumerate(candidates, 1))
    return (f"New question:\n{question}\n\nEarlier questions:\n{lines}\n\n"
            "Reply with JSON {\"match\": n}: n is the number of the earlier question that asks the "
            "same thing as the new question, or 0 if none does.")


def read_match(data, n: int) -> int | None:
    """0-based index from a reply; None for "none"; ValueError if unreadable."""
    if not isinstance(data, dict):
        text = data if isinstance(data, str) else getattr(data, "content", "") or ""
        m = re.search(r"\{.*\}", text, re.DOTALL)
        if not m:
            raise ValueError("no JSON in reply")
        data = json.loads(m.group(0))
    k = data.get("match")
    if isinstance(k, bool) or not isinstance(k, int) or not 0 <= k <= n:
        raise ValueError(f"bad match {k!r}")
    return None if k == 0 else k - 1


def model_verifier(provider) -> Verifier:
    from app.services.llm.types import LLMMessage

    async def verify(question: str, candidates: list[str]) -> int | None:
        messages = [LLMMessage(role="user", content=verify_prompt(question, candidates))]
        if hasattr(provider, "acomplete_json"):
            data, _ = await provider.acomplete_json(messages, schema=_VERIFY_SCHEMA, system_prompt=_VERIFY_SYSTEM,
                                                    max_tokens=200, effort="low")
            if data is None:
                raise ValueError("no reply")
        else:
            data = await provider.acomplete(messages, system_prompt=_VERIFY_SYSTEM, max_tokens=200)
        return read_match(data, len(candidates))
    return verify


@dataclass
class Decision:
    cluster_id: int | None   # None: a new group
    how: str                 # "exact", "model", "none" (no candidate), "rejected" (model said none)
    candidates: int = 0


async def choose_group(text: str, emb: np.ndarray, emb_folded: np.ndarray, pool: list[Logged],
                       verify: Verifier) -> Decision:
    """The group a new question belongs to. Raises when the model call fails."""
    if not pool:
        return Decision(None, "none")
    key = norm_key(text)
    for p in pool:
        if p.key == key:
            return Decision(p.cluster_id, "exact")
    E = np.stack([p.emb for p in pool])
    F = np.stack([p.emb_folded for p in pool])
    cos = np.maximum(E @ emb, F @ emb_folded)
    mine, kind = anchor_set(text), question_kind(text)
    seen: set[int] = set()
    cands: list[Logged] = []                      # nearest member of each group
    for i in np.argsort(-cos):
        if cos[i] < CANDIDATE_COSINE or len(cands) >= MAX_CANDIDATES:
            break
        p = pool[int(i)]
        if p.cluster_id in seen:
            continue
        seen.add(p.cluster_id)
        if anchors_conflict(mine, anchor_set(p.text)) or kinds_conflict(kind, question_kind(p.text)):
            continue
        cands.append(p)
    if not cands:
        return Decision(None, "none")
    k = await verify(text, [p.text for p in cands])
    if k is None:
        return Decision(None, "rejected", len(cands))
    return Decision(cands[k].cluster_id, "model", len(cands))


@dataclass
class Frequent:
    cluster_id: int
    text: str          # the phrasing used most often (latest on a tie)
    count: int
    last_asked: datetime
    variants: int      # distinct phrasings in the group


def top_groups(rows: Sequence[tuple[int, str, datetime]], limit: int = TOP_N,
               min_count: int = MIN_COUNT) -> list[Frequent]:
    """Most asked groups from (cluster_id, text, created_at) rows."""
    groups: dict[int, list[tuple[str, datetime]]] = {}
    for cid, text, at in rows:
        groups.setdefault(cid, []).append((text, at))
    out: list[Frequent] = []
    for cid, items in groups.items():
        if len(items) < min_count:
            continue
        by_key: dict[str, list[tuple[str, datetime]]] = {}
        for text, at in items:
            by_key.setdefault(norm_key(text), []).append((text, at))
        # most used phrasing; on a tie the one used last; show its latest spelling
        phr = max(by_key.values(), key=lambda v: (len(v), max(a for _, a in v)))
        text = max(phr, key=lambda x: x[1])[0]
        out.append(Frequent(cid, text.strip(), len(items), max(a for _, a in items), len(by_key)))
    out.sort(key=lambda f: (-f.count, -f.last_asked.timestamp()))
    return out[:limit]


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

# Questions logged per read; an older history is caught up over a few reads.
LOG_BATCH = 200
# Model calls on one read stop after this many seconds; the rest wait for
# the next read, so a first visit with a long history is not held up.
GROUP_TIME_BUDGET_S = 3.0


def own(model, user_id: int | None):
    """Rows of one user (the local single-user principal has no user id)."""
    return model.user_id.is_(None) if user_id is None else model.user_id == user_id


@dataclass
class LogResult:
    logged: int = 0
    grouped_by_model: int = 0
    pending: int = 0          # countable questions not grouped yet (model call failed or skipped)
    failed: bool = False


async def log_questions(db, user_id: int | None, workspace_id: int, verify: Verifier | None,
                        limit: int = LOG_BATCH, time_budget: float | None = GROUP_TIME_BUDGET_S) -> LogResult:
    """Log the user's questions in this workspace that are not logged yet,
    and group the ones still waiting. ``verify`` None: no model call (the
    questions that need one stay waiting). Once ``time_budget`` seconds of
    model calls are spent, the rest wait for a later read (exact repeats
    are still grouped, they need no call)."""
    import asyncio
    import time

    from sqlalchemy import select

    from app.models.chat_message import ChatMessage
    from app.models.prompt_library import QuestionLog
    from app.services.embedder import embed_texts

    res = LogResult()
    logged_ids = select(QuestionLog.message_id).where(QuestionLog.workspace_id == workspace_id)
    new = (await db.execute(select(ChatMessage.id, ChatMessage.content, ChatMessage.created_at).where(
        ChatMessage.workspace_id == workspace_id, ChatMessage.role == "user", own(ChatMessage, user_id),
        ChatMessage.id.not_in(logged_ids)).order_by(ChatMessage.id).limit(limit))).all()
    if new:
        texts = [r.content or "" for r in new]
        keep = [i for i, t in enumerate(texts) if countable(t)]
        embs = await asyncio.to_thread(embed_texts, [texts[i] for i in keep]) if keep else []
        folded = await asyncio.to_thread(embed_texts, [fold(texts[i]) for i in keep]) if keep else []
        vec = {i: (to_bytes(e), to_bytes(f)) for i, e, f in zip(keep, embs, folded)}
        for i, r in enumerate(new):
            e = vec.get(i)
            db.add(QuestionLog(message_id=r.id, user_id=user_id, workspace_id=workspace_id,
                               text=texts[i][:MAX_CHARS * 2], norm_key=norm_key(texts[i]),
                               embedding=e[0] if e else None, embedding_folded=e[1] if e else None,
                               created_at=r.created_at or datetime.utcnow()))
        await db.flush()
        res.logged = len(new)

    rows = (await db.execute(select(QuestionLog).where(
        QuestionLog.workspace_id == workspace_id, own(QuestionLog, user_id),
        QuestionLog.embedding.is_not(None)).order_by(QuestionLog.id))).scalars().all()
    pool = [Logged(r.id, r.cluster_id, r.text, r.norm_key, from_bytes(r.embedding), from_bytes(r.embedding_folded))
            for r in rows if r.cluster_id is not None]
    started = time.monotonic()
    for r in rows:
        if r.cluster_id is not None:
            continue
        emb, embf = from_bytes(r.embedding), from_bytes(r.embedding_folded)
        out_of_time = time_budget is not None and time.monotonic() - started > time_budget
        if res.failed or verify is None or out_of_time:
            # only the free steps: an exact repeat, or no candidate at all
            async def no_model(q, c):
                raise LookupError("model call skipped")
            v = no_model
        else:
            v = verify
        try:
            d = await choose_group(r.text, emb, embf, pool, v)
        except LookupError:
            res.pending += 1
            continue
        except Exception as e:   # the model call failed: try again on a later read
            logger.warning("Grouping question %s failed: %s", r.id, e)
            res.failed = True
            res.pending += 1
            continue
        r.cluster_id = d.cluster_id if d.cluster_id is not None else r.id
        res.grouped_by_model += d.how in ("model", "rejected")
        pool.append(Logged(r.id, r.cluster_id, r.text, r.norm_key, emb, embf))
    await db.commit()
    return res


async def frequent(db, user_id: int | None, workspace_id: int, limit: int = TOP_N) -> list[Frequent]:
    from sqlalchemy import select

    from app.models.prompt_library import QuestionLog

    rows = (await db.execute(select(QuestionLog.cluster_id, QuestionLog.text, QuestionLog.created_at).where(
        QuestionLog.workspace_id == workspace_id, own(QuestionLog, user_id),
        QuestionLog.cluster_id.is_not(None), QuestionLog.excluded.is_(False)))).all()
    return top_groups([(r.cluster_id, r.text, r.created_at) for r in rows], limit=limit)


async def forget(db, user_id: int | None, workspace_id: int, cluster_id: int) -> int:
    """Remove a group from the frequent questions: its questions so far stop
    counting (asked again later, it is counted afresh)."""
    from sqlalchemy import update

    from app.models.prompt_library import QuestionLog

    res = await db.execute(update(QuestionLog).where(
        QuestionLog.workspace_id == workspace_id, own(QuestionLog, user_id),
        QuestionLog.cluster_id == cluster_id, QuestionLog.excluded.is_(False)).values(excluded=True))
    await db.commit()
    return res.rowcount or 0
