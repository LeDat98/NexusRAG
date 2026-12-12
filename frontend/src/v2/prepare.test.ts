import { describe, expect, it } from "vitest";
import { fixMarkdown, prepareAnswer, splitAnalysis, trimPartialCite } from "./prepare";
import type { Provenance, Trace } from "./types";

const trace = (answer: string, text: string, id: string, from = 0): Trace => {
  const start = answer.indexOf(text, from);
  return {
    id, start, end: start + text.length, text, value: 0, unit: "", currency: "", in_analysis: false,
    kind: "quote",
    evidence: {
      source: "a3x9", document_id: 1, page_no: 3, heading: "", source_type: "vector", cited: true,
      match: "exact", found: text, quote: text, mark: [0, text.length], table: null,
    },
  };
};
const prov = (traces: Trace[]): Provenance => ({
  version: 1, traces, analysis_blocks: [], unsourced: [],
  summary: { numbers: traces.length, traced: traces.length, calculated: 0, unsourced_statements: 0 },
});
const known = (id: string) => ["a3x9", "b2c4", "IMG-p4f2"].includes(id);

describe("prepareAnswer", () => {
  it("wraps traced numbers and turns a run of citations into one chip", () => {
    const a = "Revenue rose **65.0%** to USD 72.6 million.[a3x9][b2c4]";
    const segs = prepareAnswer(a, prov([trace(a, "65.0%", "t1"), trace(a, "USD 72.6 million", "t2")]), known, "m1");
    expect(segs).toEqual([{
      kind: "md",
      text: "Revenue rose **[65.0%](#t:m1/t1)** to [USD 72.6 million](#t:m1/t2).[a3x9](#s:m1/a3x9.b2c4)",
    }]);
  });

  it("drops unknown citation ids and skips stale offsets", () => {
    const a = "Margin was 39.9%.[zzzz]";
    const stale = { ...trace(a, "39.9%", "t1"), start: 0, end: 5 };
    expect(prepareAnswer(a, prov([stale]), known)[0].text).toBe("Margin was 39.9%.");
  });

  it("leaves code, math and existing links alone", () => {
    const a = "See [report 2024](https://x.io/72.6) and `72.6`.\n\n```python\nx = 72.6 [a3x9]\n```\n";
    const t = trace(a, "72.6", "t1");
    expect(prepareAnswer(a, prov([t]), known)[0].text).toBe(a);
  });

  it("keeps numbers inside analysis blocks traceable and splits the block out", () => {
    const a = "APAC reached 18.4 million.[a3x9]\n\n```analysis\nIt could pass 30 million, ahead of 33.9.[a3x9]\n```\n";
    const segs = prepareAnswer(a, prov([trace(a, "18.4", "t1"), trace(a, "33.9", "t2")]), known, "m");
    expect(segs.map((s) => s.kind)).toEqual(["md", "analysis"]);
    expect(segs[1].text).toBe("It could pass 30 million, ahead of [33.9](#t:m/t2).[a3x9](#s:m/a3x9)");
  });
});

describe("splitAnalysis", () => {
  it("treats an unterminated fence (streaming) as analysis", () => {
    expect(splitAnalysis("Fact.\n\n```analysis\nPartial thought")).toEqual([
      { kind: "md", text: "Fact.\n\n" },
      { kind: "analysis", text: "Partial thought" },
    ]);
  });
});

describe("trimPartialCite", () => {
  it("hides a marker still being typed", () => {
    expect(trimPartialCite("USD 72.6 million[a3")).toBe("USD 72.6 million");
    expect(trimPartialCite("see [IMG-p4")).toBe("see ");
    expect(trimPartialCite("done.[a3x9]")).toBe("done.[a3x9]");
  });
});

describe("money and math", () => {
  it("keeps dollar amounts traceable and escapes them for the renderer", () => {
    const a = "Revenue grew from $44.0 million to $72.6 million.";
    const s = a.indexOf("$72.6 million");
    const prov = {
      version: 1,
      traces: [{ id: "t1", kind: "quote", start: s, end: s + 13, text: "$72.6 million" }],
      analysis_blocks: [], unsourced: [], summary: { numbers: 1, traced: 1, calculated: 0, unsourced_statements: 0 },
    } as unknown as Provenance;
    const [seg] = prepareAnswer(a, prov, () => true, "m");
    expect(seg.text).toBe("Revenue grew from \\$44.0 million to [\\$72.6 million](#t:m/t1).");
  });
  it("leaves real inline math alone", () => {
    expect(fixMarkdown("area $x^2$ costs $5")).toBe("area $x^2$ costs \\$5");
  });
});
