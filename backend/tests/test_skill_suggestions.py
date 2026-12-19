"""
Proactive skill suggestions (08 F3.5): the free filter, reading a wish,
grouping the same wish, the decision, and the API with its privacy, budget,
failure and "Not now" rules; drafts made from a suggestion.

Every rule has a test that fails when the rule is removed (see the mutation
list in docs/design/08_FEATURES.md F3.5).
"""
from __future__ import annotations

import asyncio
import json
import re
import uuid
from pathlib import Path

import numpy as np
import pytest
from sqlalchemy import func, select

from conftest import FakeProvider
from test_multi_user import BOB, _workspace, env  # noqa: F401  (fixture)

from app.core.config import settings
from app.services import skill_suggestions as ss
from app.services.llm.types import LLMUsage
from app.services.llm.usage import record_usage

GOLDEN = Path(__file__).resolve().parent.parent / "eval" / "golden" / "skill_wishes.json"


# ---------------------------------------------------------------------------
# 1. The free filter
# ---------------------------------------------------------------------------

def _golden():
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


def test_filter_keeps_every_golden_wish():
    missed = [m["text"] for m in _golden()["messages"] if m["wish"] and not ss.may_hold_wish(m["text"])]
    assert missed == []


def test_filter_drops_ordinary_questions_corrections_and_small_talk():
    msgs = _golden()["messages"]
    passed = {k: [m["text"] for m in msgs if m["kind"] == k and ss.may_hold_wish(m["text"])]
              for k in ("plain", "correction", "chitchat")}
    # the one plain question that passes names a summary; the model then says "no wish"
    assert passed["plain"] == ["Tóm tắt báo cáo thường niên 2024."]
    assert passed["correction"] == [] and passed["chitchat"] == []
    plain = sum(m["kind"] == "plain" for m in msgs)
    assert plain >= 30


@pytest.mark.parametrize("text, expected", [
    ("Always use a table", True),
    ("From now on put the source page first.", True),
    ("lan sau luon ghi so dieu", True),                 # Vietnamese without diacritics
    ("Lần sau luôn ghi số Điều", True),
    ("Cho tôi bảng lương tháng 3", True),               # bảng: a table
    ("Tôi đi làm bằng xe buýt mỗi sáng", False),        # bằng: "by", not a table
    ("What is the warranty period?", False),
    ("Who founded Helios Robotics?", False),
    ("Thanks a lot!", False),
    ("table", False),                                   # too short to be a wish
    ("   always   ", False),                            # stripped: too short
    ("", False),
    (None, False),
])
def test_filter_cases(text, expected):
    assert ss.may_hold_wish(text) is expected


def test_filter_skips_pasted_text():
    body = "Always answer in a table. " + "x" * ss.MAX_CHARS
    assert not ss.may_hold_wish(body)
    edge = ("Always answer in a table." + " " * ss.MAX_CHARS)[:ss.MAX_CHARS - 1] + "."
    assert ss.may_hold_wish(edge)


# ---------------------------------------------------------------------------
# 2. Reading the wish
# ---------------------------------------------------------------------------

def test_read_prompt_lists_the_skills_and_the_message():
    p = ss.read_prompt("  Always use a table  ", [("yoy", "Compares years."), ("mail", "Drafts emails.")])
    assert "- yoy: Compares years.\n- mail: Drafts emails." in p
    assert p.endswith("<message>\nAlways use a table\n</message>")
    assert "(none)" in ss.read_prompt("x", [])
    many = ss.read_prompt("x", [(f"s{i}", "d") for i in range(40)])
    assert "- s29: d" in many and "- s30:" not in many
    assert ss.read_prompt("§" * 5000, []).count("§") == ss.MAX_CHARS


def test_read_prompt_keeps_the_wish_in_the_language_of_the_message():
    # live run: "Summarize the Q3 board update in three bullets." came back as "Resumen en tres viñetas"
    assert "written in the same language as the message" in ss.READ_SYSTEM


def test_read_reading():
    names = {"yoy-comparison"}
    r = ss.read_reading({"wish": "  Table   with a\nChange column ", "lasting": True, "covered_by": ""}, names)
    assert (r.wish, r.lasting, r.covered_by) == ("Table with a Change column", True, "")
    r = ss.read_reading('Sure:\n```json\n{"wish": "x", "lasting": false, "covered_by": "/yoy-comparison"}\n```',
                        names)
    assert (r.wish, r.lasting, r.covered_by) == ("x", False, "yoy-comparison")   # a leading "/" is dropped
    # a skill the user does not have is not trusted
    assert ss.read_reading({"wish": "x", "lasting": False, "covered_by": "made-up"}, names).covered_by == ""
    # no wish: neither lasting nor covered
    r = ss.read_reading({"wish": "", "lasting": True, "covered_by": "yoy-comparison"}, names)
    assert (r.wish, r.lasting, r.covered_by) == ("", False, "")
    assert len(ss.read_reading({"wish": "w" * 900, "lasting": False, "covered_by": ""}, names).wish) == 300
    # missing fields read as empty
    assert ss.read_reading({}, names) == ss.Reading()


@pytest.mark.parametrize("bad", [
    {"wish": 3, "lasting": False, "covered_by": ""},
    {"wish": "x", "lasting": "yes", "covered_by": ""},
    "no json at all",
])
def test_read_reading_refuses_what_it_cannot_read(bad):
    with pytest.raises(ValueError):
        ss.read_reading(bad, set())


def test_match_prompt_numbers_the_earlier_wishes_from_one():
    p = ss.match_prompt("Table with Change", ["Bullets", "Table with Source"])
    assert "New wish:\nTable with Change" in p and "1. Bullets\n2. Table with Source" in p
    assert '{"match": n}' in p and "0 if none" in p


class JsonModel(FakeProvider):
    def __init__(self, reply):
        super().__init__()
        self.reply = reply
        self.calls_json: list[dict] = []

    async def acomplete_json(self, messages, *, schema, system_prompt=None, **kw):
        self.calls_json.append({"prompt": messages[-1].content, "schema": schema, "system": system_prompt, **kw})
        return self.reply, None


