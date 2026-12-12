/**
 * Personal preferences (08 §11), kept on the server so they follow the
 * person to another device. The shell loads them once into a small store;
 * components read the store, so they work (with the defaults) before the
 * answer arrives and in tests without a query client.
 */
import { useEffect } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { create } from "zustand";
import { api } from "@/lib/api";
import type { Mode } from "./types";

export interface UiPrefs {
  followups: boolean;
  tab_complete: boolean;
  usage_line: boolean;
  skill_offers: boolean;
  toasts: boolean;
  reasoning: boolean;
  default_mode: Mode;
}

export interface KindInfo {
  kind: string;
  label: string;
  description: string;
  who: string;
}

export interface Preferences {
  notify: Record<string, boolean>;
  ui: UiPrefs;
  kinds: KindInfo[];
}

/** Same defaults as the server (backend app/services/notifications.py UI_DEFAULTS). */
export const UI_DEFAULTS: UiPrefs = {
  followups: true,
  tab_complete: true,
  usage_line: true,
  skill_offers: true,
  toasts: true,
  reasoning: true,
  default_mode: "Thorough",
};

interface PrefsState {
  loaded: boolean;
  ui: UiPrefs;
  notify: Record<string, boolean>;
  kinds: KindInfo[];
  load: (p: Preferences) => void;
}

export const usePrefs = create<PrefsState>((set) => ({
  loaded: false,
  ui: UI_DEFAULTS,
  notify: {},
  kinds: [],
  load: (p) => set({ loaded: true, ui: { ...UI_DEFAULTS, ...p.ui }, notify: p.notify ?? {}, kinds: p.kinds ?? [] }),
}));

/** One UI preference. */
export function useUi<K extends keyof UiPrefs>(key: K): UiPrefs[K] {
  return usePrefs((s) => s.ui[key]);
}

/** A kind is on unless the person turned it off. */
export const kindOn = (notify: Record<string, boolean>, kind: string) => notify[kind] !== false;

export const prefsKey = ["me", "preferences"] as const;

/** Loads the preferences into the store (the shell calls it once). */
export function useLoadPreferences() {
  const load = usePrefs((s) => s.load);
  const q = useQuery({ queryKey: prefsKey, queryFn: () => api.get<Preferences>("/me/preferences"), staleTime: 5 * 60_000, retry: 1 });
  useEffect(() => {
    if (q.data) load(q.data);
  }, [q.data, load]);
  return q;
}

/** Saves a change; the store moves first and goes back if the server refuses. */
export function useSavePreferences() {
  const qc = useQueryClient();
  return async (patch: { ui?: Partial<UiPrefs>; notify?: Record<string, boolean> }) => {
    const before = usePrefs.getState();
    usePrefs.setState({
      ui: { ...before.ui, ...(patch.ui ?? {}) },
      notify: { ...before.notify, ...(patch.notify ?? {}) },
    });
    try {
      const p = await api.patch<Preferences>("/me/preferences", patch);
      usePrefs.getState().load(p);
      qc.setQueryData(prefsKey, p);
      return p;
    } catch (e) {
      usePrefs.setState({ ui: before.ui, notify: before.notify });
      throw e;
    }
  };
}
