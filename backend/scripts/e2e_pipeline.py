"""
End-to-end check of a running NexusRAG stack.

Creates a workspace, uploads a generated PDF (text + table + chart), processes
it through the ingestion queue, then asks the chat agent questions that need
the table, the chart (vision), the knowledge graph, no search at all, and an
answer that is not in the document.

    # API running (any LLM provider), Postgres + ChromaDB up:
    python scripts/e2e_pipeline.py [--base http://localhost:8080] [--keep]

Needs Pillow; weasyprint (installed with marker-pdf[full]) renders the PDF,
otherwise a Markdown file with the same content is uploaded.
Exit code 0 when every check passes.
"""
from __future__ import annotations

import argparse
import io
import json
import sys
import time

import httpx

REPORT = {
    "title": "Helios Robotics — Annual Report 2024",
    "overview": (
        "Helios Robotics builds autonomous warehouse robots. The company was founded in 2017 "
        "in Oslo by Ingrid Solberg and Marco Ferri. Its flagship product is the Atlas-7 picking "
        "robot, launched in March 2023. In 2024 Helios opened a second factory in Gdansk, Poland."
    ),
    "financials": (
        "Revenue grew 50% in 2024 to USD 87 million, driven by Atlas-7 deliveries to logistics "
        "customers such as NordFreight. Operating margin improved from 4.1% in 2023 to 9.8% in 2024."
    ),
    "table": [("Metric", "2023", "2024"), ("Revenue (USD m)", "58", "87"),
              ("Robots shipped", "310", "520"), ("Employees", "240", "365")],
    "outlook": (
        "For 2025 management targets revenue of USD 120 million and the launch of the Atlas-8 robot "
        "with a 30% faster picking rate. The main risk is supply of lidar sensors, sourced mostly "
        "from a single supplier, Vexel Optics."
    ),
    "chart": [(2022, 41), (2023, 58), (2024, 87)],
}

# (name, question, extra request fields, check(answer, complete_event) -> str | None)
SCENARIOS = [
    ("table", "How many robots did Helios ship in 2024 and how many employees did it have?", {},
     lambda a, c: None if "520" in a and "365" in a and c["sources"] else "expected 520 robots / 365 employees with sources"),
    ("chart", "Describe the revenue trend shown in the figure, with the numbers for each year.",
     {"enable_thinking": True},
     lambda a, c: None if all(v in a for v in ("41", "58", "87")) and c["image_refs"] else "expected 41/58/87 and an image ref"),
    ("knowledge-graph", "Who founded Helios Robotics, and what is the main supply-chain risk for 2025?", {},
     lambda a, c: None if "Solberg" in a and "Vexel" in a else "expected founders and Vexel Optics"),
    ("no-search", "Hi there!", {},
     lambda a, c: None if not c["sources"] else "greeting should not search"),
    ("not-in-docs", "What was Helios's revenue in 2019?", {},
     lambda a, c: None if any(w in a.lower() for w in ("not", "no ", "don't", "doesn't")) else "should say 2019 is not covered"),
]


def chart_png() -> bytes:
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (640, 400), "white")
    d = ImageDraw.Draw(img)
    d.text((180, 15), "Helios Robotics revenue by year (USD million)", fill="black")
    for i, (year, value) in enumerate(REPORT["chart"]):
        x, h = 120 + i * 170, value * 3.5
        d.rectangle([x, 360 - h, x + 90, 360], fill=(40, 90, 200))
        d.text((x + 25, 365), str(year), fill="black")
        d.text((x + 30, 340 - h), str(value), fill="black")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def build_document() -> tuple[str, bytes, str]:
    rows = "".join(
        "<tr>" + "".join(f"<{'th' if i == 0 else 'td'}>{c}</{'th' if i == 0 else 'td'}>" for c in r) + "</tr>"
        for i, r in enumerate(REPORT["table"])
    )
    try:
        import base64
        from weasyprint import HTML
        png = base64.b64encode(chart_png()).decode()
        html = f"""<html><body style='font-family:sans-serif'><h1>{REPORT['title']}</h1>
        <h2>1. Company overview</h2><p>{REPORT['overview']}</p>
        <h2>2. Financial results</h2><p>{REPORT['financials']}</p>
        <table border='1' cellpadding='4'>{rows}</table>
        <h2>3. Revenue trend</h2><p>Figure 1 shows revenue by year.</p>
        <img src='data:image/png;base64,{png}' width='480'/>
        <h2>4. Outlook</h2><p>{REPORT['outlook']}</p></body></html>"""
        return "helios_report_2024.pdf", HTML(string=html).write_pdf(), "application/pdf"
    except ImportError:
        table = "\n".join("| " + " | ".join(r) + " |" for r in REPORT["table"][:1]) + "\n|---|---|---|\n" + \
            "\n".join("| " + " | ".join(r) + " |" for r in REPORT["table"][1:])
        chart = ", ".join(f"{y}: {v}" for y, v in REPORT["chart"])
        md = (f"# {REPORT['title']}\n\n## 1. Company overview\n{REPORT['overview']}\n\n"
              f"## 2. Financial results\n{REPORT['financials']}\n\n{table}\n\n"
              f"## 3. Revenue trend\nFigure 1 (revenue by year, USD million): {chart}\n\n"
              f"## 4. Outlook\n{REPORT['outlook']}\n")
        print("weasyprint not installed: uploading Markdown (no image checks)")
        return "helios_report_2024.md", md.encode(), "text/markdown"


