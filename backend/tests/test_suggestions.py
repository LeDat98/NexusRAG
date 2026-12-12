"""Grounded question suggestions: the gate, and the two endpoints."""
from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from conftest import FakeProvider, text_turn
from test_multi_user import BOB, _doc, _workspace, env  # noqa: F401  (fixture)

from app.services import suggestions as sg
from app.services.suggestions import Hit, Passage

REPORT = Passage(
    pid="a1", document_id=11, doc_name="Helios annual report 2024", page_no=3, chunk_index=4,
    text=("Asia-Pacific revenue rose 65.0% to USD 72.6 million in 2024, driven by new e-commerce "
          "fulfilment sites in Singapore, Australia and Japan. Its gross margin of 36.6% was the lowest "
          "of the three regions because Helios prices aggressively to win reference sites."),
)
EMAIL = Passage(
    pid="b2", document_id=13, doc_name="Board update lidar", chunk_index=0,
    text=("A lidar shortage at Vexel Sensors in Q3 2024 delayed 180 Atlas-7 robots. About USD 9 million of "
          "revenue slipped from Q3 into Q4. We have qualified Lumen Sense as a second supplier for Atlas-8."),
)
PASSAGES = [REPORT, EMAIL]


def retriever_finding(*passages: Passage):
    """A retriever that returns the given passages for any query."""
    async def retrieve(q):
        return [Hit(p.document_id, p.chunk_index, p.text) for p in passages]
    return retrieve


async def run_gate(candidates, retrieve=None, **kw):
    return await sg.gate(candidates, PASSAGES, retrieve or retriever_finding(REPORT, EMAIL), **kw)


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

def test_anchors_are_numbers_names_and_codes():
    nums, words = sg.anchors("Why did Asia-Pacific margin stay at 36.6% while Atlas-7 shipments slipped in Q3?")
    assert nums == {36.6}
    assert words == ["Asia-Pacific", "Atlas-7", "Q3"]
    nums, words = sg.anchors("What drove revenue growth of 1,250 units in FY2024?")
    assert nums == {1250.0} and words == ["FY2024"]


def test_missing_anchors_compares_numbers_by_value():
    assert sg.missing_anchors("Why did revenue rise 65% in 2024?", REPORT.text) == []
    assert sg.missing_anchors("What did Helios pay as a dividend in 2025?", REPORT.text) == ["2025"]
    assert sg.missing_anchors("How did the CFO explain the Japan sites?", REPORT.text) == ["CFO"]


def test_pronoun_and_plural_possessive_are_not_names():
    nums, words = sg.anchors("How should I fix error E-2107 for Helios Robotics' fleet?")
    assert words == ["E-2107", "Helios", "Robotics"]


def test_number_kind_must_match():
    text = "Revenue grew 18% to SEK 640 million. Net profit was SEK 22 million. Margin 44.0%."
    assert sg.missing_anchors("Why did revenue grow 18%?", text) == []
    assert sg.missing_anchors("Why did revenue grow 22%?", text) == ["22%"]            # 22 is millions
    assert sg.missing_anchors("Why did profit reach 22 million?", text) == []
    assert sg.missing_anchors("Why did revenue reach SEK 640 billion?", text) == ["640 billion"]
    assert sg.missing_anchors("Was 640 the revenue?", text) == []                       # no kind stated
    vi = "Lợi nhuận sau thuế đạt 386 tỷ đồng, tăng 9%. Biên lợi nhuận gộp 26,9%."
    assert sg.missing_anchors("Vì sao lợi nhuận đạt 386 tỷ đồng?", vi) == []
    assert sg.missing_anchors("Vì sao lợi nhuận đạt 386 triệu đồng?", vi) == ["386 million"]
    assert sg.missing_anchors("Vì sao biên lợi nhuận gộp là 26,9%?", vi) == []


