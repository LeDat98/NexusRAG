/**
 * Prompt library helpers (08 §F2), shared by the composer, the palette and
 * the library page.
 */
import { create } from "zustand";
import type { PromptLibrary } from "./data";

/** Same key as the server (app.services.prompt_library.norm_key): case,
 *  diacritics, punctuation and spacing ignored. */
export function normKey(text: string): string {
  const folded = text.toLowerCase().normalize("NFD").replace(/đ/g, "d").replace(/\p{M}/gu, "");
  return (folded.match(/[\p{L}\p{N}_]+/gu) ?? []).join(" ");
}

/** Tab completions: the suggestions first (the ghost of an empty composer
 *  stays a suggested question), then saved prompts, then frequent questions;
 *  each text once. */
export function completionList(suggestions: readonly string[], lib: PromptLibrary | undefined): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const t of [...suggestions, ...(lib?.saved ?? []).map((p) => p.text), ...(lib?.frequent ?? []).map((f) => f.text)]) {
    const k = normKey(t);
    if (!k || seen.has(k)) continue;
    seen.add(k);
    out.push(t);
  }
  return out;
}

/** Text waiting to be put in the composer (from the palette or the library). */
interface DraftState {
  text: string | null;
  put: (text: string) => void;
  clear: () => void;
}

export const useDraft = create<DraftState>((set) => ({
  text: null,
  put: (text) => set({ text }),
  clear: () => set({ text: null }),
}));