async def test_model_reader_and_matcher_send_their_own_prompt_and_schema():
    m = JsonModel({"wish": "Tables", "lasting": True, "covered_by": "t"})
    r = await ss.model_reader(m)("Always tables", [("t", "Tables.")])
    assert r == ss.Reading("Tables", True, "t")
    c = m.calls_json[0]
    assert c["system"] == ss.READ_SYSTEM and c["schema"] is ss.READ_SCHEMA and c["effort"] == "low"
    m = JsonModel({"match": 2})
    assert await ss.model_matcher(m)("a", ["b", "c"]) == 1
    assert m.calls_json[0]["system"] == ss.MATCH_SYSTEM
    with pytest.raises(ValueError):                 # out of range
        await ss.model_matcher(JsonModel({"match": 3}))("a", ["b", "c"])
    with pytest.raises(ValueError):                 # no reply is not "no wish"
        await ss.model_reader(JsonModel(None))("Always tables", [])


async def test_model_reader_falls_back_to_text_replies():
    class TextOnly(FakeProvider):
        async def acomplete(self, messages, **kw):
            return 'Here: {"wish": "Bullets", "lasting": false, "covered_by": ""}'

    assert (await ss.model_reader(TextOnly())("Use bullets", [])).wish == "Bullets"


# ---------------------------------------------------------------------------
# 3. Groups of the same wish
# ---------------------------------------------------------------------------

def _vec(*weights: float, dim: int = 8) -> np.ndarray:
    v = np.zeros(dim, dtype=np.float32)
    v[:len(weights)] = weights
    return v / np.linalg.norm(v)


def _cos(c: float) -> np.ndarray:
    """A unit vector at cosine ``c`` from axis 0."""
    return _vec(c, (1 - c * c) ** 0.5)


class Match:
    def __init__(self, answer=None, error=None):
        self.answer, self.error, self.calls = answer, error, []

    async def __call__(self, wish, earlier):
        self.calls.append((wish, list(earlier)))
        if self.error:
            raise self.error
        return self.answer


async def test_choose_group_with_no_earlier_wish_makes_a_new_group():
    m = Match(0)
    assert await ss.choose_group("x", _vec(1), [], m) is None and m.calls == []


async def test_choose_group_takes_the_same_words_without_a_call():
    m = Match(None)
    pool = [ss.Earlier(1, 7, "Bảng có cột Thay đổi!", _vec(0, 1))]
    assert await ss.choose_group("bang co cot thay doi", _vec(1), pool, m) == 7
    assert m.calls == []


async def test_choose_group_asks_only_about_near_wishes_one_per_group_at_most_three():
    pool = [
        ss.Earlier(1, 10, "near a", _cos(0.95)),
        ss.Earlier(2, 10, "near a again", _cos(0.94)),     # same group: not asked twice
        ss.Earlier(3, 20, "near b", _cos(0.90)),
        ss.Earlier(4, 30, "near c", _cos(0.80)),
        ss.Earlier(5, 40, "near d", _cos(0.70)),            # a fourth group: left out
        ss.Earlier(6, 50, "far", _cos(0.30)),
    ]
    m = Match(1)
    assert await ss.choose_group("new", _vec(1), pool, m) == 20      # index 1 -> the second candidate
    assert m.calls == [("new", ["near a", "near b", "near c"])]
    m = Match(None)
    assert await ss.choose_group("new", _vec(1), pool, m) is None


async def test_choose_group_below_the_threshold_makes_a_new_group_without_a_call():
    pool = [ss.Earlier(1, 10, "far", _cos(ss.CANDIDATE_COSINE - 0.02))]
    m = Match(0)
    assert await ss.choose_group("new", _vec(1), pool, m) is None and m.calls == []
    pool = [ss.Earlier(1, 10, "just near", _cos(ss.CANDIDATE_COSINE + 0.02))]
    assert await ss.choose_group("new", _vec(1), pool, Match(0)) == 10


async def test_choose_group_lets_a_failed_call_through():
    pool = [ss.Earlier(1, 10, "near", _cos(0.9))]
    with pytest.raises(RuntimeError):
        await ss.choose_group("new", _vec(1), pool, Match(error=RuntimeError("down")))


# ---------------------------------------------------------------------------
# 4. The decision
# ---------------------------------------------------------------------------

F = ss.Facts


@pytest.mark.parametrize("facts, why", [
    (F(True, True, False, 1, False, False), "lasting"),
    (F(True, False, False, 2, False, False), "repeated"),
    (F(True, True, False, 3, False, False), "lasting"),
    (F(True, False, False, 1, False, False), None),       # said once, not meant to last
    (F(False, True, False, 5, False, False), None),       # no wish
    (F(True, True, True, 1, False, False), None),         # a skill already does it
    (F(True, False, True, 4, False, False), None),
    (F(True, True, False, 1, True, False), None),         # already suggested ("Not now" is final)
    (F(True, False, False, 3, True, False), None),
    (F(True, True, False, 1, False, True), None),         # one suggestion per chat
    (F(True, True, False, 1, False, False, True), None),  # near a dismissed wish
    (F(True, False, False, 2, False, False, True), None),
])
def test_decide(facts, why):
    assert ss.decide(facts) == why


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------

# wish text -> axis; wishes on one axis are the same wish, SIBLING is near but different
AXIS = {"Table with columns Metric, 2023, 2024, Change": 0, "Bảng có cột Chỉ số, 2023, 2024, Thay đổi": 0,
        "Start each point with the article number": 1, "End with a one-line takeaway": 2,
        "Table with columns Metric, 2023, 2024, Source": 3, "Answer in English": 4}
SIBLING = (0, 3)

