// @vitest-environment jsdom
/** Model and effort of a chat: what the button shows, what a pick changes, what is sent. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { effortIn, ModelPicker, priceLine, usable, useModelChoice, usePicks } from "./ModelPicker";
import type { Chat, Effort, Mode, ModelOption, ModelOptions } from "./types";

vi.mock("@/lib/api", () => ({ api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() } }));

const ALL: Effort[] = ["low", "medium", "high", "xhigh", "max"];
const model = (m: string, over: Partial<ModelOption> = {}): ModelOption => ({
  model: m, provider: "anthropic", billing: "paid", price: { input: 2, output: 10 }, allowed: true, efforts: ALL,
  research_model: m, ...over,
});
const OPTIONS: ModelOptions = {
  provider: "anthropic", default_model: "claude-sonnet-5-5", server_model: "claude-sonnet-5-5",
  default_effort: "high", server_effort: "high", research_effort: "high",
  models: [
    model("claude-fable-5-2", { allowed: false }),
    model("claude-opus-5-6", { price: { input: 4, output: 20 } }),
    model("claude-sonnet-5-5"),
    model("claude-haiku-5-5", { research_model: "claude-sonnet-5-5" }),
    model("claude-haiku-4-5", { efforts: [] }),
  ],
};
const CHAT: Chat = { id: 7, workspace_id: 1, title: "t", title_source: "auto", created_at: "", updated_at: "",
  model: "claude-opus-5-6", effort: "max" };

let picked: unknown;
function Host({ mode, chatId, chat }: { mode: Mode; chatId: number | null; chat?: Chat }) {
  const m = useModelChoice(1, chatId, chat);
  picked = m.picked;
  return <div className="v2"><ModelPicker options={m.options} current={m.current} mode={mode} onChange={m.set} /></div>;
}
function show(mode: Mode = "Thorough", chatId: number | null = null, chat?: Chat, options: ModelOptions = OPTIONS) {
  vi.mocked(api.get).mockResolvedValue(options);
  const qc = new QueryClient();
  const ui = (md: Mode) => <QueryClientProvider client={qc}><Host mode={md} chatId={chatId} chat={chat} /></QueryClientProvider>;
  const r = render(ui(mode));
  return (md: Mode) => r.rerender(ui(md));
}
const button = () => screen.findByRole("button", { name: /^Model: / });
const label = async () => (await button()).getAttribute("aria-label");

beforeEach(() => usePicks.setState({ by: {} }));
afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe("ModelPicker", () => {
  it("shows the workspace's model and effort, and sends nothing until something is picked", async () => {
    show();
    expect(await label()).toBe("Model: Sonnet 5.5 · High");
    expect(picked).toBeUndefined();
  });

  it("offers only allowed models, with prices and the default marked", async () => {
    show();
    await userEvent.click(await button());
    const items = screen.getAllByRole("menuitem").map((x) => x.textContent);
    expect(items).toHaveLength(4);
    expect(items[0]).toBe("Opus 5.6$4.00 in · $20.00 out per 1M tokens");
    expect(items[1]).toMatch(/^Sonnet 5.5Default · /);
  });

  it("picks a model and an effort for the chat", async () => {
    show();
    await userEvent.click(await button());
    await userEvent.click(screen.getByRole("menuitem", { name: /Opus 5.6/ }));
    await userEvent.click(await button());
    const group = screen.getByRole("group", { name: "Effort" });
    await userEvent.click(within(group).getByRole("menuitemradio", { name: "Max" }));
    expect(within(group).getByRole("menuitemradio", { name: "Max" }).getAttribute("aria-checked")).toBe("true"); // still open
    expect(await label()).toBe("Model: Opus 5.6 · Max");
    expect(picked).toEqual({ model: "claude-opus-5-6", effort: "max" });
  });

  it("starts from what the chat remembers and can go back to the default", async () => {
    show("Thorough", 7, CHAT);
    expect(await label()).toBe("Model: Opus 5.6 · Max");
    expect(picked).toBeUndefined();
    await userEvent.click(await button());
    await userEvent.click(screen.getByRole("menuitem", { name: /Default ·/ }));
    expect(picked).toEqual({ model: null, effort: "max" });
  });

  it("has no effort for a model that takes none", async () => {
    show();
    await userEvent.click(await button());
    await userEvent.click(screen.getByRole("menuitem", { name: /Haiku 4.5/ }));
    expect(await label()).toBe("Model: Haiku 4.5");
    await userEvent.click(await button());
    expect(screen.queryByRole("group", { name: "Effort" })).toBeNull();
  });

  it("says that Quick runs at low effort, and names the research model", async () => {
    const set = show("Quick", 7, { ...CHAT, model: "claude-haiku-5-5", effort: null });
    expect(await label()).toBe("Model: Haiku 5.5 · Low");
    await userEvent.click(await button());
    expect((screen.getByRole("menuitemradio", { name: "Max" }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(/Quick answers always run at low effort/)).toBeTruthy();
    set("Research");
    expect(await label()).toBe("Model: Sonnet 5.5 · High");
    expect(screen.getByText("Research is planned and written by Sonnet 5.5.")).toBeTruthy();
  });

  it("is hidden when there is nothing to choose", async () => {
    show("Thorough", null, undefined, { ...OPTIONS, models: [model("claude-sonnet-5-5", { efforts: [] })] });
    await vi.waitFor(() => expect(api.get).toHaveBeenCalled());
    expect(screen.queryByRole("button")).toBeNull();
  });
});

describe("choices", () => {
  it("drops a model that is no longer allowed and an effort the model lacks", () => {
    expect(usable({ model: "claude-fable-5-2", effort: "max" }, OPTIONS).choice).toEqual({ model: null, effort: "max" });
    expect(usable({ model: "claude-haiku-4-5", effort: "max" }, OPTIONS).choice.effort).toBeNull();
  });
  it("steps an effort down to one the model has, like the server", () => {
    const m = model("claude-opus-4-6", { efforts: ["low", "medium", "high", "max"] });
    expect(effortIn("Thorough", null, m, { ...OPTIONS, default_effort: "xhigh" })).toBe("high");
  });
  it("a new chat's pick moves to its id; the next new chat starts clean", () => {
    const { set, move } = usePicks.getState();
    set("new:1", { model: "claude-opus-5-6", effort: null });
    move("new:1", "12");
    expect(usePicks.getState().by).toEqual({ "12": { model: "claude-opus-5-6", effort: null } });
  });
  it("never shows an unknown price as free", () => {
    expect(priceLine({ billing: "local", price: null })).toBe("Runs locally, no charge");
    expect(priceLine({ billing: "paid", price: { input: 0.1, output: 0.5 } })).toBe("$0.10 in · $0.50 out per 1M tokens");
    expect(priceLine({ billing: "unpriced", price: null })).toBe("Price not known");
  });
});
