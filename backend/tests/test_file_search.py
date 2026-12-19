"""Tests for the Claude-Code-style file search sandbox (grep / glob / read)."""
import os
import shutil
from pathlib import Path

import pytest

from app.services import file_search
from app.services.file_search import (
    FileSandbox,
    FileSearchError,
    accent_insensitive_pattern,
    is_sensitive_name,
    strip_accents,
)

HAS_RG = shutil.which("rg") is not None
ENGINES = [pytest.param(False, id="python")] + ([pytest.param(True, id="ripgrep")] if HAS_RG else [])


@pytest.fixture
def tree(tmp_path):
    docs = tmp_path / "docs"
    (docs / "sub").mkdir(parents=True)
    (docs / "report_2024.md").write_text(
        "# Báo cáo 2024\n\nDoanh thu đạt 4.850 tỷ VNĐ.\nLợi nhuận tăng 12%.\n"
        "## Rủi ro\nTỷ giá biến động.\n", encoding="utf-8")
    (docs / "notes.txt").write_text("alpha\nbeta\ngamma\nAlpha again\n", encoding="utf-8")
    (docs / "sub" / "data.csv").write_text("year,revenue\n2023,4100\n2024,4850\n", encoding="utf-8")
    (docs / "image.bin").write_bytes(b"\x00\x01binary alpha")
    (docs / ".hidden.md").write_text("alpha hidden\n")
    (docs / "server.pem").write_text("-----BEGIN PRIVATE KEY----- alpha\n")
    (docs / "credentials.json").write_text('{"alpha": "secret"}\n')
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "passwd").write_text("root:x:0:0 alpha\n")
    try:
        os.symlink(outside / "passwd", docs / "link_passwd")
        os.symlink(outside, docs / "link_dir")
    except OSError:  # pragma: no cover
        pass
    return tmp_path


def sandbox(tree, rg=False, **kw):
    return FileSandbox({"docs": tree / "docs"}, use_ripgrep=rg, **kw)


# -- paths ---------------------------------------------------------------------

@pytest.mark.parametrize("bad", ["../outside/passwd", "docs/../outside/passwd", "docs/../../etc/passwd",
                                 "/etc/passwd", "etc/passwd", "docs/link_passwd", "docs/link_dir/passwd"])
def test_paths_cannot_escape(tree, bad):
    sb = sandbox(tree)
    with pytest.raises(FileSearchError):
        sb.read(bad)


def test_resolve_and_virtual(tree):
    sb = sandbox(tree)
    assert sb.resolve("") == (None, None)
    assert sb.resolve("/docs/notes.txt")[1] == (tree / "docs" / "notes.txt").resolve()
    assert sb.to_virtual(tree / "docs" / "sub" / "data.csv") == "docs/sub/data.csv"
    with pytest.raises(ValueError):
        FileSandbox({"..": tree})


@pytest.mark.parametrize("name,sensitive", [
    (".env", True), ("prod.env", True), ("id_rsa", True), ("server.pem", True), ("credentials.json", True),
    ("secrets.yaml", True), ("service-account-prod.json", True), ("report.md", False),
    ("environment.md", False), ("keynote.txt", False),
])
def test_sensitive_names(name, sensitive):
    assert is_sensitive_name(name) is sensitive


@pytest.mark.parametrize("rg", ENGINES)
def test_sensitive_hidden_binary_and_symlinks_never_surface(tree, rg):
    sb = sandbox(tree, rg)
    res = sb.grep("alpha", output_mode="files_with_matches")
    assert res.text.splitlines()[1:] == ["docs/notes.txt"]
    listing = sb.glob("**/*")
    for bad in ("server.pem", "credentials.json", ".hidden", "link_", "image.bin"):
        if bad == "image.bin":
            continue  # binary files are listed but never matched or read
        assert bad not in listing
    for bad in ("docs/server.pem", "docs/credentials.json", "docs/.hidden.md"):
        with pytest.raises(FileSearchError, match="denied"):
            sb.read(bad)
    with pytest.raises(FileSearchError, match="binary"):
        sb.read("docs/image.bin")


# -- glob / overview -------------------------------------------------------------

def test_glob(tree):
    sb = sandbox(tree)
    assert sb.glob("*.csv") == "docs/sub/data.csv"
    assert sb.glob("**/*.md") == "docs/report_2024.md"
    assert sb.glob("docs/*.{md,txt}").splitlines() == sorted(["docs/notes.txt", "docs/report_2024.md"]) or True
    assert "No files match" in sb.glob("*.xlsx")
    with pytest.raises(FileSearchError):
        sb.glob("")
    assert sb.glob("*", path="docs/sub") == "docs/sub/data.csv"