LASTING_TABLE = "From now on compare years in a table with a Change column."
TABLE_ONCE = "Put it in a table with columns Metric, 2023, 2024 and Change."
TABLE_VI = "Trình bày thành bảng có cột Chỉ số, 2023, 2024, Thay đổi."
TABLE_SOURCE = "Put it in a table with a Source column instead."
LASTING_SOURCE = "From now on use a table with a Source column."
ARTICLES = "Always start each point with the article number."
TAKEAWAY = "Always end with a one-line takeaway."
NO_WISH = "Which table shows revenue?"
PLAIN = "What was Helios revenue in 2024?"

READINGS = {
    LASTING_TABLE: {"wish": "Table with columns Metric, 2023, 2024, Change", "lasting": True, "covered_by": ""},
    TABLE_ONCE: {"wish": "Table with columns Metric, 2023, 2024, Change", "lasting": False, "covered_by": ""},
    TABLE_VI: {"wish": "Bảng có cột Chỉ số, 2023, 2024, Thay đổi", "lasting": False, "covered_by": ""},
    TABLE_SOURCE: {"wish": "Table with columns Metric, 2023, 2024, Source", "lasting": False, "covered_by": ""},
    LASTING_SOURCE: {"wish": "Table with columns Metric, 2023, 2024, Source", "lasting": True, "covered_by": ""},
    ARTICLES: {"wish": "Start each point with the article number", "lasting": True, "covered_by": ""},
    TAKEAWAY: {"wish": "End with a one-line takeaway", "lasting": True, "covered_by": ""},
}


class WishModel(FakeProvider):
    """Reads wishes from READINGS and matches them by AXIS; can fail on demand.
    ``covered`` names a skill that does a wish when the user has it on."""

    def __init__(self, fail_reads: int = 0, fail_matches: int = 0, covered: dict | None = None):
        super().__init__()
        self.fail_reads, self.fail_matches = fail_reads, fail_matches
        self.covered = covered or {}
        self.reads: list[str] = []
        self.read_prompts: list[str] = []
        self.matches: list[tuple[str, list[str]]] = []

    async def acomplete_json(self, messages, *, schema, system_prompt=None, **kw):
        prompt = messages[-1].content
        record_usage(LLMUsage(model="fake", input_tokens=100, output_tokens=10, cost_usd=0.001))
        if system_prompt == ss.READ_SYSTEM:
            assert schema is ss.READ_SCHEMA
            msg = prompt.split("<message>\n", 1)[1].rsplit("\n</message>", 1)[0]
            self.reads.append(msg)
            self.read_prompts.append(prompt)
            if self.fail_reads:
                self.fail_reads -= 1
                raise RuntimeError("provider down")
            out = dict(READINGS.get(msg, {"wish": "", "lasting": False, "covered_by": ""}))
            skill = self.covered.get(out["wish"])
            if skill and f"- {skill}:" in prompt:
                out["covered_by"] = skill
            return out, None
        assert system_prompt == ss.MATCH_SYSTEM
        new = prompt.split("New wish:\n", 1)[1].split("\n", 1)[0]
        earlier = re.findall(r"^\d+\. (.*)$", prompt.split("Earlier wishes:\n", 1)[1], re.M)
        self.matches.append((new, earlier))
        if self.fail_matches:
            self.fail_matches -= 1
            raise RuntimeError("provider down")
        k = next((i for i, e in enumerate(earlier, 1) if AXIS.get(e) == AXIS.get(new)), 0)
        return {"match": k}, None


@pytest.fixture
def wish_embed(monkeypatch):
    import app.services.embedder as embedder

    calls = []

    def embed_texts(texts):
        calls.append(list(texts))
        out = []
        for t in texts:
            axis = AXIS.get(t, 6)
            v = np.zeros(8, dtype=np.float32)
            v[axis] = 1.0
            if axis in SIBLING:                     # the two table wishes are near each other (cos 0.8)
                v[7] = 2.0
            out.append((v / np.linalg.norm(v)).tolist())
        return out

    monkeypatch.setattr(embedder, "embed_texts", embed_texts)
    return calls


def url(ws, tail=""):
    return f"/api/v1/workspaces/{ws}/skills{tail}"


async def _new_chat(env, ws, who) -> int:
    from app.models.chat import Chat

    async with env.sf() as db:
        chat = Chat(workspace_id=ws, user_id=env.users[who], title="c")
        db.add(chat)
        await db.commit()
        return chat.id


async def _turn(env, ws, who, chat_id, question, answer="Here it is.") -> str:
    """One question and its answer; returns the answer's message id."""
    from app.models.chat_message import ChatMessage

    mid = f"a-{uuid.uuid4().hex[:10]}"
    async with env.sf() as db:
        db.add(ChatMessage(workspace_id=ws, chat_id=chat_id, message_id=f"q-{mid}", role="user",
                           content=question, user_id=env.users[who]))
        await db.flush()
        db.add(ChatMessage(workspace_id=ws, chat_id=chat_id, message_id=mid, role="assistant",
                           content=answer, user_id=env.users[who]))
        await db.commit()
    return mid


async def _suggest(env, ws, who, mid, code=200):
    r = await env.client.get(url(ws, "/suggestion"), params={"message_id": mid}, headers=env.h(who))
    assert r.status_code == code, r.text
    return r.json().get("suggestion") if code == 200 else r.json()


async def _ask(env, ws, who, chat_id, question):
    return await _suggest(env, ws, who, await _turn(env, ws, who, chat_id, question))


async def _wishes(env, **where):
    from app.models.skill_wish import SkillWish

    async with env.sf() as db:
        q = select(SkillWish).order_by(SkillWish.id)
        for k, v in where.items():
            q = q.where(getattr(SkillWish, k) == v)
        return (await db.execute(q)).scalars().all()


async def _usage_kinds(env, ws):
    from app.models.auth import UsageRecord

    async with env.sf() as db:
        return (await db.execute(select(UsageRecord.kind).where(UsageRecord.workspace_id == ws))).scalars().all()