def test_currency_next_to_a_number_must_be_the_passages():
    text = "Revenue grew to NOK 870 million. Customers pay EUR 2,900 per robot. Components cost US dollars."
    assert sg.missing_anchors("Why did revenue reach NOK 870 million?", text) == []
    assert sg.missing_anchors("Why did revenue reach EUR 870 million?", text) == []   # EUR is in this passage
    assert sg.missing_anchors("Why did revenue reach 870 million USD?", text) == []   # 'US dollar' is
    assert sg.missing_anchors("Why did revenue reach $870 million?", "Revenue was NOK 870 million.") == ["$"]
    assert sg.missing_anchors("Vì sao doanh thu đạt 4.850 triệu USD?", "Doanh thu đạt 4.850 tỷ đồng.") == \
        ["4.85 million", "USD"]
    assert sg._currencies("ROE 14% and EBITDA 200") == set()   # not currencies


def test_claims_of_change_need_the_passage_to_say_so():
    text = "Gross margin improved to 36.2%. Delivery time fell from 14 to 9 weeks. The Oslo plant builds prototypes."
    assert sg.unsupported_claims("Why did gross margin improve?", text) == []
    assert sg.unsupported_claims("How much did delivery time drop?", text) == []      # same group as 'fell'
    assert sg.unsupported_claims("Why did Helios close its Oslo plant?", text) == ["close"]
    assert sg.unsupported_claims("Why did the board cut the dividend?", "No dividend is proposed.") == ["decrease"]
    assert sg.unsupported_claims("Vì sao công ty đóng cửa nhà máy?", "Nhà máy sản xuất nước mắm.") == ["close"]
    assert sg.unsupported_claims("What is the capacity of the plant?", text) == []


def test_normalize_and_shape():
    assert sg.normalize_question('  "Which suppliers  replaced Vexel." ') == "Which suppliers replaced Vexel?"
    assert sg.shape_problem("Why?") == "too_short"
    assert sg.shape_problem("What does passage b2 say about Q4?") == "mentions_source"
    assert sg.shape_problem("What does [b2x9] say about Q4?") == "mentions_source"
    assert sg.shape_problem("What delayed the Atlas-7 robots in Q3 2024?") is None


def test_sample_passages_round_robin_and_prefers_facts():
    chunks = {
        1: [(0, "Intro text without numbers. " * 3), (1, "Revenue 311.5 rose 37.6% | a | b | c | d | e | f |")],
        2: [(0, "Shortage of 180 units cost USD 9 million in Q3 2024, " * 8)],
    }
    out = sg.sample_passages(chunks, {1: "Report", 2: "Email"}, per_doc=2)
    assert [(p.pid, p.document_id, p.chunk_index) for p in out] == [("p1", 1, 1), ("p2", 2, 0), ("p3", 1, 0)]


def test_passages_from_sources_keep_readable_documents_only():
    sources = [
        {"index": "a1", "chunk_id": "doc_11_chunk_4", "content": REPORT.text, "document_id": 11, "page_no": 3,
         "heading_path": ["Segment review", "By region"]},
        {"index": "w1", "chunk_id": "web", "content": "x" * 80, "document_id": 0, "source_type": "web"},
        {"index": "s9", "chunk_id": "doc_99_chunk_1", "content": "secret " * 20, "document_id": 99},
    ]
    out = sg.passages_from_sources(sources, {11: "Helios annual report 2024"}, {11})
    assert [(p.pid, p.chunk_index, p.heading) for p in out] == [("a1", 4, "Segment review > By region")]


async def test_followup_prompt_marks_the_passages_the_answer_cited():
    class Spy:
        prompt = ""

        async def acomplete(self, messages, **kw):
            Spy.prompt = messages[-1].content
            return '{"suggestions": []}'

    await sg.followups(Spy(), None, question="How did Asia-Pacific do?", answer=f"It rose 65%[{REPORT.pid}].",
                       passages=PASSAGES, asked=[])
    assert f"[{REPORT.pid}] (cited) " in Spy.prompt
    assert f"[{EMAIL.pid}] (cited)" not in Spy.prompt and f"[{EMAIL.pid}] " in Spy.prompt


