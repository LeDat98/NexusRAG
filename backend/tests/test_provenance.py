"""Number provenance: tokenising, matching numbers to sources and calculations."""
from __future__ import annotations

from app.services.format_converters import tabulate
from app.services.provenance import (
    build_provenance,
    is_traceable,
    parse_calc_output,
    sentences,
    tokenize,
)

ANNUAL = (
    "## Financial highlights\n\n"
    "Helios Robotics grew revenue to USD 72.6 million in FY2024, up 65.0% from USD 44.0 million. "
    "Gross margin was 41.2%.\n\n"
    "| Region | FY2023 | FY2024 |\n"
    "|---|---|---|\n"
    "| EMEA | 21.3 | 33.9 |\n"
    "| APAC | 9.8 | 18.4 |\n"
    "| Americas | 12.9 | 20.3 |\n"
)


def _src(index, content, **kw):
    return {"index": index, "content": content, "document_id": kw.pop("document_id", 1),
            "page_no": kw.pop("page_no", 4), "heading_path": kw.pop("heading_path", ["Financial highlights"]),
            "source_type": "vector", **kw}


def _texts(prov):
    return [t["text"] for t in prov["traces"]]


# ---------------------------------------------------------------------------
# Tokeniser
# ---------------------------------------------------------------------------

def test_tokenize_reads_units_currencies_and_locales():
    toks = {t.text: t for t in tokenize(
        "USD 72.6 million, 65.0%, +1.5 pp, $9m, 6,060 units, 39,9% and 1.234,5 VND")}
    assert toks["USD 72.6 million"].values == (72.6,)
    assert toks["USD 72.6 million"].currency == "USD"
    assert toks["65.0%"].decimals == 1 and toks["65.0%"].is_percent
    assert toks["+1.5 pp"].is_pp
    assert toks["$9m"].values == (9.0,)
    assert toks["6,060"].values == (6060.0,)
    assert toks["39,9%"].values == (39.9,)
    assert toks["1.234,5"].values == (1234.5,)


def test_years_list_numbers_and_identifiers_are_not_traceable():
    toks = {t.text: t for t in tokenize("In 2024 step 3 of Atlas-7 and FY2024 sold 180 units")}
    assert not is_traceable(toks["2024"])
    assert not is_traceable(toks["3"])
    assert "7" not in toks  # part of a name
    assert "2024" in toks and all(t.text != "FY2024" for t in tokenize("FY2024"))
    assert is_traceable(toks["180"])


def test_sentences_keep_trailing_citations():
    text = "Revenue rose.[a3x9] Margin fell.[b2c4][c9d1] Done"
    spans = [text[a:b] for a, b in sentences(text)]
    assert spans == ["Revenue rose.[a3x9]", " Margin fell.[b2c4][c9d1]", " Done"]


def test_parse_calc_output():
    c = parse_calc_output("(72.6 - 44.0) / 44.0 * 100 = 65")
    assert c.expression == "(72.6 - 44.0) / 44.0 * 100" and c.value == 65
    assert parse_calc_output("Error: division by zero") is None


# ---------------------------------------------------------------------------
# Quote traces
# ---------------------------------------------------------------------------

def test_quote_trace_points_at_the_cited_passage():
    answer = "Revenue rose 65.0% to USD 72.6 million in FY2024.[a3x9]"
    prov = build_provenance(answer, [_src("a3x9", ANNUAL)])
    assert _texts(prov) == ["65.0%", "USD 72.6 million"]
    for t in prov["traces"]:
        assert answer[t["start"]:t["end"]] == t["text"]
        ev = t["evidence"]
        assert t["kind"] == "quote" and ev["cited"] and ev["match"] == "exact"
        assert ev["page_no"] == 4 and ev["heading"] == "Financial highlights"
        m0, m1 = ev["mark"]
        assert ev["quote"][m0:m1] == ev["found"]
        a0, a1 = ev["at"]
        assert ANNUAL[a0:a1] == ev["found"]
    assert prov["summary"] == {"numbers": 2, "traced": 2, "calculated": 0, "unsourced_statements": 0}


def test_table_cell_carries_header_row_and_column():
    answer = "APAC reached 18.4 million in FY2024.[a3x9]"
    prov = build_provenance(answer, [_src("a3x9", ANNUAL)])
    (t,) = prov["traces"]
    table = t["evidence"]["table"]
    assert table["header"] == ["Region", "FY2023", "FY2024"]
    assert table["row"] == ["APAC", "9.8", "18.4"]
    assert table["header"][table["col"]] == "FY2024"
    assert table["row_no"] == 2


