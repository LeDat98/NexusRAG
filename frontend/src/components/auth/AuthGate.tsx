/**
 * AuthGate — shows the app when the backend runs in single-user mode or the
 * user is signed in; otherwise the login screen (password and/or SSO).
 */
import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { Loader2, LogIn, ShieldCheck } from "lucide-react";
import { toast } from "sonner";
import { useQueryClient } from "@tanstack/react-query";
import { api, BASE_URL } from "@/lib/api";
import {
  consumeAuthFragment,
  useAuthStore,
  type AuthConfig,
  type AuthUser,
} from "@/stores/authStore";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

interface SessionOut {
  access_token: string;
  expires_in: number;
  user: AuthUser;
}

export function AuthGate({ children }: { children: ReactNode }) {
  const { config, token, user, setConfig, setSession, setUser, clear } = useAuthStore();
  const [loading, setLoading] = useState(true);
  const [ssoError, setSsoError] = useState<string | null>(null);
  const queryClient = useQueryClient();

  // Never show one user's cached data to the next: drop the cache on sign-out.
  useEffect(() => {
    if (!token) queryClient.clear();
  }, [token, queryClient]);

  // Load the auth configuration once; pick up an SSO redirect.
  useEffect(() => {
    const { token: ssoToken, error } = consumeAuthFragment();
    if (ssoToken) setSession(ssoToken, null);
    if (error) setSsoError(error);
    api
      .get<AuthConfig>("/auth/config")
      .then(setConfig)
      .catch(() => setConfig({ mode: "none", signup: false, first_user: false, oidc: { enabled: false, name: "" } }))
      .finally(() => setLoading(false));
  }, [setConfig, setSession]);

  // Resolve the signed-in user for a stored token.
  useEffect(() => {
    if (config?.mode !== "required" || !token || user) return;
    api
      .get<AuthUser>("/auth/me")
      .then(setUser)
      .catch(() => clear());
  }, [config, token, user, setUser, clear]);

  if (loading || !config) {
    return (
      <div className="h-screen flex items-center justify-center text-muted-foreground">
        <Loader2 className="w-5 h-5 animate-spin" />
      </div>
    );
  }
  if (config.mode === "none") return <>{children}</>;
  if (token && user) return <>{children}</>;
  if (token && !user) {
    return (
      <div className="h-screen flex items-center justify-center text-muted-foreground">
        <Loader2 className="w-5 h-5 animate-spin" />
      </div>
    );
  }
  return (
    <LoginScreen
      config={config}
      initialError={ssoError}
      onSession={(s) => setSession(s.access_token, s.user, s.expires_in)}
    />
  );
}

function LoginScreen({
  config,
  initialError,
  onSession,
}: {
  config: AuthConfig;
  initialError: string | null;
  onSession: (s: SessionOut) => void;
}) {
  const register = config.first_user;
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(initialError);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const session = await api.post<SessionOut>(register ? "/auth/register" : "/auth/login", {
        email,
        password,
        ...(register ? { name } : {}),
      });
      if (register) toast.success("Administrator account created");
      onSession(session);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign-in failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="h-screen flex items-center justify-center bg-background p-4">
      <div className="w-full max-w-sm rounded-xl border border-border bg-card p-6 shadow-sm space-y-5">
        <div className="space-y-1 text-center">
          <div className="mx-auto w-10 h-10 rounded-lg bg-primary/10 flex items-center justify-center">
            <ShieldCheck className="w-5 h-5 text-primary" />
          </div>
          <h1 className="text-lg font-semibold">NexusRAG</h1>
          <p className="text-sm text-muted-foreground">
            {register ? "Create the administrator account" : "Sign in to continue"}
          </p>
        </div>

        {config.oidc.enabled && !register && (
          <>
            <Button
              className="w-full"
              variant="outline"
              onClick={() => {
                window.location.href = `${BASE_URL}/auth/oidc/login`;
              }}
            >
              <LogIn className="w-4 h-4 mr-2" />
              Continue with {config.oidc.name || "SSO"}
            </Button>
            <div className="flex items-center gap-2 text-xs text-muted-foreground">
              <div className="h-px flex-1 bg-border" /> or <div className="h-px flex-1 bg-border" />
            </div>
          </>
        )}

        <form onSubmit={submit} className="space-y-3">
          {register && (
            <div className="space-y-1">
              <Label htmlFor="name">Name</Label>
              <Input id="name" value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" />
            </div>
          )}
          <div className="space-y-1">
            <Label htmlFor="email">E-mail</Label>
            <Input
              id="email"
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              autoComplete="username"
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor="password">Password</Label>
            <Input
              id="password"
              type="password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoComplete={register ? "new-password" : "current-password"}
            />
            {register && (
              <p className="text-xs text-muted-foreground">
                At least 10 characters, with letters and digits or symbols.
              </p>
            )}
          </div>
          {error && <p className="text-sm text-destructive">{error}</p>}
          <Button type="submit" className="w-full" disabled={busy}>
            {busy && <Loader2 className="w-4 h-4 mr-2 animate-spin" />}
            {register ? "Create account" : "Sign in"}
          </Button>
        </form>
      </div>
    </div>
  );
}