def test_unreadable_replies_are_told_apart_from_an_empty_answer():
    assert sg._parse('{"suggestions": []}') == []                 # the model found nothing: a real answer
    assert sg._parse({"suggestions": []}) == []
    for bad in ("no json", '{"suggestions": [{"q', '{"questions": []}', '{"suggestions": "none"}', None, {}):
        assert sg._parse(bad) is None, bad                       # failed: must not be stored


async def test_followups_report_a_failed_call_as_failed():
    class Boom:
        async def acomplete(self, *a, **k):
            raise RuntimeError("overloaded")

    res = await sg.followups(Boom(), None, question="How did Asia-Pacific do?", answer="It rose.",
                             passages=PASSAGES, asked=[])
    assert res.failed and res.items == [] and "generate" in res.timings_ms
    res = await sg.starters(Boom(), None, passages=PASSAGES)
    assert res.failed


def test_parse_candidates_tolerates_prose_and_brackets():
    raw = 'Sure:\n{"suggestions": [{"question": "Q one?", "basis": "[a1]"}, {"question": "", "basis": "b2"}]}'
    assert sg.parse_candidates(raw) == [("Q one?", "a1")]
    assert sg.parse_candidates("no json") == []


# ---------------------------------------------------------------------------
# The gate
# ---------------------------------------------------------------------------

async def test_gate_keeps_grounded_retrievable_questions():
    res = await run_gate([
        ("Why is Asia-Pacific gross margin the lowest of the three regions?", "a1"),
        ("Which second supplier did Helios qualify for Atlas-8?", "b2"),
    ])
    assert [s["text"] for s in res.items] == [
        "Why is Asia-Pacific gross margin the lowest of the three regions?",
        "Which second supplier did Helios qualify for Atlas-8?",
    ]
    assert res.items[0]["basis"] == {"document_id": 11, "doc_name": "Helios annual report 2024", "page_no": 3,
                                     "heading": "", "chunk_index": 4}
    assert res.rejected == {}


async def test_gate_rejects_each_failure_with_its_reason():
    asked = ["How did Asia-Pacific revenue change in 2024?"]
    res = await run_gate([
        ("What dividend did Helios pay per share in 2025?", "a1"),           # invented period
        ("How did the CFO explain the Japan sites?", "a1"),                  # invented role
        ("Which sites did Helios open in Singapore?", "zz"),                 # no such passage
        ("How did Asia-Pacific revenue change in 2024?", "a1"),              # already asked
        ("What does passage b2 say about Atlas-7 robots?", "b2"),            # names a passage
        ("What is the weather like in Singapore today?", "a1"),              # not about the passage
        ("How many Atlas-7 robots did the Q3 2024 shortage delay?", "b2"),   # kept
        ("How much revenue slipped from Q3 into Q4?", "b2"),                 # kept: 2 per basis
        ("Which supplier did Helios qualify for Atlas-8?", "b2"),            # a third on the same basis
    ], asked=asked, limit=5)
    assert [s["text"] for s in res.items] == ["How many Atlas-7 robots did the Q3 2024 shortage delay?",
                                              "How much revenue slipped from Q3 into Q4?"]
    assert res.rejected == {"ungrounded_terms": 2, "unknown_basis": 1, "repeat": 1, "mentions_source": 1,
                            "off_basis": 1, "same_basis": 1}


async def test_gate_requires_the_retriever_to_find_evidence():
    q = [("Which second supplier did Helios qualify for Atlas-8?", "b2")]
    assert (await run_gate(q, retriever_finding(REPORT))).rejected == {"not_retrievable": 1}
    assert (await run_gate(q, retriever_finding(REPORT, EMAIL))).items[0]["rank"] == 2
    # no retriever (legacy index): nothing can be verified, nothing is shown
    assert (await sg.gate(q, PASSAGES, None)).items == []

    async def broken(_):
        raise RuntimeError("index down")
    assert (await run_gate(q, broken)).items == []


