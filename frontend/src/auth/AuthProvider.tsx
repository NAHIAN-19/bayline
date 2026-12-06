import { useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useMemo, useState, useSyncExternalStore, type ReactNode } from 'react';
import { postLogout, refreshSession } from '@/api/client';
import { api } from '@/api/endpoints';
import { session } from '@/api/session';
import { AuthContext, type AuthValue } from './useAuth';

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const snap = useSyncExternalStore(session.subscribe, session.getSnapshot);
  const [booted, setBooted] = useState(false);

  // Restore the session once on load from the HttpOnly refresh cookie. The refresh call is single-flight, so React
  // StrictMode's double-invoked effect shares one request instead of burning the single-use token twice.
  useEffect(() => {
    let cancelled = false;
    refreshSession()
      .catch(() => session.clear(null)) // not signed in (or offline): show the login page without an "expired" message
      .finally(() => {
        if (!cancelled) setBooted(true);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // Never leave one user's cached data around after the session ends.
  useEffect(
    () =>
      session.subscribe(() => {
        if (session.getSnapshot().user === null) queryClient.clear();
      }),
    [queryClient],
  );

  const login = useCallback(async (email: string, password: string) => {
    const token = await api.login(email, password);
    session.set(token.access, token.user);
  }, []);

  const logout = useCallback(async () => {
    await postLogout();
  }, []);

  const value = useMemo<AuthValue>(
    () => ({
      status: !booted ? 'loading' : snap.user ? 'authenticated' : 'anonymous',
      user: snap.user,
      endReason: snap.endReason,
      login,
      logout,
    }),
    [booted, snap, login, logout],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
