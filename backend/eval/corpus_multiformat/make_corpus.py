"""Generate the multi-format eval corpus (a fictional coffee company).

    python eval/corpus_multiformat/make_corpus.py

Writes: board memo (PDF), sales workbook (XLSX), CFO e-mail (EML), price
list (PNG, text only readable by OCR) and a press release (HTML, served to a
web connector by the eval). Facts are spread so that answers need two or
more formats.
"""
from __future__ import annotations

from email.message import EmailMessage
from pathlib import Path

HERE = Path(__file__).resolve().parent


def pdf(lines: list[str]) -> bytes:
    """A one-page text PDF (Helvetica, ASCII)."""
    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    ops = ["BT", "/F1 12 Tf", "15 TL", "56 780 Td"]
    for i, line in enumerate(lines):
        if line.startswith("# "):
            ops += ["/F1 16 Tf", f"({esc(line[2:])}) Tj", "T*", "/F1 12 Tf"]
        else:
            ops += [f"({esc(line)}) Tj", "T*"]
    ops.append("ET")
    stream = "\n".join(ops).encode("latin-1")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for n, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{n} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


MEMO = [
    "# Orion Coffee Roasters - Board Memo, Q3 2024",
    "",
    "Prepared by: Mai Tran, CEO. Date: 14 October 2024.",
    "",
    "Results. Revenue for the third quarter of 2024 was USD 2.4 million,",
    "with a gross margin of 41 percent, up from 38 percent in Q2.",
    "",
    "Da Lat roastery. The board approved a second roastery in Da Lat.",
    "Construction starts in November 2024 and opening is planned for March 2025.",
    "",
    "Risks. Green coffee prices rose 22 percent year on year. The company",
    "has hedged 60 percent of its 2025 green coffee needs.",
]

EMAIL_BODY = """\
Dear Board members,

Ahead of the January meeting, three points from finance:

1. Online sales grew 30% from Q3 to Q4 2024 and are now our fastest-growing channel.
2. I propose a 5% price increase on all retail bags from 1 February 2025 to offset green coffee costs.
3. The final budget for the Da Lat roastery is USD 3.2 million, including equipment.

Best regards,
Linh Pham
Chief Financial Officer, Orion Coffee Roasters
"""

PRESS = """<!doctype html>
<html><head><title>Orion Coffee Roasters opens Da Lat roastery</title></head>
<body>
<h1>Orion Coffee Roasters opens its Da Lat roastery</h1>
<p><em>Press release - Da Lat, 18 March 2025</em></p>
<p>Orion Coffee Roasters today opened its second roastery in Da Lat, Lam Dong province.
The plant can roast 600 tonnes of coffee a year, doubling the company's capacity,
and created 45 new jobs in the region.</p>
<h2>About Orion</h2>
<p>Founded in 2016 in Ho Chi Minh City, Orion sells specialty coffee through its own cafes,
wholesale partners and its online shop.</p>
</body></html>
"""


def main() -> None:
    (HERE / "orion_board_memo_q3_2024.pdf").write_bytes(pdf(MEMO))

    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sales 2024"
    ws.append(["Channel", "Q1 (USD m)", "Q2 (USD m)", "Q3 (USD m)", "Q4 (USD m)"])
    for row in (["Retail", 0.95, 1.02, 1.10, 1.18], ["Wholesale", 0.70, 0.74, 0.80, 0.82],
                ["Online", 0.31, 0.40, 0.50, 0.65]):
        ws.append(row)
    hc = wb.create_sheet("Headcount")
    hc.append(["Department", "Employees (31 Dec 2024)"])
    for row in (["Cafes", 128], ["Roastery", 34], ["Logistics", 21], ["Office", 17]):
        hc.append(row)
    wb.save(HERE / "orion_sales_2024.xlsx")

    msg = EmailMessage()
    msg["From"] = "Linh Pham <cfo@orion-coffee.example>"
    msg["To"] = "board@orion-coffee.example"
    msg["Date"] = "Mon, 06 Jan 2025 09:12:00 +0700"
    msg["Subject"] = "Finance notes for the January board meeting"
    msg.set_content(EMAIL_BODY)
    (HERE / "cfo_email_jan_2025.eml").write_bytes(msg.as_bytes())

    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", (900, 360), "white")
    d = ImageDraw.Draw(img)
    big = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 34)
    font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 28)
    d.text((40, 30), "ORION COFFEE - RETAIL PRICE LIST 2025", fill="black", font=big)
    rows = [("House Blend 250g", "189,000 VND"), ("Single Origin Da Lat 250g", "249,000 VND"),
            ("Cold Brew Concentrate 1L", "210,000 VND")]
    for i, (name, price) in enumerate(rows):
        y = 120 + i * 60
        d.text((40, y), name, fill="black", font=font)
        d.text((640, y), price, fill="black", font=font)
    img.save(HERE / "orion_price_list_2025.png")

    (HERE / "press_release_dalat.html").write_text(PRESS, encoding="utf-8")


if __name__ == "__main__":
    main()
