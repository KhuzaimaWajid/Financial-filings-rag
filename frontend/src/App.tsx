import { useCallback, useEffect, useState } from "react";
import { ApiError, me } from "./api";
import { clearToken, loadToken, saveToken } from "./auth";
import { AuthForm } from "./components/AuthForm";
import { Workspace } from "./components/Workspace";
import type { TokenResponse, User } from "./types";

interface Session {
  token: string;
  user: User;
}

export function App() {
  const [session, setSession] = useState<Session | null>(null);
  const [checking, setChecking] = useState(() => loadToken() !== null);

  // Restore a saved login, but only if the server still accepts the token.
  useEffect(() => {
    const token = loadToken();
    if (!token) return;
    let cancelled = false;
    me(token)
      .then((user) => !cancelled && setSession({ token, user }))
      .catch((error) => {
        if (error instanceof ApiError && error.status === 401) clearToken();
      })
      .finally(() => !cancelled && setChecking(false));
    return () => {
      cancelled = true;
    };
  }, []);

  const signedIn = useCallback((response: TokenResponse) => {
    saveToken(response.access_token);
    setSession({ token: response.access_token, user: response.user });
  }, []);

  const signOut = useCallback(() => {
    clearToken();
    setSession(null);
  }, []);

  if (checking) return <main className="center"><p className="muted">Loading…</p></main>;
  if (!session) return <AuthForm onSignedIn={signedIn} />;
  return <Workspace token={session.token} user={session.user} onSignOut={signOut} />;
}