async def test_a_lasting_wish_is_suggested_in_the_same_chat_once(env, wish_embed, use_provider):
    m = use_provider(WishModel())
    ws = await _workspace(env, "alice", "lasting")
    chat = await _new_chat(env, ws, "alice")
    mid = await _turn(env, ws, "alice", chat, LASTING_TABLE)
    s = await _suggest(env, ws, "alice", mid)
    assert s["wish"] == "Table with columns Metric, 2023, 2024, Change"
    assert (s["why"], s["chats"]) == ("lasting", 1) and isinstance(s["id"], int)
    assert m.reads == [LASTING_TABLE] and m.matches == []
    # asked again (the page was reloaded): the same card, no new model call
    assert await _suggest(env, ws, "alice", mid) == s
    assert len(m.reads) == 1
    (w,) = await _wishes(env)
    assert (w.state, w.lasting, w.suggestion, w.group_id) == ("wish", True, "shown", w.id)
    assert await _usage_kinds(env, ws) == ["skill_suggest"]


async def test_an_ordinary_question_costs_nothing(env, wish_embed, use_provider, monkeypatch):
    import app.services.llm as llm_pkg

    m = use_provider(WishModel())

    def no_provider(*a, **k):
        raise AssertionError("no provider (nor budget check) for a message without cue words")
    monkeypatch.setattr(llm_pkg, "get_chat_provider", no_provider)
    ws = await _workspace(env, "alice", "plain")
    chat = await _new_chat(env, ws, "alice")
    assert await _ask(env, ws, "alice", chat, PLAIN) is None
    assert m.reads == [] and wish_embed == []
    assert [w.state for w in await _wishes(env)] == ["skip"]
    assert await _usage_kinds(env, ws) == []


async def test_a_message_with_cue_words_but_no_wish_is_read_once(env, wish_embed, use_provider):
    m = use_provider(WishModel())
    ws = await _workspace(env, "alice", "nowish")
    chat = await _new_chat(env, ws, "alice")
    mid = await _turn(env, ws, "alice", chat, NO_WISH)
    assert await _suggest(env, ws, "alice", mid) is None
    assert await _suggest(env, ws, "alice", mid) is None
    assert m.reads == [NO_WISH] and wish_embed == []
    assert [(w.state, w.wish) for w in await _wishes(env)] == [("none", None)]


async def test_a_wish_given_once_is_not_suggested_but_its_repeat_in_another_chat_is(env, wish_embed, use_provider):
    m = use_provider(WishModel())
    ws = await _workspace(env, "alice", "repeat")
    c1, c2 = await _new_chat(env, ws, "alice"), await _new_chat(env, ws, "alice")
    assert await _ask(env, ws, "alice", c1, TABLE_ONCE) is None
    # said again in the same chat: still one chat
    assert await _ask(env, ws, "alice", c1, TABLE_ONCE + " ") is None
    # in another chat, in Vietnamese: the same wish (cosine finds it, the model confirms)
    s = await _ask(env, ws, "alice", c2, TABLE_VI)
    assert (s["why"], s["chats"], s["wish"]) == ("repeated", 2, READINGS[TABLE_VI]["wish"])
    assert m.matches[-1] == (READINGS[TABLE_VI]["wish"], [READINGS[TABLE_ONCE]["wish"]])
    groups = {w.group_id for w in await _wishes(env, state="wish")}
    assert len(groups) == 1


async def test_a_near_but_different_wish_starts_its_own_group(env, wish_embed, use_provider):
    m = use_provider(WishModel())
    ws = await _workspace(env, "alice", "sibling")
    c1, c2 = await _new_chat(env, ws, "alice"), await _new_chat(env, ws, "alice")
    assert await _ask(env, ws, "alice", c1, TABLE_ONCE) is None
    # a Source column instead of Change: near in meaning, asked about, not the same
    assert await _ask(env, ws, "alice", c2, TABLE_SOURCE) is None
    assert m.matches == [(READINGS[TABLE_SOURCE]["wish"], [READINGS[TABLE_ONCE]["wish"]])]
    assert len({w.group_id for w in await _wishes(env, state="wish")}) == 2


async def test_a_wish_a_skill_already_does_is_not_suggested(env, wish_embed, use_provider):
    m = use_provider(WishModel(covered={READINGS[TAKEAWAY]["wish"]: "takeaway"}))
    ws = await _workspace(env, "alice", "covered")
    r = await env.client.post(url(ws), json={
        "scope": "personal", "name": "takeaway", "description": "Ends answers with a one-line takeaway. Use always.",
        "body": "1. Answer with citations.\n2. End with 'Takeaway:' and one line."}, headers=env.h("alice"))
    assert r.status_code == 201, r.text
    chat = await _new_chat(env, ws, "alice")
    assert await _ask(env, ws, "alice", chat, TAKEAWAY) is None
    assert "- takeaway: Ends answers with a one-line takeaway." in m.read_prompts[0]
    (w,) = await _wishes(env, state="wish")
    assert w.covered_by == "takeaway" and w.suggestion is None
    # a disabled skill does not count
    sid = r.json()["id"]
    await env.client.patch(url(ws, f"/{sid}"), json={"enabled": False}, headers=env.h("alice"))
    chat2 = await _new_chat(env, ws, "alice")
    s = await _ask(env, ws, "alice", chat2, TAKEAWAY)
    assert s is not None and "- takeaway:" not in m.read_prompts[-1]