def test_csv_chunk_row_numbers_follow_the_rows_label():
    grid = [["order_id", "region", "amount"]] + [[str(1000 + i), "APAC", f"{i * 1.5:.2f}"] for i in range(1, 121)]
    _, chunks = tabulate("orders.csv", None, grid)
    second = chunks[1]
    assert "(rows " in second
    first_row = int(second.split("(rows ")[1].split("-")[0])
    answer = f"Order {1000 + first_row + 2} was worth {(first_row + 2) * 1.5:.2f} USD.[k8m2]"
    prov = build_provenance(answer, [_src("k8m2", second, page_no=0, heading_path=[])])
    amount = next(t for t in prov["traces"] if t["text"].endswith(f"{(first_row + 2) * 1.5:.2f}"))
    table = amount["evidence"]["table"]
    assert table["header"][table["col"]] == "amount"
    assert table["row_no"] == first_row + 2
    assert table["row"][0] == str(1000 + first_row + 2)


def test_rounded_match_needs_a_more_precise_source():
    src = _src("q1w2", "Utilisation reached 64.96% in Q4.")
    prov = build_provenance("Utilisation was 65.0% in Q4.[q1w2]", [src])
    assert prov["traces"][0]["evidence"]["match"] == "rounded"
    # the reverse (answer more precise than the source) is not evidence
    prov = build_provenance("Utilisation was 64.96% in Q4.[q1w2]", [_src("q1w2", "Utilisation was 65.0%.")])
    assert prov["traces"] == []


def test_cited_source_is_preferred_then_other_sources_of_the_turn():
    a = _src("aaaa", "Backlog stood at 1,240 units.", document_id=1)
    b = _src("bbbb", "Backlog: 1,240 units at year end.", document_id=2)
    prov = build_provenance("Backlog was 1,240 units.[bbbb]", [a, b])
    assert prov["traces"][0]["evidence"]["source"] == "bbbb"
    prov = build_provenance("Backlog was 1,240 units.[zzzz]", [a, b])
    ev = prov["traces"][0]["evidence"]
    assert ev["source"] == "aaaa" and not ev["cited"]


def test_numbers_in_code_math_citations_and_links_are_ignored():
    answer = (
        "See [the report](https://x.io/q/2024/72.6) and $x = 72.6 \\times 2$.[a3x9]\n\n"
        "```python\nx = 72.6\n```\n"
    )
    prov = build_provenance(answer, [_src("a3x9", ANNUAL)])
    assert prov["traces"] == []


def test_dollar_amounts_are_money_not_math():
    # "$" before a digit is currency (the renderer escapes it), so these stay traceable
    answer = "APAC revenue grew from $44.0 million to $72.6 million.[a3x9]"
    prov = build_provenance(answer, [_src("a3x9", ANNUAL)])
    assert _texts(prov) == ["$44.0 million", "$72.6 million"]


# ---------------------------------------------------------------------------
# Calc traces
# ---------------------------------------------------------------------------

def test_calc_trace_lists_inputs_and_cross_check():
    answer = "Revenue grew 65% year on year.[a3x9]"
    prov = build_provenance(answer, [_src("a3x9", ANNUAL)], ["(72.6 - 44.0) / 44.0 * 100 = 65"])
    (t,) = prov["traces"]
    assert t["kind"] == "calc"
    calc = t["calc"]
    assert calc["result"] == "65"
    # "* 100" only scales to a percentage: it is not an input that needs a source
    assert [i["text"] for i in calc["inputs"]] == ["72.6", "44.0", "44.0"]
    assert calc["inputs"][0]["evidence"]["found"] == "USD 72.6 million"
    assert calc["check"]["found"] == "65.0%"
    assert prov["summary"]["calculated"] == 1


def test_scale_constants_are_not_calc_inputs():
    answer = "That is 46.2% of the region.[a3x9]"
    calcs = ["33.9 / 73.3 * 100 = 46.248294679"]
    prov = build_provenance(answer, [_src("a3x9", ANNUAL)], calcs)
    (t,) = [t for t in prov["traces"] if t["kind"] == "calc"]
    assert [i["text"] for i in t["calc"]["inputs"]] == ["33.9", "73.3"]


def test_ratio_result_can_be_shown_as_percent():
    prov = build_provenance("APAC is 25.3% of revenue.", [], ["18.4 / 72.6 = 0.25344352617"])
    (t,) = prov["traces"]
    assert t["kind"] == "calc" and t["calc"]["check"] is None