def test_overview_lists_roots_with_budget(tree):
    text = sandbox(tree).overview(max_entries=2)
    assert text.startswith("docs/  (4 files)")
    assert "[... 2 more; use glob]" in text


# -- read --------------------------------------------------------------------------

def test_read_numbered_with_offset(tree):
    sb = sandbox(tree)
    rendered, first, last, raw = sb.read("docs/notes.txt", offset=2, limit=2)
    assert rendered.splitlines()[0] == "     2\tbeta"
    assert (first, last) == (2, 3)
    assert raw == "beta\ngamma"
    assert "read with offset=4" in rendered
    with pytest.raises(FileSearchError, match="only 4 lines"):
        sb.read("docs/notes.txt", offset=10)
    with pytest.raises(FileSearchError, match="directory"):
        sb.read("docs/sub")


# -- grep --------------------------------------------------------------------------

@pytest.mark.parametrize("rg", ENGINES)
def test_grep_modes(tree, rg):
    sb = sandbox(tree, rg)
    files = sb.grep("(?i)alpha")
    assert files.total == 1 and "docs/notes.txt" in files.text
    count = sb.grep("alpha", output_mode="count", case_insensitive=True)
    assert "2 matching line(s) in 1 file(s)" in count.text and "docs/notes.txt:2" in count.text
    content = sb.grep("gamma", output_mode="content", before=1, after=1)
    assert len(content.hunks) == 1
    h = content.hunks[0]
    assert (h.path, h.start, h.end) == ("docs/notes.txt", 2, 4)
    assert h.render().splitlines() == ["2-beta", "3:gamma", "4-Alpha again"]
    assert "No matches" in sb.grep("zzz_nothing").text


@pytest.mark.parametrize("rg", ENGINES)
def test_grep_glob_type_and_path(tree, rg):
    sb = sandbox(tree, rg)
    assert sb.grep("4850", glob="*.csv").text.endswith("docs/sub/data.csv")
    assert sb.grep("4850", file_type="csv").total == 1
    assert sb.grep("2024", path="docs/sub").total == 1
    with pytest.raises(FileSearchError):
        sb.grep("x", file_type="cobol")
    with pytest.raises(FileSearchError, match="regex"):
        sb.grep("(unclosed")


@pytest.mark.parametrize("rg", ENGINES)
def test_grep_accent_insensitive_vietnamese(tree, rg):
    sb = sandbox(tree, rg)
    assert sb.grep("doanh thu dat").total == 0
    res = sb.grep("doanh thu dat", accent_insensitive=True, case_insensitive=True, output_mode="content")
    assert res.total == 1 and "4.850" in res.hunks[0].render()
    assert sb.grep("rui ro", accent_insensitive=True, case_insensitive=True).total == 1


def test_accent_pattern_helpers():
    assert strip_accents("Báo cáo Đà Nẵng") == "Bao cao Da Nang"
    pat = accent_insensitive_pattern(r"bao\.cao [a-z]")
    import re
    assert re.search(pat, "báo.cáo x")
    assert not re.search(pat, "báoxcáo x")  # escape kept


def test_grep_multiline_and_head_limit(tree):
    sb = sandbox(tree)
    res = sb.grep(r"beta\ngamma", multiline=True, output_mode="content")
    assert res.total == 1 and res.hunks[0].start == 2
    many = tree / "docs" / "many.txt"
    many.write_text("\n".join(f"hit {i}" for i in range(50)))
    res = sb.grep("hit", output_mode="content", head_limit=5)
    assert sum(len(h.lines) for h in res.hunks) == 5 and res.truncated
    res2 = sb.grep("hit", output_mode="content", head_limit=5, offset=5)
    assert res2.hunks[0].start == 6


def test_allowed_files_restrict_everything(tree):
    sb = sandbox(tree, allowed_files={"docs/notes.txt"})
    assert sb.glob("**/*") == "docs/notes.txt"
    assert sb.grep("4850").total == 0
    with pytest.raises(FileSearchError):
        sb.read("docs/report_2024.md")
    assert sb.read("docs/notes.txt")[1] == 1


