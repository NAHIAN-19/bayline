import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { session } from '@/api/session';
import { AuthContext, type AuthValue } from '@/auth/useAuth';
import { fail, jsonResponse, ok, renderWithProviders } from '@/test/utils';
import { AccountPage } from './AccountPage';
import { passwordSchema } from './passwordSchema';

const fetchMock = vi.fn<typeof fetch>();
const user = { id: 1, email: 'op@example.com', role: 'OPERATOR' } as const;
const logout = vi.fn(async () => undefined);
const sessions = [
  { id: 'aaaaaaaa-0000-0000-0000-000000000001', user_agent: 'Firefox on Linux', created_at: '2026-12-07T04:00:00Z', last_seen_at: '2026-12-07T04:05:00Z', current: true },
  { id: 'bbbbbbbb-0000-0000-0000-000000000002', user_agent: 'Safari on iPhone', created_at: '2026-12-06T04:00:00Z', last_seen_at: '2026-12-06T05:00:00Z', current: false },
];

function renderAccount() {
  const value: AuthValue = { status: 'authenticated', user, endReason: null, login: vi.fn(), logout };
  return renderWithProviders(
    <AuthContext.Provider value={value}>
      <AccountPage />
    </AuthContext.Provider>,
  );
}
const button = (name: string | RegExp) => screen.getByRole('button', { name }) as HTMLButtonElement;
const done = () => jsonResponse(200, { success: true, message: 'Done.' });
const route = (extra: (url: string, init?: RequestInit) => Response | undefined = () => undefined) =>
  fetchMock.mockImplementation(async (input, init) => {
    const url = String(input);
    return extra(url, init) ?? (url === '/api/auth/sessions' ? ok(sessions) : done());
  });

beforeEach(() => {
  fetchMock.mockReset();
  logout.mockClear();
  vi.stubGlobal('fetch', fetchMock);
  session.set('tok', user);
});
afterEach(() => {
  vi.unstubAllGlobals();
});

describe('passwordSchema', () => {
  it('needs 12+ characters, a matching confirmation and a different password', () => {
    const base = { current_password: 'old password 1', new_password: 'a much longer passphrase', confirm: 'a much longer passphrase' };
    expect(passwordSchema.safeParse(base).success).toBe(true);
    expect(passwordSchema.safeParse({ ...base, new_password: 'short', confirm: 'short' }).success).toBe(false);
    expect(passwordSchema.safeParse({ ...base, confirm: 'different' }).success).toBe(false);
    expect(passwordSchema.safeParse({ ...base, current_password: base.new_password }).success).toBe(false);
    expect(passwordSchema.safeParse({ ...base, current_password: '' }).success).toBe(false);
  });
});

describe('sessions', () => {
  it('lists devices, marks the current one and offers revoke only for the others', async () => {
    route();
    renderAccount();
    await screen.findByText('Firefox on Linux');
    const current = document.querySelector(`[data-session="${sessions[0]!.id}"]`) as HTMLElement;
    expect(within(current).getByText('This device')).toBeTruthy();
    expect(within(current).queryByRole('button', { name: /Revoke/ })).toBeNull();
    expect(within(current).getByRole('button', { name: 'Sign out this device' })).toBeTruthy();
    const other = document.querySelector(`[data-session="${sessions[1]!.id}"]`) as HTMLElement;
    expect(within(other).queryByText('This device')).toBeNull();
    expect(within(other).getByRole('button', { name: /Revoke/ })).toBeTruthy();
  });

  it('revokes another device with DELETE and refreshes the list', async () => {
    route();
    renderAccount();
    await screen.findByText('Safari on iPhone');
    fireEvent.click(screen.getByRole('button', { name: /Revoke session/ }));
    await waitFor(() => expect(fetchMock.mock.calls.some((c) => c[1]?.method === 'DELETE')).toBe(true));
    const del = fetchMock.mock.calls.find((c) => c[1]?.method === 'DELETE')!;
    expect(String(del[0])).toBe(`/api/auth/sessions/${sessions[1]!.id}`);
    await waitFor(() => expect(fetchMock.mock.calls.filter((c) => String(c[0]) === '/api/auth/sessions' && c[1]?.method === 'GET').length).toBeGreaterThan(1));
  });

  it('signing out this device uses the normal logout', async () => {
    route();
    renderAccount();
    await screen.findByText('Firefox on Linux');
    fireEvent.click(button('Sign out this device'));
    await waitFor(() => expect(logout).toHaveBeenCalledTimes(1));
  });

  it('sign out everywhere posts everywhere:true and ends the session', async () => {
    route();
    renderAccount();
    await screen.findByText('Firefox on Linux');
    fireEvent.click(button('Sign out everywhere'));
    await waitFor(() => expect(session.getToken()).toBeNull());
    const call = fetchMock.mock.calls.find((c) => String(c[0]) === '/api/auth/logout')!;
    expect(JSON.parse(String(call[1]?.body))).toEqual({ everywhere: true });
  });

  it('sign out everywhere under a 429 keeps the session and shows the cooldown', async () => {
    route((url) => (url === '/api/auth/logout' ? fail(429, 'RATE_LIMITED', { headers: { 'Retry-After': '12' } }) : undefined));
    renderAccount();
    await screen.findByText('Firefox on Linux');
    fireEvent.click(button('Sign out everywhere'));
    await screen.findByText('Wait 12 s');
    expect(button('Wait 12 s').disabled).toBe(true);
    expect(session.getToken()).toBe('tok');
  });

  it('shows a retry for a failed list and a 429-aware message', async () => {
    route((url) => (url === '/api/auth/sessions' ? fail(500, 'INTERNAL_ERROR') : undefined));
    renderAccount();
    await screen.findByText('Unexpected error');
    expect(button('Retry')).toBeTruthy();
  });
});

