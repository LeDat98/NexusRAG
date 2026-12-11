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