async def test_gate_requires_the_reranker_to_judge_the_evidence_relevant():
    seen = []

    async def scorer(q, texts):
        seen.append((q, len(texts)))
        return [0.9 if "supplier" in q else 0.05 for _ in texts]

    res = await run_gate([
        ("How many Atlas-7 robots did the Q3 2024 shortage delay?", "b2"),
        ("Which second supplier did Helios qualify for Atlas-8?", "b2"),
    ], score=scorer, min_score=0.15)
    assert [s["text"] for s in res.items] == ["Which second supplier did Helios qualify for Atlas-8?"]
    assert res.items[0]["relevance"] == 0.9 and res.rejected == {"not_relevant": 1}
    assert [n for _, n in seen] == [1, 1]          # only the evidence found, not every result is scored

    async def broken(q, texts):
        raise RuntimeError("model missing")
    res = await run_gate([("Which second supplier did Helios qualify for Atlas-8?", "b2")], score=broken)
    assert res.items == [] and res.rejected == {"not_relevant": 1}


async def test_gate_shows_at_most_three_and_drops_near_duplicates():
    extra = Passage(pid="c3", document_id=11, chunk_index=7, doc_name="Helios annual report 2024",
                    text="Europe revenue rose 27.8% as two large grocery projects moved into 2025.")
    extra2 = Passage(pid="d4", document_id=11, chunk_index=8, doc_name="Helios annual report 2024",
                     text="North America revenue rose 32.6% and leads gross margin at 42.0%.")
    twin = Passage(pid="a9", document_id=11, chunk_index=9, doc_name="Helios annual report 2024", text=REPORT.text)
    passages = [*PASSAGES, extra, extra2, twin]
    res = await sg.gate([
        ("Why is Asia-Pacific gross margin the lowest of the regions?", "a1"),
        ("Why is the Asia-Pacific gross margin the lowest of the regions?", "a9"),
        ("Which second supplier did Helios qualify for Atlas-8?", "b2"),
        ("Why did Europe revenue growth lag at 27.8%?", "c3"),
        ("Which region leads gross margin at 42.0%?", "d4"),
    ], passages, retriever_finding(*passages))
    assert len(res.items) == 3 and res.rejected == {"repeat": 1}
    assert res.candidates == 5


FABRICATED = [
    # each sounds plausible but names a period, figure, person or thing that is not in the passages
    ("What dividend per share did Helios declare for 2024?", "a1"),
    ("How much did Asia-Pacific revenue grow in 2023?", "a1"),
    ("Why did the Asia-Pacific margin fall to 31.2%?", "a1"),
    ("How did the CEO justify pricing in Japan?", "a1"),
    ("What did Helios's CFO say about Singapore?", "a1"),
    ("How many sites did Helios open in Korea?", "a1"),
    ("What share of revenue came from India?", "a1"),
    ("Why did Asia-Pacific revenue reach USD 80 million?", "a1"),
    ("What was the EBITDA of the Asia-Pacific region?", "a1"),
    ("How did the 2025 guidance treat Asia-Pacific?", "a1"),
    ("How long did the lidar shortage at Vexel Sensors last in Q2?", "b2"),
    ("How many Atlas-9 robots were delayed?", "b2"),
    ("Why did Lumen Sense fail its audit for Atlas-7?", "b2"),
    ("What penalty did Vexel Sensors pay under the SLA?", "b2"),
    ("How much revenue slipped into Q1 2025?", "b2"),
    ("Why did 250 Atlas-7 robots ship late?", "b2"),
    ("What did the COO decide about Lumen Sense?", "b2"),
    ("How much did the USD 12 million shortage cost Helios?", "b2"),
    ("When will Ouster replace Vexel Sensors?", "b2"),
    ("What did Helios's board approve in December 2024?", "b2"),
]


async def test_gate_blocks_fabricated_questions():
    res = await run_gate(FABRICATED, limit=len(FABRICATED))
    leaked = [s["text"] for s in res.items]
    assert len(leaked) / len(FABRICATED) <= 0.05, leaked


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

