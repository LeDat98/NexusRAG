import { describe, expect, it } from "vitest";
import { completionFor } from "./complete";

const SUGG = ["What was the operating margin in 2024?", "Why did Europe grow more slowly in 2024?"];

describe("completionFor", () => {
  it("offers the first suggestion on an empty composer", () => {
    expect(completionFor("", SUGG)).toEqual({ full: SUGG[0], rest: SUGG[0] });
  });
  it("completes a typed prefix, case-insensitively, keeping what was typed", () => {
    expect(completionFor("why d", SUGG)).toEqual({
      full: "why did Europe grow more slowly in 2024?",
      rest: "id Europe grow more slowly in 2024?",
    });
  });
  it("shows nothing when no suggestion matches, for blank text, or when already complete", () => {
    expect(completionFor("How many", SUGG)).toBeNull();
    expect(completionFor("   ", SUGG)).toBeNull();
    expect(completionFor(SUGG[1], SUGG)).toBeNull();
    expect(completionFor("", [])).toBeNull();
  });
});

describe("completionFor edge cases", () => {
  it("takes the first matching suggestion in the server's order", () => {
    const both = ["What was revenue in 2024?", "What was revenue in 2023?"];
    expect(completionFor("What was revenue in 202", both)?.full).toBe(both[0]);
  });
  it("matches Vietnamese case-insensitively and keeps the typed diacritics", () => {
    const s = ["Điều 12 quy định nghỉ phép năm thế nào?"];
    expect(completionFor("điều 1", s)).toEqual({ full: "điều 12 quy định nghỉ phép năm thế nào?", rest: "2 quy định nghỉ phép năm thế nào?" });
    expect(completionFor("dieu 1", s)).toBeNull();          // no accent folding: the ghost must match what is typed
  });
  it("respects spaces exactly, including a trailing one", () => {
    expect(completionFor("Why ", SUGG)?.rest).toBe("did Europe grow more slowly in 2024?");
    expect(completionFor("Why  did", SUGG)).toBeNull();
    expect(completionFor(" Why", SUGG)).toBeNull();
  });
  it("offers nothing once the text runs past every suggestion", () => {
    expect(completionFor(SUGG[0] + " and why", SUGG)).toBeNull();
  });
});
