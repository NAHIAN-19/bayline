import { QueryClientProvider, useQuery } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { z } from 'zod';
import { request } from '@/api/client';
import { session } from '@/api/session';
import { AppShell } from '@/components/AppShell';
import { fail, ok, testQueryClient, TOKEN_DATA } from '@/test/utils';
import { AuthProvider } from './AuthProvider';
import { LoginPage } from './LoginPage';
import { RequireAuth } from './RequireAuth';
import { RequireRole } from './RequireRole';

const fetchMock = vi.fn<typeof fetch>();

function Data() {
  const q = useQuery({ queryKey: ['x'], queryFn: () => request('/api/x', { schema: z.object({ v: z.string() }) }), retry: false });
  return <p>{q.isSuccess ? `data ${q.data.v}` : q.isError ? 'failed' : 'loading'}</p>;
}

function app(initial: string) {
  return render(
    <QueryClientProvider client={testQueryClient()}>
      <AuthProvider>
        <MemoryRouter initialEntries={[initial]}>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route element={<RequireAuth />}>
              <Route element={<AppShell />}>
                <Route index element={<Data />} />
                <Route path="account" element={<p>account page</p>} />
                <Route element={<RequireRole minimum="ADMIN" />}>
                  <Route path="admin" element={<p>admin page</p>} />
                </Route>
              </Route>
            </Route>
          </Routes>
        </MemoryRouter>
      </AuthProvider>
    </QueryClientProvider>,
  );
}

const refreshCalls = () => fetchMock.mock.calls.filter((c) => String(c[0]) === '/api/auth/refresh').length;
const as = (role: 'VIEWER' | 'OPERATOR' | 'ADMIN') => ({ ...TOKEN_DATA('t1'), user: { id: 1, email: 'u@example.com', role } });

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
  session.clear(null);
});
afterEach(() => {
  vi.unstubAllGlobals();
});

describe('a session that ends on the server', () => {
  it('lands on the sign-in screen with a clear message, after exactly one failed refresh (no loop)', async () => {
    let refreshes = 0;
    fetchMock.mockImplementation(async (input) => {
      if (String(input) === '/api/auth/refresh') {
        refreshes += 1;
        // first call is the boot-time restore; later calls must be refused (the account was deactivated)
        return refreshes === 1 ? ok(TOKEN_DATA('t1')) : fail(401, 'SESSION_EXPIRED');
      }
      return fail(401, 'UNAUTHENTICATED'); // what the backend sends for a revoked/deactivated session
    });
    app('/');
    await screen.findByText(/Your session expired or was ended/);
    expect(screen.getByRole('button', { name: 'Sign in' })).toBeTruthy();
    expect(refreshCalls()).toBe(2); // boot + one attempt after the 401, then it stops
    await new Promise((r) => setTimeout(r, 100));
    expect(refreshCalls()).toBe(2);
  });

  it('a session_revoked 401 goes straight to sign-in with the explicit message and no extra refresh', async () => {
    fetchMock.mockImplementation(async (input) => (String(input) === '/api/auth/refresh' ? ok(TOKEN_DATA('t1')) : fail(401, 'session_revoked')));
    app('/');
    await screen.findByText(/ended by the server/);
    expect(refreshCalls()).toBe(1);
  });

  it('after a password change the sign-in screen explains why', async () => {
    fetchMock.mockImplementation(async (input) => (String(input) === '/api/auth/refresh' ? ok(TOKEN_DATA('t1')) : ok({ v: 'ok' })));
    app('/');
    await screen.findByText('data ok');
    session.clear('password_changed');
    await screen.findByText(/password was changed and every device was signed out/);
  });
});

describe('navigation and role routes', () => {
  beforeEach(() => {
    fetchMock.mockImplementation(async (input) => (String(input) === '/api/auth/refresh' ? ok(as('OPERATOR')) : ok({ v: 'ok' })));
  });

  it('every role sees Console and Account; only an ADMIN sees Admin', async () => {
    app('/');
    await screen.findByText('data ok');
    expect(screen.getByRole('link', { name: 'Console' })).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Account' })).toBeTruthy();
    expect(screen.queryByRole('link', { name: 'Admin' })).toBeNull();
  });

  it('shows the Admin link to an ADMIN and renders the admin route', async () => {
    fetchMock.mockImplementation(async (input) => (String(input) === '/api/auth/refresh' ? ok(as('ADMIN')) : ok({ v: 'ok' })));
    app('/admin');
    await screen.findByText('admin page');
    expect(screen.getByRole('link', { name: 'Admin' })).toBeTruthy();
  });

  it.each(['VIEWER', 'OPERATOR'] as const)('redirects a %s away from /admin to the console', async (role) => {
    fetchMock.mockImplementation(async (input) => (String(input) === '/api/auth/refresh' ? ok(as(role)) : ok({ v: 'ok' })));
    app('/admin');
    await screen.findByText('data ok');
    expect(screen.queryByText('admin page')).toBeNull();
  });

  it('the Account route is open to every role', async () => {
    app('/account');
    await screen.findByText('account page');
  });

  it('Sign out still works from the header', async () => {
    fetchMock.mockImplementation(async (input) => (String(input) === '/api/auth/refresh' ? ok(as('VIEWER')) : ok({ v: 'ok' })));
    app('/');
    await screen.findByText('data ok');
    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Sign in' })).toBeTruthy());
  });
});
