/**
 * The live side of notifications (08 §11): one stream for the whole shell.
 * A new notification refreshes the panel's lists, the documents of its
 * workspace when a document finished, and pops a toast unless the person
 * turned toasts off.
 */
import { useEffect, useRef } from "react";
import { useNavigate } from "react-router-dom";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { useAuthStore } from "@/stores/authStore";
import { qk } from "./data";
import { resolveLink, startNotifications, type Notification } from "./notify";
import { usePrefs } from "./prefs";

export interface ToastApi {
  (title: string, opts?: object): unknown;
  success: (title: string, opts?: object) => unknown;
  warning: (title: string, opts?: object) => unknown;
  error: (title: string, opts?: object) => unknown;
}

/** What one notification does on arrival; separate so tests can call it. */
export function onArrival(
  n: Notification,
  deps: { qc: QueryClient; toast: ToastApi; go: (to: string) => void; ws: number | null; fallbackWs: number | null },
) {
  void deps.qc.invalidateQueries({ queryKey: ["v2", "notifications"] });
  if (n.workspace_id && (n.kind === "ingest.done" || n.kind === "ingest.failed"))
    void deps.qc.invalidateQueries({ queryKey: qk.documents(n.workspace_id) });
  if (n.kind === "mcp.changed" && n.workspace_id) void deps.qc.invalidateQueries({ queryKey: qk.mcp(n.workspace_id) });
  if (n.kind === "budget") void deps.qc.invalidateQueries({ queryKey: ["v2", "budget"] });
  if (!usePrefs.getState().ui.toasts) return;
  const to = resolveLink(n.link, deps.ws, deps.fallbackWs);
  const opts = {
    id: `notification-${n.id}`,
    description: n.body ?? undefined,
    action: to ? { label: "Open", onClick: () => deps.go(to) } : undefined,
  };
  const fn = n.level === "error" ? deps.toast.error : n.level === "warning" ? deps.toast.warning : n.level === "success" ? deps.toast.success : deps.toast;
  fn(n.title, opts);
}

export function useLiveNotifications(ws: number | null, fallbackWs: number | null) {
  const qc = useQueryClient();
  const nav = useNavigate();
  const signedOut = useAuthStore((s) => s.config?.mode === "required" && !s.token);
  // the latest values, without restarting the stream when they change
  const ref = useRef({ ws, fallbackWs, nav });
  ref.current = { ws, fallbackWs, nav };
  useEffect(() => {
    if (signedOut) return;
    return startNotifications({
      onNotification: (n) =>
        onArrival(n, { qc, toast: toast as unknown as ToastApi, go: (to) => ref.current.nav(to), ws: ref.current.ws, fallbackWs: ref.current.fallbackWs }),
    });
  }, [qc, signedOut]);
}