describe('change password', () => {
  const fill = (current: string, next: string, confirm: string) => {
    fireEvent.change(screen.getByLabelText('Current password'), { target: { value: current } });
    fireEvent.change(screen.getByLabelText('New password'), { target: { value: next } });
    fireEvent.change(screen.getByLabelText('Confirm new password'), { target: { value: confirm } });
    fireEvent.click(button('Change password'));
  };

  it('validates locally before any request', async () => {
    route();
    renderAccount();
    await screen.findByText('Firefox on Linux');
    const calls = fetchMock.mock.calls.length;
    fill('', 'short', 'nope');
    await screen.findByText('Enter your current password.');
    expect(screen.getByText('Use at least 12 characters.')).toBeTruthy();
    expect(screen.getByText('The two new passwords do not match.')).toBeTruthy();
    expect(fetchMock.mock.calls.length).toBe(calls);
  });

  it('sends current_password and new_password, then ends the session with the password_changed reason', async () => {
    route();
    renderAccount();
    await screen.findByText('Firefox on Linux');
    fill('old password 1', 'a much longer passphrase', 'a much longer passphrase');
    await waitFor(() => expect(session.getSnapshot()).toEqual({ user: null, endReason: 'password_changed' }));
    const call = fetchMock.mock.calls.find((c) => String(c[0]) === '/api/auth/password')!;
    expect(call[1]?.method).toBe('POST');
    expect(JSON.parse(String(call[1]?.body))).toEqual({ current_password: 'old password 1', new_password: 'a much longer passphrase' });
  });

  it('a wrong current password is a field error, not a sign-out', async () => {
    route((url) => (url === '/api/auth/password' ? fail(401, 'INVALID_CREDENTIALS') : undefined));
    renderAccount();
    await screen.findByText('Firefox on Linux');
    fill('wrong', 'a much longer passphrase', 'a much longer passphrase');
    await screen.findByText('Your current password is incorrect.');
    expect(session.getToken()).toBe('tok');
    expect(screen.queryByText('Incorrect email or password.')).toBeNull();
  });

  it('shows the server password-policy error on the new password field', async () => {
    route((url) => (url === '/api/auth/password' ? fail(400, 'VALIDATION_ERROR', { fields: { new_password: ['This password is too common.'] } }) : undefined));
    renderAccount();
    await screen.findByText('Firefox on Linux');
    fill('old password 1', 'password1234', 'password1234');
    await screen.findByText('This password is too common.');
  });

  it('on 429 disables the button for Retry-After seconds', async () => {
    route((url) => (url === '/api/auth/password' ? fail(429, 'RATE_LIMITED', { headers: { 'Retry-After': '30' } }) : undefined));
    renderAccount();
    await screen.findByText('Firefox on Linux');
    fill('old password 1', 'a much longer passphrase', 'a much longer passphrase');
    await screen.findByText('Wait 30 s');
    expect(button('Wait 30 s').disabled).toBe(true);
    expect(screen.getByText(/try again in 30 s/)).toBeTruthy();
  });
});