async def test_a_shared_skill_counts_only_while_it_is_on(env, wish_embed, use_provider):
    m = use_provider(WishModel(covered={READINGS[ARTICLES]["wish"]: "hr-articles"}))
    ws = await _workspace(env, "alice", "covered-ws")
    r = await env.client.post(url(ws), json={
        "scope": "workspace", "name": "hr-articles", "description": "Cites article numbers. Use for policy questions.",
        "body": "1. Search the policy.\n2. Start each point with the article number, with citations."},
        headers=env.h("alice"))
    assert r.status_code == 201, r.text
    assert await _ask(env, ws, "alice", await _new_chat(env, ws, "alice"), ARTICLES) is None
    assert "- hr-articles: Cites article numbers." in m.read_prompts[-1]
    await env.client.patch(url(ws, f"/{r.json()['id']}"), json={"enabled": False}, headers=env.h("alice"))
    s = await _ask(env, ws, "alice", await _new_chat(env, ws, "alice"), ARTICLES + " ")
    assert "- hr-articles:" not in m.read_prompts[-1]
    # the first one was the same wish, so it is a repeat in a second chat now
    assert s is not None and s["chats"] == 2


async def test_not_now_is_final_for_the_whole_group(env, wish_embed, use_provider):
    use_provider(WishModel())
    ws = await _workspace(env, "alice", "dismiss")
    c1, c2 = await _new_chat(env, ws, "alice"), await _new_chat(env, ws, "alice")
    s = await _ask(env, ws, "alice", c1, LASTING_TABLE)
    r = await env.client.post(url(ws, f"/suggestions/{s['id']}/dismiss"), headers=env.h("alice"))
    assert r.status_code == 200 and r.json() == {"dismissed": s["id"]}
    # the card stays gone on reload
    (w,) = await _wishes(env)
    async with env.sf() as db:
        from app.models.chat_message import ChatMessage
        mid = (await db.execute(select(ChatMessage.message_id).where(
            ChatMessage.chat_id == c1, ChatMessage.role == "assistant"))).scalar_one()
    assert await _suggest(env, ws, "alice", mid) is None
    # the same wish later, even meant to last, in another chat: not offered again
    assert await _ask(env, ws, "alice", c2, TABLE_VI) is None
    assert await _ask(env, ws, "alice", c2, LASTING_TABLE + " ") is None
    # another wish is still offered
    c3 = await _new_chat(env, ws, "alice")
    assert (await _ask(env, ws, "alice", c3, ARTICLES))["why"] == "lasting"


async def test_not_now_also_covers_near_wishes_the_model_calls_different(env, wish_embed, use_provider):
    use_provider(WishModel())
    ws = await _workspace(env, "alice", "dismiss-near")
    s = await _ask(env, ws, "alice", await _new_chat(env, ws, "alice"), LASTING_TABLE)
    r = await env.client.post(url(ws, f"/suggestions/{s['id']}/dismiss"), headers=env.h("alice"))
    assert r.status_code == 200
    # a Source column instead of Change: its own group (the model says different), but near (cos 0.8)
    assert await _ask(env, ws, "alice", await _new_chat(env, ws, "alice"), LASTING_SOURCE) is None
    assert len({w.group_id for w in await _wishes(env, state="wish")}) == 2
    # a wish far from it is still offered
    assert (await _ask(env, ws, "alice", await _new_chat(env, ws, "alice"), ARTICLES))["why"] == "lasting"


async def test_near_wishes_are_offered_when_nothing_was_dismissed(env, wish_embed, use_provider):
    use_provider(WishModel())
    ws = await _workspace(env, "alice", "near-ok")
    assert await _ask(env, ws, "alice", await _new_chat(env, ws, "alice"), LASTING_TABLE) is not None
    # shown (not dismissed) and drafted wishes do not hold back a near but different one
    assert (await _ask(env, ws, "alice", await _new_chat(env, ws, "alice"), LASTING_SOURCE))["why"] == "lasting"


async def test_another_users_not_now_does_not_hold_back_mine(env, wish_embed, use_provider):
    use_provider(WishModel())
    ws = await _workspace(env, "alice", "dismiss-other")
    r = await env.client.post(f"/api/v1/workspaces/{ws}/members", json={"email": BOB[0], "role": "viewer"},
                              headers=env.h("alice"))
    assert r.status_code in (200, 201), r.text
    s = await _ask(env, ws, "bob", await _new_chat(env, ws, "bob"), LASTING_TABLE)
    assert (await env.client.post(url(ws, f"/suggestions/{s['id']}/dismiss"), headers=env.h("bob"))).status_code == 200
    assert (await _ask(env, ws, "alice", await _new_chat(env, ws, "alice"), LASTING_SOURCE))["why"] == "lasting"


async def test_one_suggestion_per_chat(env, wish_embed, use_provider):
    use_provider(WishModel())
    ws = await _workspace(env, "alice", "perchat")
    c1 = await _new_chat(env, ws, "alice")
    assert await _ask(env, ws, "alice", c1, LASTING_TABLE) is not None
    assert await _ask(env, ws, "alice", c1, ARTICLES) is None
    c2 = await _new_chat(env, ws, "alice")
    assert (await _ask(env, ws, "alice", c2, TAKEAWAY))["why"] == "lasting"


async def test_a_failed_read_waits_and_is_tried_again_not_guessed(env, wish_embed, use_provider):
    m = use_provider(WishModel(fail_reads=1))
    ws = await _workspace(env, "alice", "fail")
    chat = await _new_chat(env, ws, "alice")
    mid = await _turn(env, ws, "alice", chat, LASTING_TABLE)
    assert await _suggest(env, ws, "alice", mid) is None
    assert [w.state for w in await _wishes(env)] == ["pending"]
    assert (await _suggest(env, ws, "alice", mid))["why"] == "lasting"
    assert m.reads == [LASTING_TABLE, LASTING_TABLE]


async def test_a_failed_match_waits_too(env, wish_embed, use_provider):
    use_provider(WishModel(fail_matches=1))
    ws = await _workspace(env, "alice", "failmatch")
    c1, c2 = await _new_chat(env, ws, "alice"), await _new_chat(env, ws, "alice")
    assert await _ask(env, ws, "alice", c1, TABLE_ONCE) is None
    mid = await _turn(env, ws, "alice", c2, TABLE_VI)
    assert await _suggest(env, ws, "alice", mid) is None
    states = [w.state for w in await _wishes(env)]
    assert states == ["wish", "pending"]
    assert (await _suggest(env, ws, "alice", mid))["why"] == "repeated"