# ---------------------------------------------------------------------------
# Analysis blocks and unsourced statements
# ---------------------------------------------------------------------------

def test_analysis_block_is_reported_and_its_numbers_stay_traceable():
    answer = (
        "APAC reached 18.4 million.[a3x9]\n\n"
        "```analysis\nAt this pace APAC could pass 30 million by FY2026, ahead of EMEA's 33.9.\n```\n"
    )
    prov = build_provenance(answer, [_src("a3x9", ANNUAL)])
    (block,) = prov["analysis_blocks"]
    assert answer[block["start"]:block["end"]].startswith("At this pace")
    inside = [t for t in prov["traces"] if t["in_analysis"]]
    assert [t["text"] for t in inside] == ["33.9"]
    assert prov["unsourced"] == []  # analysis is labelled, not "unsourced"
    assert prov["summary"]["unsourced_statements"] == 1


def test_uncited_sentence_with_unmatched_numbers_is_unsourced():
    answer = "Revenue was USD 72.6 million.[a3x9] Churn fell to 4.2% last year."
    prov = build_provenance(answer, [_src("a3x9", ANNUAL)])
    assert [u["text"] for u in prov["unsourced"]] == ["Churn fell to 4.2% last year."]
    assert prov["summary"]["unsourced_statements"] == 1


def test_offsets_survive_markdown_and_unicode():
    answer = "**Doanh thu** — tăng **65.0%**, đạt USD 72.6 million.[a3x9]\n\n| A | B |\n|---|---|\n| x | 41.2% |"
    prov = build_provenance(answer, [_src("a3x9", ANNUAL)])
    assert _texts(prov) == ["65.0%", "USD 72.6 million", "41.2%"]
    for t in prov["traces"]:
        assert answer[t["start"]:t["end"]] == t["text"]


def test_conflicting_units_or_currencies_are_not_evidence():
    src = _src("e5r6", "Margin was 72.6% and costs were EUR 44.0 million; capex $9.5m.")
    prov = build_provenance("Revenue was USD 72.6 million, costs USD 44.0 million, capex USD 9.5 million.[e5r6]", [src])
    assert _texts(prov) == ["USD 9.5 million"]  # $ and USD agree; % and EUR do not


def test_not_found_when_the_turn_searched_but_cites_nothing():
    from app.services.provenance import not_found_signal
    src = [_src("a3x9", ANNUAL)]
    assert not_found_signal("Revenue was USD 72.6 million.[a3x9]", src, ["revenue"]) is None
    assert not_found_signal("Hello! How can I help?", [], []) is None  # no search, no notice
    sig = not_found_signal("The documents do not say.", src, ["warranty terms", "warranty terms", " "])
    assert sig == {"searched": ["warranty terms"], "sources_seen": 1}
    # a citation id that is not a source of this turn does not count
    assert not_found_signal("It is 5 years.[zzzz]", src, ["warranty"])["sources_seen"] == 1


async def test_stream_endpoint_helper_adds_traces_and_not_found():
    from app.api.chat_agent import _answer_provenance

    class FakeDB:
        async def scalar(self, stmt):
            return 2  # documents still being indexed

    found = await _answer_provenance(FakeDB(), 1, {
        "answer": "Revenue grew 65% to USD 72.6 million.[a3x9]",
        "sources": [_src("a3x9", ANNUAL)],
        "calculations": ["(72.6 - 44.0) / 44.0 * 100 = 65"],
        "searched": ["revenue"],
    })
    assert [t["kind"] for t in found["traces"]] == ["calc", "quote"]
    assert "not_found" not in found

    missed = await _answer_provenance(FakeDB(), 1, {
        "answer": "Your documents do not mention warranty terms.",
        "sources": [], "searched": ["warranty terms"],
    })
    assert missed["not_found"] == {"searched": ["warranty terms"], "sources_seen": 0, "indexing_documents": 2}

    class BrokenDB:
        async def scalar(self, stmt):
            raise RuntimeError("db down")

    assert await _answer_provenance(BrokenDB(), 1, {"answer": "No.", "searched": ["x"]}) is None