def chat(client: httpx.Client, ws: int, message: str, extra: dict) -> tuple[str, dict, dict]:
    counts: dict[str, int] = {}
    complete: dict = {}
    event = None
    with client.stream("POST", f"/rag/chat/{ws}/stream", json={"message": message, **extra}, timeout=300) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                counts[event] = counts.get(event, 0) + 1
                if event == "complete":
                    complete = json.loads(line[5:])
    return complete.get("answer", ""), complete, counts


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:8080")
    ap.add_argument("--keep", action="store_true", help="keep the workspace afterwards")
    ap.add_argument("--timeout", type=int, default=900, help="seconds to wait for ingestion")
    args = ap.parse_args()

    client = httpx.Client(base_url=args.base + "/api/v1", timeout=60)
    failures: list[str] = []
    ws = client.post("/workspaces", json={"name": f"e2e-{int(time.time())}", "kg_language": "English"}).json()["id"]
    try:
        name, data, mime = build_document()
        doc = client.post(f"/documents/upload/{ws}", files={"file": (name, data, mime)}).json()["id"]
        r = client.post(f"/rag/process/{doc}")
        r.raise_for_status()
        print(f"workspace={ws} document={doc}: {r.json()['message']}")
        if client.post(f"/rag/process/{doc}").status_code != 409:
            failures.append("second /process should be 409 while the job is active")

        deadline, job = time.time() + args.timeout, None
        while time.time() < deadline:
            job = client.get("/rag/jobs", params={"document_id": doc, "limit": 1}).json()["jobs"][0]
            if job["status"] in ("succeeded", "failed", "cancelled"):
                break
            time.sleep(5)
        info = client.get(f"/documents/{doc}").json()
        print(f"ingestion: job={job['status']} attempts={job['attempts']} chunks={info.get('chunk_count')} "
              f"images={info.get('image_count')} tables={info.get('table_count')} usage={job.get('usage')}")
        if job["status"] != "succeeded":
            print("ingestion failed:", job.get("error"))
            return 1
        graph = client.get(f"/rag/graph/{ws}").json()
        print(f"knowledge graph: {len(graph.get('nodes', []))} nodes, {len(graph.get('edges', []))} edges")

        for name, question, extra, check in SCENARIOS:
            if name == "chart" and mime != "application/pdf":
                check = lambda a, c: None if all(v in a for v in ("41", "58", "87")) else "expected 41/58/87"  # noqa: E731
            t = time.time()
            answer, complete, counts = chat(client, ws, question, extra)
            problem = check(answer, complete) if complete else "no complete event"
            status = "PASS" if problem is None else f"FAIL ({problem})"
            usage = complete.get("usage") or {}
            print(f"[{status}] {name} ({time.time() - t:.1f}s, ${usage.get('estimated_cost_usd', 0):.4f}) "
                  f"events={counts} | {answer[:140]!r}")
            if problem:
                failures.append(f"{name}: {problem}")
    finally:
        if not args.keep:
            client.delete(f"/workspaces/{ws}")

    print("ALL PASSED" if not failures else f"{len(failures)} FAILED: {failures}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