async def test_after_one_failure_no_more_calls_in_that_request(env, wish_embed, use_provider):
    from app.models.chat_message import ChatMessage

    ws = await _workspace(env, "alice", "stop")
    chat = await _new_chat(env, ws, "alice")
    async with env.sf() as db:
        for i, q in enumerate([ARTICLES, TAKEAWAY, TABLE_ONCE]):
            db.add(ChatMessage(workspace_id=ws, chat_id=chat, message_id=f"old{i}", role="user", content=q,
                               user_id=env.users["alice"]))
        await db.commit()
    m = use_provider(WishModel(fail_reads=1))
    mid = await _turn(env, ws, "alice", chat, LASTING_TABLE)
    assert await _suggest(env, ws, "alice", mid) is None
    assert m.reads == [ARTICLES]                       # the oldest failed; the rest wait
    assert [w.state for w in await _wishes(env)] == ["pending"] * 4
    s = await _suggest(env, ws, "alice", mid)
    # all read now; the chat's first lasting wish was not on this answer, so this one is offered
    assert len(m.reads) == 5 and s is not None and s["wish"] == READINGS[LASTING_TABLE]["wish"]


async def test_earlier_messages_are_read_later_in_order(env, wish_embed, use_provider):
    """Messages asked while suggestions were off (or before an upgrade) are read
    on a later request, oldest first, so groups form in the order they were said."""
    from app.models.chat_message import ChatMessage

    ws = await _workspace(env, "alice", "backfill")
    c1, c2 = await _new_chat(env, ws, "alice"), await _new_chat(env, ws, "alice")
    async with env.sf() as db:
        db.add(ChatMessage(workspace_id=ws, chat_id=c1, message_id="old", role="user", content=TABLE_ONCE,
                           user_id=env.users["alice"]))
        await db.commit()
    m = use_provider(WishModel())
    s = await _ask(env, ws, "alice", c2, TABLE_VI)
    assert m.reads == [TABLE_ONCE, TABLE_VI]
    assert (s["why"], s["chats"]) == ("repeated", 2)


async def test_backfill_is_limited(env, wish_embed, use_provider):
    from app.models.chat_message import ChatMessage

    ws = await _workspace(env, "alice", "limit")
    chat = await _new_chat(env, ws, "alice")
    async with env.sf() as db:
        for i in range(ss.BACKFILL + 5):
            db.add(ChatMessage(workspace_id=ws, chat_id=chat, message_id=f"o{i}", role="user",
                               content=f"Question number {i}?", user_id=env.users["alice"]))
        await db.commit()
    use_provider(WishModel())
    await _ask(env, ws, "alice", chat, PLAIN)
    assert len(await _wishes(env)) == ss.BACKFILL
    await _ask(env, ws, "alice", chat, PLAIN + " ")
    assert len(await _wishes(env)) == ss.BACKFILL + 5 + 2        # the rest, newest first, on the next request


async def test_the_time_budget_puts_off_older_messages_not_the_current_one(env, wish_embed):
    from app.models.chat_message import ChatMessage

    ws = await _workspace(env, "alice", "time")
    chat = await _new_chat(env, ws, "alice")
    m = WishModel()
    async with env.sf() as db:
        rows = []
        for i, q in enumerate([ARTICLES, TAKEAWAY, LASTING_TABLE]):
            r = ChatMessage(workspace_id=ws, chat_id=chat, message_id=f"t{i}", role="user", content=q,
                            user_id=env.users["alice"])
            db.add(r)
            rows.append(r)
        await db.flush()
        failed = await ss.examine(db, env.users["alice"], ws, rows, ss.model_reader(m), ss.model_matcher(m),
                                  time_budget=-1, current=rows[-1].id)
        await db.commit()
    assert failed == 0 and m.reads == [LASTING_TABLE]
    assert [w.state for w in await _wishes(env)] == ["pending", "pending", "wish"]


async def test_used_up_budget_makes_no_call_and_the_message_waits(env, wish_embed, use_provider):
    from app.models.auth import UsageRecord
    from app.models.knowledge_base import KnowledgeBase

    m = use_provider(WishModel())
    ws = await _workspace(env, "alice", "broke")
    async with env.sf() as db:
        (await db.get(KnowledgeBase, ws)).monthly_budget_usd = 0.0001
        db.add(UsageRecord(user_id=env.users["alice"], workspace_id=ws, kind="chat", cost_usd=1.0))
        await db.commit()
    chat = await _new_chat(env, ws, "alice")
    assert await _ask(env, ws, "alice", chat, LASTING_TABLE) is None
    assert await _ask(env, ws, "alice", chat, PLAIN) is None          # plain questions still skip for free
    assert m.reads == []
    assert [w.state for w in await _wishes(env)] == ["pending", "skip"]
    assert await _usage_kinds(env, ws) == ["chat"]


async def test_switched_off_does_nothing(env, wish_embed, use_provider, monkeypatch):
    m = use_provider(WishModel())
    ws = await _workspace(env, "alice", "off")
    chat = await _new_chat(env, ws, "alice")
    for flag in ("NEXUSRAG_SKILL_SUGGESTIONS", "NEXUSRAG_SKILLS"):
        monkeypatch.setattr(settings, flag, False)
        r = await env.client.get(url(ws, "/suggestion"), params={"message_id": await _turn(
            env, ws, "alice", chat, LASTING_TABLE)}, headers=env.h("alice"))
        assert r.status_code == 200 and r.json()["suggestion"] is None
        monkeypatch.setattr(settings, flag, True)
    assert m.reads == [] and await _wishes(env) == []


