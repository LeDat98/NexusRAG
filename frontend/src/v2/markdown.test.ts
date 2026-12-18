import { describe, expect, it } from "vitest";
import { closeImages, repairTables, plainText } from "./markdown";

describe("closeImages", () => {
  it("turns an image cut off inside its alt text into a caption", () => {
    expect(closeImages("Text.\n\n![Bar chart of revenue by region [...]")).toBe("Text.\n\n*Image: Bar chart of revenue by region [...]*");
  });
  it("leaves complete images alone", () => {
    const md = "![Chart](/static/doc-images/kb_6/images/abc12345.png) after";
    expect(closeImages(md)).toBe(md);
  });
});

describe("repairTables", () => {
  it("adds an empty header to a table that starts mid-chunk", () => {
    expect(repairTables("| a | 1 |\n| b | 2 |")).toBe("| | |\n|---|---|\n| a | 1 |\n| b | 2 |");
  });
});

describe("closeImages without a URL", () => {
  it("drops the closing bracket of an alt text that has no link", () => {
    expect(closeImages("![Bar chart]")).toBe("*Image: Bar chart*");
  });
});

describe("plainText (08 §14): Markdown a person wrote, as one line", () => {
  it.each([
    ["  What was   APAC revenue\nin 2024? ", "What was APAC revenue in 2024?"],
    ["## Compare **Q3** and _Q4_\n\n- revenue\n- `gross margin`", "Compare Q3 and Q4 revenue gross margin"],
    ["> See [the memo](https://x.test/m) and ![chart](https://x.test/c.png)", "See the memo and chart"],
    ["1. ~~old~~ new\n2) [ ] check", "old new check"],
    ["- [x] done\n- [ ] open", "done open"],
    ["Explain this:\n```python\nprint(1)\n```", "Explain this:"],
    ["```\n\nSELECT * FROM t\n```", "SELECT * FROM t"],
    ["| Region | 2024 |\n|---|---:|\n| EU | 75.3 |", "Region 2024 EU 75.3"],
    ["snake_case_name and 2*3*4 stay", "snake_case_name and 2*3*4 stay"],
    ["$$x^2$$ costs $5 to $10", "x^2 costs $5 to $10"],
    ["__bold__ and *it*", "bold and it"],
    ["[wiki](https://w.test/Foo_(bar)) and [x](javascript:alert(1)) ok", "wiki and x ok"],
    ["![a (b)](https://w.test/p_(1).png) end", "a (b) end"],
    ["", ""],
  ])("%j → %j", (md, want) => {
    expect(plainText(md)).toBe(want);
  });
});
