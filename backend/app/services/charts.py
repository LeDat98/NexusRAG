"""Evidence charts: the ```chart block grammar answers and reports may use.

The model writes a JSON spec in a fenced ``chart`` block. It is validated and
rewritten in canonical form here (unknown fields dropped, sizes capped); a
block that cannot be drawn becomes a plain ``json`` code block, so the reader
still sees it and nothing half-formed reaches the renderer.
"""

from __future__ import annotations

import json
import math
import re

CHART_TYPES = (
    "bar", "hbar", "stacked", "line", "area", "pie", "donut",
    "waterfall", "slope", "scatter", "heatmap", "kpi",
)
ANNOTATION_TYPES = ("line", "event", "range", "point")
_CHART_BLOCK_RE = re.compile(r"```chart[ \t]*\n(.*?)\n```", re.DOTALL)

CHART_GUIDANCE = """
## Charts
When numbers from the sources compare items, show a change, a trend or a \
breakdown, add one chart after the paragraph that discusses them, as a fenced \
```chart block of JSON that the interface draws. Choose the form by the job:
- bar: compare a few items · hbar: rank items (largest first; long names) · \
stacked: composition across categories
- line: trend over time (area: one magnitude over time) · slope: before → after \
for several items (x = the two periods, one series per item)
- waterfall: how a total moved from one value to another (x = start, drivers, \
end; "totals" lists the start and end labels; drivers are signed changes)
- scatter: two measures against each other ("points": [{"label", "x", "y", \
"size"?, "group"?}], "x_label", "y_label", "x_unit")
- heatmap: a grid (series = rows, x = columns) · donut: shares of one whole (≤ 6 parts)
- kpi: 2-4 headline figures ("items": [{"label", "value", "unit", "delta", \
"delta_unit", "delta_label", "good": "up"|"down", "trend": [...]}])
Fields: "title" states the takeaway as a short sentence ("Asia-Pacific grew \
fastest"), not a label; "subtitle" says what is plotted, the unit and period; \
"unit"; "x"; "series": [{"name", "data"}] (null for a missing value, \
"projected_from": the first x label that is an estimate); "highlight": the one \
x label or series the story is about (the rest is drawn in gray); \
"annotations" (at most 3): {"type": "line", "value", "label"} for a target or \
average, {"type": "event", "x", "label"}, {"type": "range", "from", "to", \
"label"}, {"type": "point", "x", "series"?, "label"}; "sources": the citation \
ids of the numbers.
```chart
{"type": "waterfall", "title": "Miền Bắc đóng góp nhiều nhất vào tăng trưởng", \
"subtitle": "Doanh thu 2023 → 2024, tỷ VNĐ", "unit": "tỷ VNĐ", \
"x": ["2023", "Miền Bắc", "Miền Trung", "Miền Nam", "2024"], \
"series": [{"name": "Doanh thu", "data": [4120, 410, -60, 380, 4850]}], \
"totals": ["2023", "2024"], "sources": ["a3x9"]}
```
Every value must come from the sources or a stated calculation over them; \
never invent or estimate data for a chart. At most one chart per finding, and \
none for one or two numbers that read fine in a sentence.
Craft:
- A report with several findings opens with one kpi chart of its 2-4 headline \
figures.
- A bar or hbar needs at least 3 items: compare two items over two periods with \
a slope, and put two numbers in a sentence.
- Use annotations to mark what the text points at: a target, a launch, the \
average, or the forecast period.
- Never put figures with different bases, periods or definitions on one axis.
"""

_STR_LIMITS = {"title": 200, "subtitle": 200, "unit": 40, "highlight": 80, "x_label": 60, "y_label": 60, "x_unit": 20}


