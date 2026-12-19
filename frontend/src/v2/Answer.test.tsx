// @vitest-environment jsdom
/** A request the provider rejected (U4): the answer says the model failed and
 *  why, offers a retry, and never claims the documents had no answer. */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { Answer } from "./Answer";
import type { Provenance, V2Message } from "./types";

afterEach(cleanup);

const prov = (over: Partial<Provenance> = {}): Provenance => ({
  version: 1, traces: [], analysis_blocks: [], unsourced: [],
  summary: { numbers: 0, traced: 0, calculated: 0, unsourced_statements: 0 }, ...over,
});

const msg = (over: Partial<V2Message> = {}): V2Message => ({
  key: "a1", role: "assistant", content: "", sources: [], images: [], provenance: null, steps: [], ...over,
});

const REASON = "model: claude-sonnet-4-5 was not found. It was retired on 2026-11-30.";
const failed = (over: Partial<V2Message> = {}) =>
  msg({
    content: `The model could not answer: ${REASON}`,
    provenance: prov({ model_error: { message: REASON, provider: "anthropic", model: "claude-sonnet-4-5" } }),
    ...over,
  });

const show = (m: V2Message, onRetry?: () => void) =>
  render(
    <MemoryRouter>
      <Answer msg={m} onRetry={onRetry} />
    </MemoryRouter>,
  );

describe("model failure", () => {
  it("names the model and gives the provider's reason", () => {
    show(failed());
    const alert = screen.getByRole("alert");
    expect(alert.textContent).toContain("Sonnet 4.5 could not answer");
    expect(alert.textContent).toContain(REASON);
    expect(alert.textContent).toContain("not your documents");
    expect(alert.textContent).toContain("Settings");
  });

  it("does not show the stored answer text twice or as an answer", () => {
    show(failed());
    expect(screen.queryByText(/^The model could not answer:/)).toBeNull();
    expect(screen.queryByLabelText("Copy with sources")).toBeNull();
  });

  it("never says the documents had no answer", () => {
    show(failed({ provenance: prov({ model_error: { message: REASON }, not_found: { searched: ["q"], sources_seen: 1 } }) }));
    expect(screen.queryByText(/Not found in your documents/)).toBeNull();
  });

  it("falls back to 'The model' when the model is unknown", () => {
    show(failed({ provenance: prov({ model_error: { message: "Connection refused." } }) }));
    expect(screen.getByRole("alert").textContent).toContain("The model could not answer");
  });

  it("shows a local model by its name", () => {
    show(failed({ provenance: prov({ model_error: { message: "x.", model: "qwen2.5:1.5b" } }) }));
    expect(screen.getByRole("alert").textContent).toContain("qwen2.5:1.5b could not answer");
  });

  it("offers a retry", async () => {
    const onRetry = vi.fn();
    show(failed(), onRetry);
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("has no retry button without a handler", () => {
    show(failed());
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  });

  it("is not shown while the answer is still streaming", () => {
    show(failed({ streaming: true }));
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("answers without a failure", () => {
  it("render the text with the copy action", () => {
    show(msg({ content: "Weekly rotation.", provenance: prov() }));
    expect(screen.getByText("Weekly rotation.")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByLabelText("Copy with sources")).toBeTruthy();
  });

  it("keep the not-found notice for a real miss", () => {
    show(msg({ content: "No answer.", provenance: prov({ not_found: { searched: ["on-call"], sources_seen: 2 } }) }));
    expect(screen.getByText(/Not found in your documents/)).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("safety refusal", () => {
  const declined = (category: string) =>
    msg({
      content: "The model declined to answer this request. Please rephrase your question.",
      provenance: prov({ declined: { category }, not_found: { searched: ["q"], sources_seen: 8 } }),
    });

  it("says the filter stopped it, with the category, and not that the documents lack the answer", () => {
    show(declined("reasoning_extraction"));
    const note = screen.getByRole("note");
    expect(note.textContent).toContain("safety filter stopped this answer (reasoning extraction)");
    expect(note.textContent).toContain("not a gap in your documents");
    expect(screen.queryByText(/Not found in your documents/)).toBeNull();
    expect(screen.getByText(/The model declined to answer/)).toBeTruthy();
  });

  it("leaves out an unknown category", () => {
    show(declined("unspecified"));
    expect(screen.getByRole("note").textContent).toContain("stopped this answer. This");
  });

  it("is not shown while streaming", () => {
    show({ ...declined("general_harms"), streaming: true });
    expect(screen.queryByText(/safety filter/)).toBeNull();
  });
});
