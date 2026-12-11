/**
 * Feature flag for the v2 UI (docs/design/07_BUILD.md).
 *
 *   ?ui=v2        turn it on for this browser (kept in localStorage)
 *   ?ui=classic   turn it off again
 *   VITE_UI_V2=1  on by default for a build (a browser can still opt out)
 *
 * The classic screens stay reachable in v2 mode (/knowledge-bases/:id and
 * /admin) for what v2 does not cover yet, such as workspace settings.
 */
const KEY = "nexusrag_ui";

export function readUiFlag(): boolean {
  try {
    const q = new URLSearchParams(window.location.search).get("ui");
    if (q === "v2") localStorage.setItem(KEY, "v2");
    if (q === "classic") localStorage.setItem(KEY, "classic");
    const stored = localStorage.getItem(KEY);
    if (stored) return stored === "v2";
  } catch {
    /* storage unavailable */
  }
  return import.meta.env.VITE_UI_V2 === "1" || import.meta.env.VITE_UI_V2 === "true";
}

/** Switch UI and reload at the app root. */
export function switchUi(v2: boolean) {
  try {
    localStorage.setItem(KEY, v2 ? "v2" : "classic");
  } catch {
    /* storage unavailable */
  }
  window.location.assign("/");
}
