/**
 * Authentication state (multi-user mode).
 *
 * The session token lives in localStorage with its expiry; a 401 from the API
 * clears it and the app falls back to the login screen. In single-user mode
 * (`mode: "none"`) none of this applies and every request is allowed.
 */
import { create } from "zustand";

export interface AuthUser {
  id: number | null;
  email: string;
  name: string;
  is_admin: boolean;
  auth_provider?: string;
  monthly_budget_usd?: number | null;
}

export interface AuthConfig {
  mode: "none" | "required";
  signup: boolean;
  first_user: boolean;
  oidc: { enabled: boolean; name: string };
}

const TOKEN_KEY = "nexusrag_session";

interface StoredSession {
  token: string;
  expiresAt: number; // epoch ms
}

export function readSession(): string | null {
  try {
    const raw = localStorage.getItem(TOKEN_KEY);
    if (!raw) return null;
    const s = JSON.parse(raw) as StoredSession;
    if (!s.token || Date.now() >= s.expiresAt) {
      localStorage.removeItem(TOKEN_KEY);
      return null;
    }
    return s.token;
  } catch {
    return null;
  }
}

function writeSession(token: string | null, expiresInSeconds = 12 * 3600) {
  try {
    if (token) {
      const s: StoredSession = { token, expiresAt: Date.now() + expiresInSeconds * 1000 };
      localStorage.setItem(TOKEN_KEY, JSON.stringify(s));
    } else {
      localStorage.removeItem(TOKEN_KEY);
    }
  } catch {
    /* storage unavailable */
  }
}

/** Payload of a JWT, without verifying it (the server does that). */
function jwtExpiry(token: string): number | null {
  try {
    const part = token.split(".")[1];
    const json = JSON.parse(atob(part.replace(/-/g, "+").replace(/_/g, "/")));
    return typeof json.exp === "number" ? json.exp : null;
  } catch {
    return null;
  }
}

interface AuthState {
  config: AuthConfig | null;
  user: AuthUser | null;
  token: string | null;
  setConfig: (c: AuthConfig) => void;
  setSession: (token: string, user: AuthUser | null, expiresIn?: number) => void;
  setUser: (u: AuthUser | null) => void;
  clear: () => void;
}

export const useAuthStore = create<AuthState>((set) => ({
  config: null,
  user: null,
  token: readSession(),
  setConfig: (config) => set({ config }),
  setSession: (token, user, expiresIn) => {
    const exp = jwtExpiry(token);
    const ttl = expiresIn ?? (exp ? exp - Math.floor(Date.now() / 1000) : undefined);
    writeSession(token, ttl);
    set({ token, user });
  },
  setUser: (user) => set({ user }),
  clear: () => {
    writeSession(null);
    set({ token: null, user: null });
  },
}));

/** Called by the API client on a 401. */
export function handleUnauthorized() {
  const { config, token, clear } = useAuthStore.getState();
  if (config?.mode === "required" && token) clear();
}

/** Takes `#auth_token=` / `#auth_error=` from the URL after an SSO redirect. */
export function consumeAuthFragment(): { token?: string; error?: string } {
  const hash = window.location.hash || "";
  const params = new URLSearchParams(hash.replace(/^#/, ""));
  const token = params.get("auth_token") || undefined;
  const error = params.get("auth_error") || undefined;
  if (token || error) {
    history.replaceState(null, "", window.location.pathname + window.location.search);
  }
  return { token, error };
}
