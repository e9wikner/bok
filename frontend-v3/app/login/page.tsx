"use client";

import { useEffect, useState } from "react";
import { useAuth } from "@/hooks/useAuth";
import { arAvbrutet, passkeyPaslagen, passkeyStod } from "@/lib/passkey";
import { KeyRound, Shield } from "lucide-react";

export default function LoginPage() {
  const { login, loginWithPasskey } = useAuth();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  // Knappen visas bara när både webbläsaren (HTTPS, WebAuthn) och servern kan.
  const [passkey, setPasskey] = useState(false);

  useEffect(() => {
    if (!passkeyStod()) return;
    let aktiv = true;
    void passkeyPaslagen().then((pa) => aktiv && setPasskey(pa));
    return () => {
      aktiv = false;
    };
  }, []);

  const handlePasskey = async () => {
    setError(null);
    setLoading(true);
    try {
      await loginWithPasskey();
    } catch (err: unknown) {
      if (!arAvbrutet(err)) {
        setError(err instanceof Error ? err.message : "Inloggning med passkey misslyckades");
      }
    } finally {
      setLoading(false);
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      await login(username, password);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Inloggning misslyckades");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen flex items-center justify-center bg-background px-4">
      <div className="w-full max-w-sm space-y-6">
        {/* Logo */}
        <div className="flex flex-col items-center gap-2">
          <div className="h-12 w-12 rounded-xl bg-primary flex items-center justify-center">
            <Shield className="h-6 w-6 text-primary-foreground" />
          </div>
          <h1 className="text-2xl font-bold">BokAi</h1>
          <p className="text-sm text-muted-foreground">Logga in på ditt konto</p>
        </div>

        {/* Form */}
        <form onSubmit={handleSubmit} className="space-y-4">
          {error && (
            <div className="rounded-md bg-destructive/10 border border-destructive/30 px-4 py-3 text-sm text-destructive">
              {error}
            </div>
          )}

          <div className="space-y-1">
            <label className="text-sm font-medium" htmlFor="username">
              Användarnamn
            </label>
            <input
              id="username"
              type="text"
              autoComplete="username"
              required
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-ring"
              placeholder="admin"
            />
          </div>

          <div className="space-y-1">
            <label className="text-sm font-medium" htmlFor="password">
              Lösenord
            </label>
            <input
              id="password"
              type="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-ring"
              placeholder="••••••••"
            />
          </div>

          <button
            type="submit"
            disabled={loading}
            className="w-full rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground hover:bg-primary/90 disabled:opacity-50 transition-colors"
          >
            {loading ? "Loggar in…" : "Logga in"}
          </button>
        </form>

        {passkey && (
          <div className="space-y-4">
            <div className="flex items-center gap-3 text-xs text-muted-foreground">
              <div className="h-px flex-1 bg-border" />
              eller
              <div className="h-px flex-1 bg-border" />
            </div>
            <button
              type="button"
              onClick={() => void handlePasskey()}
              disabled={loading}
              className="w-full flex items-center justify-center gap-2 rounded-md border border-input px-4 py-2 text-sm font-medium hover:bg-accent disabled:opacity-50 transition-colors"
            >
              <KeyRound className="h-4 w-4" />
              Logga in med passkey
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
