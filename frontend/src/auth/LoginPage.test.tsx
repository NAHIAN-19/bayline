import { act, fireEvent, render, screen } from '@testing-library/react';
import { QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '@/api/errors';
import { testQueryClient } from '@/test/utils';
import { LoginPage } from './LoginPage';
import { AuthContext, type AuthValue } from './useAuth';

function renderLogin(login: AuthValue['login'], status: AuthValue['status'] = 'anonymous', endReason: AuthValue['endReason'] = null) {
  const value: AuthValue = { status, user: null, endReason, login, logout: vi.fn() };
  return render(
    <QueryClientProvider client={testQueryClient()}>
      <AuthContext.Provider value={value}>
        <MemoryRouter initialEntries={[{ pathname: '/login', state: { from: '/?tab=audit' } }]}>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route path="/" element={<p>dashboard here</p>} />
          </Routes>
        </MemoryRouter>
      </AuthContext.Provider>
    </QueryClientProvider>,
  );
}

const fill = (email: string, password: string) => {
  fireEvent.change(screen.getByLabelText('Email'), { target: { value: email } });
  fireEvent.change(screen.getByLabelText('Password'), { target: { value: password } });
  fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));
};

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
});
afterEach(() => {
  vi.useRealTimers();
});

describe('LoginPage', () => {
  it('validates with zod before calling the API', async () => {
    const login = vi.fn();
    renderLogin(login);
    fill('not-an-email', '');
    await screen.findByText('Enter a valid email address.');
    expect(screen.getByText('Enter your password.')).toBeTruthy();
    expect(login).not.toHaveBeenCalled();
  });

  it('shows a plain message for INVALID_CREDENTIALS, never the server text', async () => {
    const login = vi.fn().mockRejectedValue(new ApiError({ status: 401, code: 'INVALID_CREDENTIALS', message: 'raw server text' }));
    renderLogin(login);
    fill('a@b.co', 'wrong');
    await screen.findByText('Incorrect email or password.');
    expect(screen.queryByText('raw server text')).toBeNull();
    expect(login).toHaveBeenCalledWith('a@b.co', 'wrong');
  });

  it('on RATE_LIMITED counts down from Retry-After and keeps the button disabled until then', async () => {
    const login = vi.fn().mockRejectedValue(new ApiError({ status: 429, code: 'RATE_LIMITED', message: '', retryAfter: 3 }));
    renderLogin(login);
    fill('a@b.co', 'pw');
    await screen.findByText(/try again in 3 s/);
    const button = screen.getByRole('button', { name: /Wait 3 s/ }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
    expect(screen.getByRole('button', { name: /Wait 2 s/ })).toBeTruthy();
    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
    const again = screen.getByRole('button', { name: 'Sign in' }) as HTMLButtonElement;
    expect(again.disabled).toBe(false);
  });

  it('redirects back to where the user came from once authenticated', () => {
    renderLogin(vi.fn(), 'authenticated');
    expect(screen.getByText('dashboard here')).toBeTruthy();
  });

  it('explains a revoked session, a password change, and says nothing after a plain sign-out', () => {
    const first = renderLogin(vi.fn(), 'anonymous', 'revoked');
    expect(screen.getByText(/ended by the server/)).toBeTruthy();
    first.unmount();
    const second = renderLogin(vi.fn(), 'anonymous', 'password_changed');
    expect(screen.getByText(/password was changed/)).toBeTruthy();
    second.unmount();
    renderLogin(vi.fn(), 'anonymous', 'signed_out');
    expect(screen.queryByRole('status')).toBeNull();
  });

  it('explains an expired session', () => {
    renderLogin(vi.fn(), 'anonymous', 'expired');
    expect(screen.getByText(/session expired/)).toBeTruthy();
  });
});
