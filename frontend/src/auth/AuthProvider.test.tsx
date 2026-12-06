import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import { StrictMode } from 'react';
import { MemoryRouter, Route, Routes } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { session } from '@/api/session';
import { fail, ok, testQueryClient, TOKEN_DATA } from '@/test/utils';
import { AuthProvider } from './AuthProvider';
import { RequireAuth } from './RequireAuth';
import { useAuth } from './useAuth';

const fetchMock = vi.fn<typeof fetch>();

function Who() {
  const { user } = useAuth();
  return <p>signed in as {user?.email}</p>;
}

function app(strict: boolean) {
  const tree = (
    <QueryClientProvider client={testQueryClient()}>
      <AuthProvider>
        <MemoryRouter initialEntries={['/secret']}>
          <Routes>
            <Route path="/login" element={<p>login page</p>} />
            <Route element={<RequireAuth />}>
              <Route path="/secret" element={<Who />} />
            </Route>
          </Routes>
        </MemoryRouter>
      </AuthProvider>
    </QueryClientProvider>
  );
  return render(strict ? <StrictMode>{tree}</StrictMode> : tree);
}

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
  session.clear(null);
});
afterEach(() => {
  vi.unstubAllGlobals();
});

describe('session restore on load', () => {
  it('silently refreshes once from the cookie and shows the protected page', async () => {
    fetchMock.mockImplementation(async () => ok(TOKEN_DATA('t1')));
    app(false);
    await screen.findByText('signed in as op@example.com');
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(String(fetchMock.mock.calls[0]?.[0])).toBe('/api/auth/refresh');
    expect(session.getToken()).toBe('t1');
  });

  it('under React StrictMode (double effects) still sends only ONE refresh (tokens are single-use)', async () => {
    fetchMock.mockImplementation(async () => {
      await new Promise((r) => setTimeout(r, 10));
      return ok(TOKEN_DATA('t1'));
    });
    app(true);
    await screen.findByText('signed in as op@example.com');
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('redirects to /login when there is no valid refresh cookie, without an "expired" notice', async () => {
    fetchMock.mockImplementation(async () => fail(401, 'SESSION_EXPIRED'));
    app(false);
    await screen.findByText('login page');
    await waitFor(() => expect(session.getSnapshot().endReason).toBeNull());
  });

  it('shows the login page (not a crash) when the backend is unreachable at load', async () => {
    fetchMock.mockRejectedValue(new TypeError('offline'));
    app(false);
    await screen.findByText('login page');
  });
});