class JSONProvider(FakeProvider):
    """Answers chat turns from ``script`` and suggestion calls from ``replies``."""

    def __init__(self, script=None, replies=None):
        super().__init__(script)
        self.replies = list(replies or [])
        self.prompts: list[str] = []

    async def acomplete(self, messages, *, temperature=0.0, max_tokens=4096, system_prompt=None, think=False):
        self.prompts.append(messages[-1].content)
        return json.dumps(self.replies.pop(0)) if self.replies else "{}"


@pytest.fixture
def fake_retriever(monkeypatch):
    calls = {"doc_ids": []}

    def make(db, workspace_id, document_ids):
        calls["doc_ids"].append(sorted(document_ids))
        ids = sorted(document_ids)   # tests create the report first, then the email

        async def retrieve(q):
            return [Hit(d, p.chunk_index, p.text) for d, p in zip(ids, (REPORT, EMAIL))]
        return retrieve

    async def score(q, texts):
        return [0.9 for _ in texts]

    monkeypatch.setattr(sg, "make_retriever", make)
    monkeypatch.setattr(sg, "make_scorer", lambda: (score, 0.15))
    return calls


async def _answer_with_sources(env, ws, who, docs):
    from app.models.chat_message import ChatMessage

    r = await env.client.post(f"/api/v1/rag/chat/{ws}/stream", json={"message": "How did Asia-Pacific do?"},
                              headers=env.h(who))
    assert r.status_code == 200, r.text
    async with env.sf() as db:
        row = (await db.execute(select(ChatMessage).where(ChatMessage.workspace_id == ws,
                                                          ChatMessage.role == "assistant"))).scalars().all()[-1]
        row.sources = [
            {"index": "a1", "chunk_id": "doc_11_chunk_4", "content": REPORT.text, "document_id": docs[0],
             "page_no": 3},
            {"index": "b2", "chunk_id": "doc_13_chunk_0", "content": EMAIL.text, "document_id": docs[1]},
        ]
        await db.commit()
        return row.message_id


async def test_followups_are_generated_once_stored_and_private(env, fake_search, use_provider, fake_retriever):
    from app.models.auth import UsageRecord

    ws = await _workspace(env, "alice", "suggest")
    await env.client.post(f"/api/v1/workspaces/{ws}/members", json={"email": BOB[0], "role": "viewer"},
                          headers=env.h("alice"))
    d1 = await _doc(env, ws, "alice")
    d2 = await _doc(env, ws, "alice")
    provider = use_provider(JSONProvider([text_turn("Asia-Pacific rose 65.0%.")], replies=[{"suggestions": [
        {"question": "Why is Asia-Pacific gross margin the lowest of the three regions?", "basis": "a1"},
        {"question": "What dividend did Helios pay in 2025?", "basis": "a1"},
        {"question": "Which second supplier did Helios qualify for Atlas-8?", "basis": "b2"},
    ]}]))
    mid = await _answer_with_sources(env, ws, "alice", [d1, d2])

    url = f"/api/v1/rag/chat/{ws}/messages/{mid}/suggestions"
    r = await env.client.get(url, headers=env.h("alice"))
    assert r.status_code == 200, r.text
    texts = [s["text"] for s in r.json()["suggestions"]]
    assert texts == ["Why is Asia-Pacific gross margin the lowest of the three regions?",
                     "Which second supplier did Helios qualify for Atlas-8?"]
    assert "Question: How did Asia-Pacific do?" in provider.prompts[0]
    assert fake_retriever["doc_ids"] == [sorted([d1, d2])]

    # stored: a second request and the history reuse it without calling the model
    r = await env.client.get(url, headers=env.h("alice"))
    assert [s["text"] for s in r.json()["suggestions"]] == texts and len(provider.prompts) == 1
    r = await env.client.get(f"/api/v1/rag/chat/{ws}/history", headers=env.h("alice"))
    assert [s["text"] for s in r.json()["messages"][-1]["suggestions"]] == texts
    assert r.json()["messages"][0]["suggestions"] is None

    # another member cannot read them; unknown messages are 404 too
    assert (await env.client.get(url, headers=env.h("bob"))).status_code == 404
    r = await env.client.get(f"/api/v1/rag/chat/{ws}/messages/nope/suggestions", headers=env.h("alice"))
    assert r.status_code == 404

    async with env.sf() as db:
        kinds = (await db.execute(select(UsageRecord.kind).where(UsageRecord.workspace_id == ws))).scalars().all()
    assert "suggestions" in kinds


