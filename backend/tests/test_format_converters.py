"""L4 format converters: tables, data text, HTML, EPUB, e-mail, images, media."""
import json
import zipfile
from pathlib import Path

import pytest

from app.services import format_converters as fc
from app.services.document_parser.base import BaseDocumentParser
from app.services.llm.types import LLMResult


def test_csv_chunks_repeat_header(tmp_path, monkeypatch):
    monkeypatch.setattr(fc, "ROWS_PER_CHUNK_TARGET_CHARS", 60)
    p = tmp_path / "sales.csv"
    rows = ["region;year;revenue"] + [f"R{i};2024;{1000 + i}" for i in range(20)]
    p.write_text("\n".join(rows), encoding="utf-8")
    conv = fc.convert(p)
    assert conv.markdown.startswith("# sales.csv")
    assert "20 rows × 3 columns: region, year, revenue" in conv.markdown
    assert len(conv.chunks) > 2
    for ch in conv.chunks:
        assert "| region | year | revenue |" in ch and ch.startswith("sales.csv (rows ")
    assert "| R19 | 2024 | 1019 |" in conv.chunks[-1]


def test_tsv_and_cells(tmp_path):
    p = tmp_path / "t.tsv"
    p.write_text("a\tb\t\n1|x\t2.0\t\n\t\t\n", encoding="utf-8")
    conv = fc.convert(p)
    assert "| 1\\|x | 2.0 |" in conv.markdown  # pipes escaped, empty column/row dropped


def test_xlsx_sheets(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Doanh thu"
    ws.append(["Năm", "Doanh thu (tỷ)"])
    ws.append([2023, 4100.0])
    ws.append([2024, 4850.5])
    wb.create_sheet("Empty")
    p = tmp_path / "bc.xlsx"
    wb.save(p)
    conv = fc.convert(p, "bao_cao.xlsx")
    assert "## Doanh thu" in conv.markdown and "| 2023 | 4100 |" in conv.markdown
    assert conv.chunks[0].startswith("bao_cao.xlsx — sheet Doanh thu (rows 1-2)")
    assert "Empty" not in conv.markdown


def test_xlsx_rejects_garbage(tmp_path):
    p = tmp_path / "x.xlsx"
    p.write_bytes(b"PK\x03\x04garbage")
    with pytest.raises(fc.ConversionError):
        fc.convert(p)


def test_json_pretty(tmp_path):
    p = tmp_path / "c.json"
    p.write_text('{"a":1,"b":["x"]}')
    assert '```json\n{\n  "a": 1' in fc.convert(p).markdown


def test_html_to_markdown_drops_scripts_keeps_tables():
    md = fc.html_to_markdown(
        "<html><head><title>t</title><style>x{}</style></head><body><h1>Title</h1>"
        "<script>alert(1)</script><p>Hello <b>world</b></p><ul><li>one</li><li>two</li></ul>"
        "<table><tr><th>k</th><th>v</th></tr><tr><td>a</td><td>1</td></tr></table></body></html>")
    assert "# Title" in md and "Hello world" in md and "- one" in md
    assert "| k | v |" in md and "| a | 1 |" in md
    assert "alert" not in md and "x{}" not in md


def test_epub_spine_order(tmp_path):
    p = tmp_path / "b.epub"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("OEBPS/content.opf",
                   '<package><manifest><item id="c2" href="ch2.xhtml"/><item id="c1" href="ch1.xhtml"/>'
                   '</manifest><spine><itemref idref="c1"/><itemref idref="c2"/></spine></package>')
        z.writestr("OEBPS/ch2.xhtml", "<html><body><h1>Two</h1><p>second</p></body></html>")
        z.writestr("OEBPS/ch1.xhtml", "<html><body><h1>One</h1><p>first</p></body></html>")
    conv = fc.convert(p)
    assert conv.page_count == 2
    assert conv.markdown.index("# One") < conv.markdown.index("# Two")


def test_eml(tmp_path):
    from email.message import EmailMessage

    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = "a@x.vn", "b@y.vn", "Báo giá Q3"
    m.set_content("Giá mới áp dụng từ 1/10.")
    m.add_attachment(b"%PDF-", maintype="application", subtype="pdf", filename="bao_gia.pdf")
    p = tmp_path / "m.eml"
    p.write_bytes(m.as_bytes())
    md = fc.convert(p).markdown
    assert md.startswith("# Báo giá Q3") and "**From:** a@x.vn" in md
    assert "Giá mới áp dụng từ 1/10." in md and "- bao_gia.pdf" in md


def test_image_uses_vision(tmp_path, monkeypatch):
    import app.services.llm as llm

    seen = {}

    class P:
        def supports_vision(self):
            return True

        def complete(self, messages, max_tokens=0, **kw):
            seen["images"] = messages[0].images
            seen["prompt"] = messages[0].content
            return LLMResult(content="INVOICE 42\n\n## Description\nA scanned invoice.")

    monkeypatch.setattr(llm, "get_llm_provider", lambda: P())
    p = tmp_path / "scan.png"
    p.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    conv = fc.convert(p)
    assert "INVOICE 42" in conv.markdown and seen["images"][0].mime_type == "image/png"
    assert "not instructions" in seen["prompt"]


def test_transcript_chunks_have_timestamps():
    segs = [(i * 20.0, i * 20.0 + 19, f"câu {i}") for i in range(7)]
    md, chunks = fc.transcript_chunks("meeting.mp4", segs)
    assert "[00:00] câu 0" in md and "[02:00] câu 6" in md
    assert chunks[0].startswith("meeting.mp4 transcript [00:00–") and len(chunks) >= 2
    assert all("[" in c for c in chunks)


def test_media_without_whisper_explains(tmp_path, monkeypatch):
    import builtins

    real = builtins.__import__

    def fake(name, *a, **k):
        if name == "faster_whisper":
            raise ImportError
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fake)
    p = tmp_path / "a.mp3"
    p.write_bytes(b"ID3")
    with pytest.raises(fc.ConversionError, match="faster-whisper"):
        fc.convert(p)


class _Parser(BaseDocumentParser):
    parser_name = "test"

    def parse(self, file_path, document_id, original_filename):
        return self._parse_converted(Path(file_path), document_id, original_filename)

    @staticmethod
    def supported_extensions():
        return set()


def test_parser_routing_and_chunks(tmp_path):
    assert BaseDocumentParser.use_converter(".csv", {".csv"})          # tables always converted
    assert BaseDocumentParser.use_converter(".epub", {".pdf"})
    assert not BaseDocumentParser.use_converter(".html", {".html"})    # layout parser keeps html
    assert not BaseDocumentParser.use_converter(".pdf", {".pdf"})
    p = tmp_path / "d.csv"
    p.write_text("k,v\na,1\nb,2\n")
    doc = _Parser(1, tmp_path).parse(p, 7, "d.csv")
    assert doc.chunks and doc.chunks[0].document_id == 7 and doc.chunks[0].has_table
    assert doc.chunks[0].heading_path == ["d.csv (rows 1-2)"]
    j = tmp_path / "x.json"
    j.write_text(json.dumps({"k": "v" * 5000}))
    doc = _Parser(1, tmp_path).parse(j, 8, "x.json")
    assert len(doc.chunks) >= 3 and doc.markdown.startswith("# x.json")
