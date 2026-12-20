"""Evidence-chart grammar: every form the renderer draws is accepted in
canonical form, and anything it cannot draw is turned into plain JSON."""

from __future__ import annotations

import json

import pytest

from app.services.charts import CHART_GUIDANCE, normalize_chart_blocks, validate_chart

WATERFALL = {
    "type": "waterfall", "title": "North America added the most", "subtitle": "Revenue bridge, M USD",
    "unit": "M USD", "x": ["2023", "NA", "EU", "APAC", "2024"],
    "series": [{"name": "Revenue", "data": [226.3, 40.2, -3.1, 28.6, 291.9]}],
    "totals": ["2023", "2024", "2025"], "sources": ["kid4"],
}


def test_analyst_forms_are_kept_in_canonical_form():
    spec = validate_chart(dict(WATERFALL, colour="red"))
    assert spec["totals"] == ["2023", "2024"]          # unknown total dropped
    assert "colour" not in spec and spec["subtitle"] == "Revenue bridge, M USD"

    slope = validate_chart({"type": "slope", "x": ["2023", "2024"], "highlight": "APAC",
                            "series": [{"name": "APAC", "data": [34.3, 36.6]}, {"name": "EU", "data": [37.3, 38.5]}]})
    assert slope["highlight"] == "APAC" and len(slope["series"]) == 2

    line = validate_chart({
        "type": "line", "x": ["Q1", "Q2", "Q3", "Q4"],
        "series": [{"name": "Revenue", "data": [1, 2, None, 4], "projected_from": "Q3"}],
        "annotations": [
            {"type": "line", "value": 3, "label": "Target"},
            {"type": "event", "x": "Q2", "label": "Launch"},
            {"type": "range", "from": "Q3", "to": "Q4", "label": "Forecast"},
            {"type": "point", "x": "Q4", "label": "Record"},
            {"type": "event", "x": "Q9", "label": "not on the axis"},
            {"type": "line", "value": "high", "label": "not a number"},
            {"type": "arrow", "label": "unknown"},
        ]})
    assert line["series"][0]["projected_from"] == "Q3"
    assert [a["type"] for a in line["annotations"]] == ["line", "event", "range", "point"]

    kpi = validate_chart({"type": "kpi", "items": [
        {"label": "Revenue", "value": 311.5, "unit": "M USD", "delta": 37.6, "delta_unit": "%",
         "delta_label": "vs 2023", "trend": [1, 2, 3], "good": "up"},
        {"label": "Churn", "value": 2.1, "good": "down", "trend": [1]}]})
    assert kpi["items"][0]["trend"] == [1, 2, 3] and "trend" not in kpi["items"][1]
    assert kpi["items"][1]["good"] == "down"

    scatter = validate_chart({"type": "scatter", "x_label": "Growth", "y_label": "Margin", "points": [
        {"label": "A", "x": 1, "y": 2, "size": 10, "group": "AMR"}, {"label": "B", "x": 3, "y": 1, "size": -1}]})
    assert scatter["points"][0]["group"] == "AMR" and "size" not in scatter["points"][1]

    heat = validate_chart({"type": "heatmap", "x": ["Q1", "Q2"],
                           "series": [{"name": f"r{i}", "data": [i, i + 1]} for i in range(10)]})
    assert len(heat["series"]) == 10


@pytest.mark.parametrize("spec", [
    {"type": "waterfall", "x": ["a", "b"], "series": [{"data": [1, 2]}, {"data": [1, 2]}]},
    {"type": "donut", "x": ["a", "b"], "series": [{"data": [1, -2]}]},
    {"type": "slope", "x": ["a", "b", "c"], "series": [{"data": [1, 2, 3]}]},
    {"type": "bar", "x": ["a"], "series": [{"data": [1]}] * 9},
    {"type": "heatmap", "x": [str(i) for i in range(32)], "series": [{"data": [1] * 32}]},
    {"type": "kpi", "items": []},
    {"type": "kpi", "items": [{"label": "x", "value": "12"}]},
    {"type": "scatter", "points": [{"x": 1, "y": 2}]},
    {"type": "scatter", "points": [{"x": 1, "y": True}, {"x": 2, "y": 3}]},
    {"type": "line", "x": ["a", "b"], "series": [{"data": [1, float("nan")]}]},
    {"type": "line", "x": ["a", "b"], "series": [{"data": [1, float("inf")]}]},
])
def test_undrawable_specs_are_rejected(spec):
    assert validate_chart(spec) is None


def test_nan_in_block_text_becomes_plain_json():
    text = '```chart\n{"type": "bar", "x": ["a"], "series": [{"data": [NaN]}]}\n```'
    out, n = normalize_chart_blocks(text)
    assert n == 0 and out.startswith("```json")


def test_guidance_example_is_itself_a_valid_chart():
    block = CHART_GUIDANCE.split("```chart\n", 1)[1].split("\n```", 1)[0]
    spec = validate_chart(json.loads(block))
    assert spec and spec["type"] == "waterfall" and spec["totals"] == ["2023", "2024"]