def _num(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _s(v: object, limit: int) -> str:
    return "" if v is None else str(v)[:limit]


def _annotations(raw: object, x: list[str] | None) -> list[dict]:
    if not isinstance(raw, list):
        return []
    out = []
    for a in raw[:8]:
        if not isinstance(a, dict) or a.get("type") not in ANNOTATION_TYPES:
            continue
        ann: dict = {"type": a["type"], "label": _s(a.get("label"), 60)}
        if a["type"] == "line":
            if not _num(a.get("value")):
                continue
            ann["value"] = a["value"]
        elif a["type"] in ("event", "point"):
            ax = _s(a.get("x"), 60)
            if not ax or (x is not None and ax not in x):
                continue
            ann["x"] = ax
            if a.get("series"):
                ann["series"] = _s(a["series"], 60)
        else:  # range
            lo, hi = _s(a.get("from"), 60), _s(a.get("to"), 60)
            if not lo or not hi or (x is not None and (lo not in x or hi not in x)):
                continue
            ann["from"], ann["to"] = lo, hi
        out.append(ann)
    return out


def validate_chart(spec: object) -> dict | None:
    """Return a cleaned chart spec, or None when it cannot be drawn."""
    if not isinstance(spec, dict) or spec.get("type") not in CHART_TYPES:
        return None
    kind = spec["type"]
    out: dict = {"type": kind}
    for key in ("title", "subtitle", "unit", "highlight"):
        if spec.get(key):
            out[key] = _s(spec[key], _STR_LIMITS[key])
    if isinstance(spec.get("sources"), list):
        out["sources"] = [_s(s, 16) for s in spec["sources"] if s is not None][:20]

    if kind == "kpi":
        items = spec.get("items")
        if not isinstance(items, list) or not (1 <= len(items) <= 6):
            return None
        clean = []
        for it in items:
            if not isinstance(it, dict) or not _num(it.get("value")):
                return None
            item: dict = {"label": _s(it.get("label"), 60), "value": it["value"]}
            for key, limit in (("unit", 20), ("delta_unit", 12), ("delta_label", 40)):
                if it.get(key):
                    item[key] = _s(it[key], limit)
            if _num(it.get("delta")):
                item["delta"] = it["delta"]
            if it.get("good") in ("up", "down"):
                item["good"] = it["good"]
            trend = it.get("trend")
            if isinstance(trend, list) and len(trend) >= 2 and all(_num(v) for v in trend):
                item["trend"] = trend[-40:]
            clean.append(item)
        out["items"] = clean
        return out

    if kind == "scatter":
        points = spec.get("points")
        if not isinstance(points, list) or not (2 <= len(points) <= 300):
            return None
        clean = []
        for p in points:
            if not isinstance(p, dict) or not _num(p.get("x")) or not _num(p.get("y")):
                return None
            point: dict = {"label": _s(p.get("label"), 60), "x": p["x"], "y": p["y"]}
            if p.get("group"):
                point["group"] = _s(p["group"], 40)
            if _num(p.get("size")) and p["size"] >= 0:
                point["size"] = p["size"]
            clean.append(point)
        out["points"] = clean
        for key in ("x_label", "y_label", "x_unit"):
            if spec.get(key):
                out[key] = _s(spec[key], _STR_LIMITS[key])
        return out

    x = spec.get("x")
    series = spec.get("series")
    if not isinstance(x, list) or not (1 <= len(x) <= 60):
        return None
    if not isinstance(series, list) or not (1 <= len(series) <= 12):
        return None
    labels = [_s(v, 60) for v in x]
    clean_series = []
    for s in series:
        if not isinstance(s, dict) or not isinstance(s.get("data"), list) or len(s["data"]) != len(x):
            return None
        if not all(v is None or _num(v) for v in s["data"]):
            return None
        item = {"name": _s(s.get("name") or "", 60), "data": list(s["data"])}
        if s.get("projected_from") and _s(s["projected_from"], 60) in labels:
            item["projected_from"] = _s(s["projected_from"], 60)
        clean_series.append(item)
    n = len(clean_series)
    if kind in ("pie", "donut", "waterfall") and n != 1:
        return None
    if kind in ("pie", "donut") and any(v is not None and v < 0 for v in clean_series[0]["data"]):
        return None
    if kind == "slope" and len(x) != 2:
        return None
    if kind not in ("heatmap", "slope") and n > 8:
        return None
    if kind == "heatmap" and len(x) > 31:
        return None
    out["x"] = labels
    out["series"] = clean_series
    if kind == "waterfall" and isinstance(spec.get("totals"), list):
        out["totals"] = [t for t in (_s(v, 60) for v in spec["totals"]) if t in labels]
    if anns := _annotations(spec.get("annotations"), labels):
        out["annotations"] = anns
    return out


def normalize_chart_blocks(text: str) -> tuple[str, int]:
    """Rewrite valid chart blocks as canonical JSON; turn invalid ones into
    plain ``json`` code blocks. Returns ``(text, valid_chart_count)``."""
    count = 0

    def _sub(m: re.Match) -> str:
        nonlocal count
        try:
            spec = validate_chart(json.loads(m.group(1)))
        except (json.JSONDecodeError, ValueError, RecursionError):
            spec = None
        if spec is None:
            return "```json\n" + m.group(1) + "\n```"
        count += 1
        return "```chart\n" + json.dumps(spec, ensure_ascii=False) + "\n```"

    return _CHART_BLOCK_RE.sub(_sub, text), count