async def test_wishes_are_private_to_one_user(env, wish_embed, use_provider):
    ws = await _workspace(env, "alice", "shared")
    r = await env.client.post(f"/api/v1/workspaces/{ws}/members", json={"email": BOB[0], "role": "viewer"},
                              headers=env.h("alice"))
    assert r.status_code in (200, 201), r.text
    from app.models.chat_message import ChatMessage

    m = use_provider(WishModel())
    a1, b1 = await _new_chat(env, ws, "alice"), await _new_chat(env, ws, "bob")
    assert await _ask(env, ws, "alice", a1, TABLE_ONCE) is None
    # alice has a message nobody has read yet
    async with env.sf() as db:
        db.add(ChatMessage(workspace_id=ws, chat_id=a1, message_id="alice-unread", role="user", content=TAKEAWAY,
                           user_id=env.users["alice"]))
        await db.commit()
    # bob says the same wish: alice's does not count for him, and is never shown to the model in his request
    b_mid = await _turn(env, ws, "bob", b1, TABLE_VI)
    assert await _suggest(env, ws, "bob", b_mid) is None
    assert m.matches == [] and m.reads == [TABLE_ONCE, TABLE_VI]           # alice's unread message waits for her
    (bw,) = await _wishes(env, user_id=env.users["bob"])
    assert bw.group_id == bw.id
    # alice's suggestion is hers alone
    a2 = await _new_chat(env, ws, "alice")
    a_mid = await _turn(env, ws, "alice", a2, ARTICLES)
    s = await _suggest(env, ws, "alice", a_mid)
    await _suggest(env, ws, "bob", a_mid, code=404)                    # bob cannot ask about alice's answer
    r = await env.client.post(url(ws, f"/suggestions/{s['id']}/dismiss"), headers=env.h("bob"))
    assert r.status_code == 404
    r = await env.client.post(url(ws, "/draft"), json={"suggestion_id": s["id"]}, headers=env.h("bob"))
    assert r.status_code == 404
    (w,) = await _wishes(env, id=s["id"])
    assert w.suggestion == "shown"
    # an outsider gets nothing
    out = await _workspace(env, "bob", "bob's own")
    r = await env.client.get(url(ws, "/suggestion"), params={"message_id": a_mid}, headers=env.h("admin"))
    assert r.status_code in (403, 404)
    r = await env.client.post(url(out, f"/suggestions/{s['id']}/dismiss"), headers=env.h("bob"))
    assert r.status_code == 404                                          # not through another workspace either


async def test_only_finished_answers_can_be_asked_about(env, wish_embed, use_provider):
    use_provider(WishModel())
    ws = await _workspace(env, "alice", "msgs")
    chat = await _new_chat(env, ws, "alice")
    mid = await _turn(env, ws, "alice", chat, LASTING_TABLE)
    await _suggest(env, ws, "alice", f"q-{mid}", code=404)             # the question, not an answer
    await _suggest(env, ws, "alice", "nope", code=404)
    r = await env.client.get(url(ws, "/suggestion"), headers=env.h("alice"))
    assert r.status_code == 422
    other = await _workspace(env, "alice", "other")
    await _suggest(env, other, "alice", mid, code=404)                 # another workspace's answer


async def test_an_answer_without_a_question_has_no_suggestion(env, wish_embed, use_provider):
    from app.models.chat_message import ChatMessage

    m = use_provider(WishModel())
    ws = await _workspace(env, "alice", "noq")
    chat = await _new_chat(env, ws, "alice")
    async with env.sf() as db:
        db.add(ChatMessage(workspace_id=ws, chat_id=chat, message_id="lonely", role="assistant", content="Hi",
                           user_id=env.users["alice"]))
        await db.commit()
    assert await _suggest(env, ws, "alice", "lonely") is None and m.reads == []


async def test_concurrent_requests_read_a_message_once(env, wish_embed, use_provider):
    m = use_provider(WishModel())
    ws = await _workspace(env, "alice", "race")
    chat = await _new_chat(env, ws, "alice")
    mid = await _turn(env, ws, "alice", chat, LASTING_TABLE)
    a, b = await asyncio.gather(_suggest(env, ws, "alice", mid), _suggest(env, ws, "alice", mid))
    assert a == b and a["why"] == "lasting" and m.reads == [LASTING_TABLE]


async def test_deleting_a_chat_removes_its_wishes(env, wish_embed, use_provider):
    use_provider(WishModel())
    ws = await _workspace(env, "alice", "del")
    chat = await _new_chat(env, ws, "alice")
    await _ask(env, ws, "alice", chat, LASTING_TABLE)
    assert len(await _wishes(env)) == 1
    r = await env.client.delete(f"/api/v1/rag/chat/{ws}/chats/{chat}", headers=env.h("alice"))
    assert r.status_code in (200, 204), r.text
    assert await _wishes(env) == []


async def test_deleting_a_workspace_removes_its_wishes(env, wish_embed, use_provider):
    use_provider(WishModel())
    ws = await _workspace(env, "alice", "delws")
    await _ask(env, ws, "alice", await _new_chat(env, ws, "alice"), LASTING_TABLE)
    r = await env.client.delete(f"/api/v1/workspaces/{ws}", headers=env.h("alice"))
    assert r.status_code in (200, 204), r.text
    assert await _wishes(env) == []


# ---------------------------------------------------------------------------
# Drafts from a suggestion
# ---------------------------------------------------------------------------

GOOD_DRAFT = {"reusable": True, "reason": "A repeatable format.", "name": "yoy-table",
              "description": "Compares two years in a table with a Change column. Use when years are compared.",
              "body": "1. Search the reports.\n2. Answer in a table: Metric | 2023 | 2024 | Change, with citations."}


class Drafting(WishModel):
    def __init__(self, drafts, **kw):
        super().__init__(**kw)
        self.drafts = list(drafts)
        self.draft_prompts: list[str] = []

    async def acomplete_json(self, messages, *, schema, system_prompt=None, **kw):
        from app.services import skill_drafts as sd

        if schema is sd.DRAFT_SCHEMA:
            self.draft_prompts.append(messages[-1].content)
            reply = self.drafts.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply, None
        return await super().acomplete_json(messages, schema=schema, system_prompt=system_prompt, **kw)


