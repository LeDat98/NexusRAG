/**
 * The model and effort of a chat: a button beside the answer mode. A pick
 * goes with the next question and the server remembers it for the chat; a
 * chat without one follows the workspace's setting, also when that changes.
 */
import { useQuery } from "@tanstack/react-query";
import { create } from "zustand";
import { ChevronDown, Cpu } from "lucide-react";
import { api } from "@/lib/api";
import { qk } from "./data";
import { newKey } from "./stream";
import type { Chat, Effort, Mode, ModelChoice, ModelOption, ModelOptions } from "./types";
import { fmtUsd, shortModel } from "./usage";
import { Ic, MenuButton } from "./ui";

export const EFFORT_LABEL: Record<Effort, string> = {
  low: "Low", medium: "Medium", high: "High", xhigh: "X-high", max: "Max",
};

export function useModels(ws: number) {
  return useQuery({
    queryKey: qk.models(ws),
    queryFn: () => api.get<ModelOptions>(`/workspaces/${ws}/models`),
    staleTime: 60_000,
    retry: false,
  });
}

/** Picks made on this page, by chat (stream.ts keys). */
interface Picks {
  by: Record<string, ModelChoice>;
  set: (key: string, c: ModelChoice) => void;
  /** A new chat got its id: its pick moves along, and the next new chat starts clean. */
  move: (from: string, to: string) => void;
}
export const usePicks = create<Picks>((set) => ({
  by: {},
  set: (key, c) => set((s) => ({ by: { ...s.by, [key]: c } })),
  move: (from, to) =>
    set((s) => {
      if (!s.by[from]) return s;
      const by = { ...s.by, [to]: s.by[from] };
      delete by[from];
      return { by };
    }),
}));

/** A choice as it can be used now: no model that is not allowed, no effort the model lacks. */
export function usable(c: ModelChoice, o: ModelOptions): { choice: ModelChoice; option: ModelOption | undefined } {
  const find = (m: string) => o.models.find((x) => x.model === m);
  const picked = c.model ? find(c.model) : undefined;
  const model = picked?.allowed ? c.model : null;
  const option = find(model ?? o.default_model);
  const effort = c.effort && option?.efforts.includes(c.effort) ? c.effort : null;
  return { choice: { model, effort }, option };
}

export function useModelChoice(ws: number, chatId: number | null, saved: Chat | null | undefined) {
  const key = chatId ? String(chatId) : newKey(ws);
  const pick = usePicks((s) => s.by[key]);
  const options = useModels(ws).data;
  const current = pick ?? { model: saved?.model ?? null, effort: saved?.effort ?? null };
  return {
    options,
    current: options ? usable(current, options).choice : current,
    /** What to send: nothing unless picked here, so the server keeps what the chat has. */
    picked: pick && options ? usable(pick, options).choice : pick,
    set: (c: ModelChoice) => usePicks.getState().set(key, c),
  };
}

/** The effort a question runs at in a mode; null when the model takes none. */
export function effortIn(mode: Mode, effort: Effort | null, option: ModelOption | undefined, o: ModelOptions): Effort | null {
  if (!option?.efforts.length) return null;
  if (mode === "Quick") return "low";
  const e = effort ?? (mode === "Research" ? o.research_effort : o.default_effort);
  if (option.efforts.includes(e)) return e;
  const order = Object.keys(EFFORT_LABEL); // the server steps down to a level the model has
  return option.efforts.filter((x) => order.indexOf(x) < order.indexOf(e)).pop() ?? option.efforts[0];
}

export function priceLine(m: Pick<ModelOption, "billing" | "price">): string {
  if (m.billing === "local") return "Runs locally, no charge";
  if (!m.price) return "Price not known";
  const usd = (x: number) => (x >= 0.1 ? `$${x.toFixed(2)}` : fmtUsd(x));
  return `${usd(m.price.input)} in · ${usd(m.price.output)} out per 1M tokens`;
}

export function ModelPicker({ options, current, mode, onChange, up }: {
  options: ModelOptions | undefined;
  current: ModelChoice;
  mode: Mode;
  onChange: (c: ModelChoice) => void;
  up?: boolean;
}) {
  if (!options) return null;
  const allowed = options.models.filter((m) => m.allowed);
  const option = options.models.find((m) => m.model === (current.model ?? options.default_model));
  if (!option || (allowed.length < 2 && !option.efforts.length)) return null; // nothing to choose
  const research = mode === "Research";
  const runs = research ? option.research_model : option.model;
  const level = effortIn(mode, current.effort, option, options);
  const pickEffort = (e: Effort) =>
    // the level both settings already give: follow them instead of fixing it
    onChange({ ...current, effort: e === options.default_effort && e === options.research_effort ? null : e });
  const pickModel = (m: ModelOption) =>
    onChange({
      model: m.model === options.default_model ? null : m.model,
      effort: current.effort && m.efforts.includes(current.effort) ? current.effort : null,
    });
  const name = shortModel(runs) + (level ? ` · ${EFFORT_LABEL[level]}` : "");
  return (
    <MenuButton
      className="btn ghost mdl"
      label={`Model: ${name}`}
      header="Model for this chat"
      width={320}
      up={up}
      items={allowed.map((m) => ({
        label: shortModel(m.model),
        desc: (m.model === options.default_model ? "Default · " : "") + priceLine(m),
        on: m.model === option.model,
        onSelect: () => pickModel(m),
      }))}
      footer={
        (option.efforts.length > 0 || runs !== option.model) && (
          <>
            {option.efforts.length > 0 && (
              <div role="group" aria-label="Effort">
                <div className="mhd">Effort</div>
                <div className="seg pol eff">
                  {option.efforts.map((e) => (
                    <button
                      key={e}
                      role="menuitemradio"
                      aria-checked={e === level}
                      className={e === level ? "on" : ""}
                      disabled={mode === "Quick"}
                      onClick={() => pickEffort(e)}
                    >
                      {EFFORT_LABEL[e]}
                    </button>
                  ))}
                </div>
              </div>
            )}
            <p className="mnote">
              {mode === "Quick"
                ? "Quick answers always run at low effort. Use Thorough or Research to choose."
                : runs !== option.model
                  ? `Research is planned and written by ${shortModel(runs)}.`
                  : "Higher effort thinks longer and costs more."}
            </p>
          </>
        )
      }
    >
      <Ic icon={Cpu} />
      <span className="mdn">{shortModel(runs)}</span>
      {level && <span className="t3 mde">{EFFORT_LABEL[level]}</span>}
      <Ic icon={ChevronDown} className="mdc" />
    </MenuButton>
  );
}