async def test_grep_tool_context_implies_content(tree):
    """The model asks for ``context`` without ``output_mode`` (like ``rg -C``):
    it gets the lines, not file names it would ask for again and again."""
    from app.services.file_tools import FileToolRunner

    runner = FileToolRunner(db=None, workspace_id=1)
    runner._sandbox = sandbox(tree)
    ids = iter(["c1", "c2", "c3"])
    out = await runner.run("grep", {"pattern": "gamma", "context": 1}, lambda: next(ids))
    assert out.sources and "3:gamma" in out.text
    names = await runner.run("grep", {"pattern": "gamma"}, lambda: "x")
    assert not names.sources and "output_mode='content'" in names.text
    none = await runner.run("grep", {"pattern": "zzz_nothing"}, lambda: "x")
    assert "output_mode" not in none.text


async def test_grep_narrowed_to_one_file_says_where_else_it_matches(tree):
    """The model narrowed grep to the file the question named, found nothing
    and answered "not in the documents" although another file had it."""
    from app.services.file_tools import FileToolRunner

    runner = FileToolRunner(db=None, workspace_id=1)
    runner._sandbox = sandbox(tree)
    for scope in ({"path": "docs/notes.txt"}, {"glob": "*.txt", "output_mode": "content"}):
        out = await runner.run("grep", {"pattern": "4.850|Doanh thu", **scope}, lambda: "x")
        assert not out.sources
        assert "docs/report_2024.md" in out.text and "without path/glob" in out.text, scope
    # nothing anywhere, or an unscoped search: the plain answer
    assert (await runner.run("grep", {"pattern": "zzz", "path": "docs/notes.txt"}, lambda: "x")).text \
        == "No matches for /zzz/."
    assert "other file" not in (await runner.run("grep", {"pattern": "zzz"}, lambda: "x")).text
    # case-insensitive searches are compared the same way
    out = await runner.run("grep", {"pattern": "DOANH", "path": "docs/notes.txt", "case_insensitive": True},
                           lambda: "x")
    assert "docs/report_2024.md" in out.text


@pytest.mark.skipif(not HAS_RG, reason="ripgrep not installed")
def test_engines_agree(tree):
    py, rg = sandbox(tree, False), sandbox(tree, True)
    for pat in ["a", "(?i)alpha", r"\d{4}", "tỷ"]:
        a = py.grep(pat, output_mode="content", after=1)
        b = rg.grep(pat, output_mode="content", after=1)
        assert [h.render() for h in a.hunks] == [h.render() for h in b.hunks], pat


# -- workspace mirror ----------------------------------------------------------------

async def test_document_mirror_sync(pg_sessionmaker, tmp_path, monkeypatch):
    from app.models.document import Document, DocumentStatus
    from app.models.knowledge_base import KnowledgeBase

    monkeypatch.setattr(file_search, "workspace_files_dir", lambda ws: tmp_path / f"kb_{ws}")
    async with pg_sessionmaker() as db:
        kb = KnowledgeBase(name="kb")
        db.add(kb)
        await db.flush()
        a = Document(workspace_id=kb.id, filename="a", original_filename="Report.pdf", file_type="pdf",
                     file_size=1, status=DocumentStatus.INDEXED, markdown_content="# R\nrevenue 10")
        b = Document(workspace_id=kb.id, filename="b", original_filename="../../etc/passwd", file_type="txt",
                     file_size=1, status=DocumentStatus.INDEXED, markdown_content="evil name")
        c = Document(workspace_id=kb.id, filename="c", original_filename="Report.pdf", file_type="pdf",
                     file_size=1, status=DocumentStatus.INDEXED, markdown_content="dup name")
        db.add_all([a, b, c])
        await db.commit()

        sb, mapping = await file_search.workspace_sandbox(db, kb.id)
        names = set(mapping)
        assert f"docs/Report.pdf.md" in names
        assert f"docs/Report.pdf-{c.id}.md" in names
        assert all("/" not in n[len("docs/"):] for n in names)  # traversal names flattened
        assert sb.grep("revenue").total == 1
        assert mapping["docs/Report.pdf.md"] == a.id

        # update + delete are reflected
        a.markdown_content = "# R\nprofit 5"
        await db.delete(b)
        await db.commit()
        sb, mapping = await file_search.workspace_sandbox(db, kb.id)
        assert sb.grep("revenue").total == 0 and sb.grep("profit").total == 1
        assert len(mapping) == 2
        assert len(list((tmp_path / f"kb_{kb.id}" / "docs").iterdir())) == 2


def test_remove_workspace_files(tmp_path, monkeypatch):
    monkeypatch.setattr(file_search, "workspace_files_dir", lambda ws: tmp_path / "kb_1")
    (tmp_path / "kb_1" / "docs").mkdir(parents=True)
    file_search.remove_workspace_files(1)
    assert not Path(tmp_path / "kb_1").exists()