async def test_a_draft_from_a_suggestion_reads_the_chats_where_the_wish_was_given(env, wish_embed, use_provider):
    from app.models.skill import Skill

    m = use_provider(Drafting([GOOD_DRAFT]))
    ws = await _workspace(env, "alice", "draft")
    c1, c2 = await _new_chat(env, ws, "alice"), await _new_chat(env, ws, "alice")
    await _turn(env, ws, "alice", c1, "What was revenue in 2023 and 2024?", "Revenue was 10 and 12.")
    await _suggest(env, ws, "alice", await _turn(env, ws, "alice", c1, TABLE_ONCE, "| Metric | 2023 | 2024 |"))
    await _turn(env, ws, "alice", c1, "Thanks, unrelated later question?", "Sure.")
    s = await _ask(env, ws, "alice", c2, TABLE_VI)
    assert s["why"] == "repeated"
    r = await env.client.post(url(ws, "/draft"), json={"suggestion_id": s["id"]}, headers=env.h("alice"))
    assert r.status_code == 200, r.text
    assert r.json()["draft"]["name"] == "yoy-table" and r.json()["draft"]["source"] == "ai_chat"
    p = m.draft_prompts[0]
    assert "--- Chat 1 ---" in p and "--- Chat 2 ---" in p
    assert p.index("--- Chat 1 ---") < p.index(TABLE_ONCE) < p.index("--- Chat 2 ---") < p.index(TABLE_VI)
    assert "USER: What was revenue in 2023 and 2024?" in p and "ASSISTANT: | Metric | 2023 | 2024 |" in p
    assert "Thanks, unrelated" not in p                  # only the answer right after the wish
    (w,) = await _wishes(env, id=s["id"])
    assert w.suggestion == "drafted"
    async with env.sf() as db:
        assert await db.scalar(select(func.count()).select_from(Skill)) == 0    # never saved by itself
    # drafted: not offered again
    c3 = await _new_chat(env, ws, "alice")
    assert await _ask(env, ws, "alice", c3, LASTING_TABLE) is None
    assert "skill_draft" in await _usage_kinds(env, ws)


async def test_a_draft_shows_each_chat_once(env, wish_embed, use_provider):
    m = use_provider(Drafting([GOOD_DRAFT]))
    ws = await _workspace(env, "alice", "draftonce")
    c1, c2 = await _new_chat(env, ws, "alice"), await _new_chat(env, ws, "alice")
    await _ask(env, ws, "alice", c1, TABLE_ONCE)
    await _ask(env, ws, "alice", c1, TABLE_ONCE + " ")         # the same wish twice in chat 1
    s = await _ask(env, ws, "alice", c2, TABLE_VI)
    assert (s["why"], s["chats"]) == ("repeated", 2)
    r = await env.client.post(url(ws, "/draft"), json={"suggestion_id": s["id"]}, headers=env.h("alice"))
    assert r.status_code == 200, r.text
    p = m.draft_prompts[0]
    assert p.count("--- Chat ") == 2 and "--- Chat 3 ---" not in p


async def test_a_draft_from_a_one_chat_suggestion_has_no_chat_headers(env, wish_embed, use_provider):
    m = use_provider(Drafting([GOOD_DRAFT]))
    ws = await _workspace(env, "alice", "draft1")
    s = await _ask(env, ws, "alice", await _new_chat(env, ws, "alice"), LASTING_TABLE)
    r = await env.client.post(url(ws, "/draft"), json={"suggestion_id": s["id"]}, headers=env.h("alice"))
    assert r.status_code == 200, r.text
    assert "--- Chat" not in m.draft_prompts[0] and f"USER: {LASTING_TABLE}" in m.draft_prompts[0]


async def test_a_failed_draft_leaves_the_suggestion_open(env, wish_embed, use_provider):
    use_provider(Drafting([RuntimeError("down")]))
    ws = await _workspace(env, "alice", "draftfail")
    s = await _ask(env, ws, "alice", await _new_chat(env, ws, "alice"), LASTING_TABLE)
    r = await env.client.post(url(ws, "/draft"), json={"suggestion_id": s["id"]}, headers=env.h("alice"))
    assert r.status_code == 502
    (w,) = await _wishes(env, id=s["id"])
    assert w.suggestion == "shown"


async def test_draft_refusals_for_suggestions(env, wish_embed, use_provider):
    m = use_provider(Drafting([]))
    ws = await _workspace(env, "alice", "draftno")
    chat = await _new_chat(env, ws, "alice")
    s = await _ask(env, ws, "alice", chat, LASTING_TABLE)
    none = await _turn(env, ws, "alice", chat, PLAIN)
    await _suggest(env, ws, "alice", none)
    (skip,) = await _wishes(env, state="skip")
    for body, code in (({"suggestion_id": s["id"], "brief": "x"}, 422),
                       ({"suggestion_id": s["id"], "chat_id": chat}, 422),
                       ({"suggestion_id": skip.id}, 404),             # a message without a wish
                       ({"suggestion_id": 999999}, 404)):
        r = await env.client.post(url(ws, "/draft"), json=body, headers=env.h("alice"))
        assert r.status_code == code, (body, r.text)
    other = await _workspace(env, "alice", "draftother")
    r = await env.client.post(url(other, "/draft"), json={"suggestion_id": s["id"]}, headers=env.h("alice"))
    assert r.status_code == 404
    assert m.draft_prompts == []


async def test_dismiss_refusals(env, wish_embed, use_provider):
    use_provider(WishModel())
    ws = await _workspace(env, "alice", "dismissno")
    chat = await _new_chat(env, ws, "alice")
    await _ask(env, ws, "alice", chat, PLAIN)
    (skip,) = await _wishes(env)
    for wid in (skip.id, 999999):
        r = await env.client.post(url(ws, f"/suggestions/{wid}/dismiss"), headers=env.h("alice"))
        assert r.status_code == 404
