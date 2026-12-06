import type { User } from './schemas';

/**
 * The signed-in session. The access token lives in module memory ONLY: never localStorage, sessionStorage or a cookie
 * the page can read. A reload loses it on purpose; the HttpOnly refresh cookie restores it.
 */
export type EndReason =
  | 'expired' // refresh failed or the access token was refused: expired, revoked, or the account was deactivated
  | 'revoked' // the server explicitly said this sign-in was ended
  | 'password_changed' // we changed the password: the server ended every session
  | 'signed_out'
  | null;

interface SessionSnapshot {
  readonly user: User | null;
  readonly endReason: EndReason;
}

let accessToken: string | null = null;
let current: SessionSnapshot = { user: null, endReason: null };
const listeners = new Set<() => void>();

function publish(next: SessionSnapshot) {
  current = next;
  listeners.forEach((l) => l());
}

export const session = {
  getToken: (): string | null => accessToken,
  getSnapshot: (): SessionSnapshot => current,
  subscribe(listener: () => void): () => void {
    listeners.add(listener);
    return () => listeners.delete(listener);
  },
  set(token: string, user: User): void {
    accessToken = token;
    publish({ user, endReason: null });
  },
  clear(reason: EndReason = null): void {
    accessToken = null;
    publish({ user: null, endReason: reason });
  },
};