def test_startup_schema_upgrade_tracks_the_alembic_head():
    """A fresh database is stamped with ALEMBIC_HEAD; it must be the real head,
    and the provenance column must be added on start-up too."""
    from pathlib import Path

    from alembic.config import Config
    from alembic.script import ScriptDirectory

    from app.core import schema_upgrade

    root = Path(__file__).resolve().parent.parent
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "alembic"))
    assert ScriptDirectory.from_config(cfg).get_current_head() == schema_upgrade.ALEMBIC_HEAD
    assert ("chat_messages", "provenance JSON") in schema_upgrade.ADDED_COLUMNS


def test_every_model_table_is_created_on_startup():
    """A table missing from both schema.sql and the start-up list would never
    be created in an existing database."""
    import re
    from pathlib import Path

    import app.models  # noqa: F401  (registers every model)
    from app.core import schema_upgrade
    from app.core.database import Base

    sql = (Path(__file__).resolve().parent.parent / "app" / "schema.sql").read_text()
    created = set(re.findall(r"CREATE TABLE public\.(\w+)", sql)) | {t.name for t in schema_upgrade.startup_tables()}
    assert set(Base.metadata.tables) - created == set()


async def test_startup_stamps_existing_databases_with_the_head(pg_sessionmaker):
    from sqlalchemy import text

    from app.core import schema_upgrade

    async with pg_sessionmaker() as db:
        conn = await db.connection()
        await conn.execute(text("CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(32) PRIMARY KEY)"))
        await conn.execute(text("DELETE FROM alembic_version"))
        await conn.execute(text("INSERT INTO alembic_version VALUES ('9b3f1c7d2e40')"))
        await schema_upgrade.stamp_head(conn)
        assert (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalars().all() == [
            schema_upgrade.ALEMBIC_HEAD]
        await schema_upgrade.stamp_head(conn)   # idempotent
        assert (await conn.execute(text("SELECT count(*) FROM alembic_version"))).scalar() == 1
        await conn.execute(text("DROP TABLE alembic_version"))
        await db.commit()


async def test_startup_brings_a_pre_catalog_database_up_to_date(pg_sessionmaker):
    """A database from before F5: no catalog tables, no catalog columns. The
    start-up path (create missing tables in order, then upgrade) adds them,
    with their foreign keys, and can run again."""
    from sqlalchemy import inspect, text

    from app.core import schema_upgrade

    async def shape(conn):
        def read(sync):
            i = inspect(sync)
            tables = set(i.get_table_names())
            cols = {t: {c["name"] for c in i.get_columns(t)} for t in ("skills", "mcp_servers")}
            fks = {t: {(f["constrained_columns"][0], f["referred_table"]) for f in i.get_foreign_keys(t)}
                   for t in ("skills", "mcp_servers")}
            return tables, cols, fks
        return await conn.run_sync(read)

    async with pg_sessionmaker() as db:
        conn = await db.connection()
        try:
            await conn.execute(text("ALTER TABLE skills DROP COLUMN IF EXISTS catalog_item_id, "
                                    "DROP COLUMN IF EXISTS catalog_version_id, DROP COLUMN IF EXISTS catalog_hash"))
            await conn.execute(text("ALTER TABLE mcp_servers DROP COLUMN IF EXISTS catalog_item_id"))
            await conn.execute(text("DROP TABLE IF EXISTS catalog_versions, catalog_items"))
            tables, cols, _ = await shape(conn)
            assert "catalog_items" not in tables and "catalog_hash" not in cols["skills"]
        finally:
            for _ in range(2):                         # idempotent
                for table in schema_upgrade.startup_tables():
                    await conn.run_sync(lambda sync, t=table: t.create(sync, checkfirst=True))
                await schema_upgrade.upgrade(conn)
        tables, cols, fks = await shape(conn)
        assert {"catalog_items", "catalog_versions"} <= tables
        assert {"catalog_item_id", "catalog_version_id", "catalog_hash"} <= cols["skills"]
        assert "catalog_item_id" in cols["mcp_servers"]
        assert {("catalog_item_id", "catalog_items"), ("catalog_version_id", "catalog_versions")} <= fks["skills"]
        assert ("catalog_item_id", "catalog_items") in fks["mcp_servers"]
        await db.commit()


def test_startup_tables_come_after_the_tables_they_refer_to():
    """Start-up creates the tables one by one in list order; a table created
    before one it refers to fails on a database that has neither."""
    from app.core import schema_upgrade

    order = [t.name for t in schema_upgrade.startup_tables()]
    for i, table in enumerate(schema_upgrade.startup_tables()):
        for fk in table.foreign_keys:
            target = fk.column.table.name
            if target in order and target != table.name:
                assert order.index(target) < i, f"{table.name} is created before {target}"
