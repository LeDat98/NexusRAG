import { describe, expect, it } from "vitest";
import { closeImages, repairTables } from "./markdown";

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