async def test_followups_skip_documents_the_caller_cannot_read(env, fake_search, use_provider, fake_retriever):
    ws = await _workspace(env, "alice", "acl")
    await env.client.post(f"/api/v1/workspaces/{ws}/members", json={"email": BOB[0], "role": "editor"},
                          headers=env.h("alice"))
    open_doc = await _doc(env, ws, "alice")
    secret = await _doc(env, ws, "alice", access="restricted")
    provider = use_provider(JSONProvider([text_turn("ok")], replies=[{"suggestions": [
        {"question": "Which second supplier did Helios qualify for Atlas-8?", "basis": "b2"},
    ]}]))
    mid = await _answer_with_sources(env, ws, "bob", [open_doc, secret])
    r = await env.client.get(f"/api/v1/rag/chat/{ws}/messages/{mid}/suggestions", headers=env.h("bob"))
    assert r.json()["suggestions"] == []           # its only basis is in the restricted document
    assert "Atlas-8" not in provider.prompts[0]    # and the model never saw that passage
    assert fake_retriever["doc_ids"] == [[open_doc]]


async def test_followups_can_be_turned_off(env, fake_search, use_provider, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "NEXUSRAG_SUGGESTIONS", False)
    ws = await _workspace(env, "alice", "off")
    d = await _doc(env, ws, "alice")
    provider = use_provider(JSONProvider([text_turn("ok")]))
    mid = await _answer_with_sources(env, ws, "alice", [d, d])
    r = await env.client.get(f"/api/v1/rag/chat/{ws}/messages/{mid}/suggestions", headers=env.h("alice"))
    assert r.json()["suggestions"] == [] and provider.prompts == []


async def test_starters_are_cached_per_document_set(env, use_provider, fake_retriever):
    from app.models.document import Document
    from app.models.document_chunk import DocumentChunk

    ws = await _workspace(env, "alice", "starters")
    d1 = await _doc(env, ws, "alice")
    async with env.sf() as db:
        db.add(DocumentChunk(id=f"{d1}-4", document_id=d1, workspace_id=ws, chunk_index=4, content=REPORT.text,
                             meta={}))
        await db.commit()
    reply = {"suggestions": [
        {"question": "Why is Asia-Pacific gross margin the lowest of the three regions?", "basis": "p1"},
        {"question": "Which region had the highest growth in 2023?", "basis": "p1"},
    ]}
    provider = use_provider(JSONProvider(replies=[reply, reply]))
    url = f"/api/v1/rag/chat/{ws}/suggestions/starters"
    r = await env.client.get(url, headers=env.h("alice"))
    assert [s["text"] for s in r.json()["suggestions"]] == [
        "Why is Asia-Pacific gross margin the lowest of the three regions?"]
    assert r.json()["suggestions"][0]["basis"]["document_id"] == d1
    assert "[p1] Doc\nAsia-Pacific" in provider.prompts[0]

    await env.client.get(url, headers=env.h("alice"))
    assert len(provider.prompts) == 1                # cached

    async with env.sf() as db:                       # a changed document set → new starters
        doc = await db.get(Document, d1)
        doc.display_name = "Renamed"
        from datetime import datetime, timedelta
        doc.updated_at = datetime.utcnow() + timedelta(seconds=5)
        await db.commit()
    await env.client.get(url, headers=env.h("alice"))
    assert len(provider.prompts) == 2

    empty = await _workspace(env, "alice", "empty")
    r = await env.client.get(f"/api/v1/rag/chat/{empty}/suggestions/starters", headers=env.h("alice"))
    assert r.json() == {"suggestions": []} and len(provider.prompts) == 2
