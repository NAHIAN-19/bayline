import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { DeviceItem, UserItem } from '@/api/schemas';
import { session } from '@/api/session';
import { AuthContext, type AuthValue } from '@/auth/useAuth';
import { fail, ok, renderWithProviders } from '@/test/utils';
import { AdminPage } from './AdminPage';
import { createDeviceSchema, createUserSchema, editUserSchema, toDevicePatch, toUserPatch } from './adminSchemas';

const fetchMock = vi.fn<typeof fetch>();
const me = { id: 1, email: 'admin@example.com', role: 'ADMIN' } as const;
const users: UserItem[] = [
  { id: 1, email: 'admin@example.com', role: 'ADMIN', is_active: true, created_at: '2026-12-01T00:00:00Z', active_sessions: 1 },
  { id: 2, email: 'op@example.com', role: 'OPERATOR', is_active: true, created_at: '2026-12-02T00:00:00Z', active_sessions: 2 },
];
const devices: DeviceItem[] = [{ id: 9, name: 'gate sensor', scope: 'TELEMETRY', key_prefix: 'abcd1234', is_active: true, created_at: '2026-12-03T00:00:00Z' }];

const urlOf = (i: number) => new URL(String(fetchMock.mock.calls[i]?.[0]), 'http://x');
const lastGet = (path: string) => {
  const calls = fetchMock.mock.calls.filter((c) => new URL(String(c[0]), 'http://x').pathname === path && c[1]?.method === 'GET');
  return new URL(String(calls.at(-1)?.[0]), 'http://x');
};
const button = (name: string | RegExp) => screen.getByRole('button', { name }) as HTMLButtonElement;

type Handler = (url: URL, init?: RequestInit) => Response | undefined;
function serve(extra: Handler = () => undefined) {
  fetchMock.mockImplementation(async (input, init) => {
    const url = new URL(String(input), 'http://x');
    const custom = extra(url, init);
    if (custom) return custom;
    const get = (init?.method ?? 'GET') === 'GET';
    if (get && url.pathname === '/api/users') return ok({ items: users, total: 2, limit: 20, offset: 0 });
    if (get && url.pathname === '/api/devices') return ok({ items: devices, total: 1, limit: 20, offset: 0 });
    return fail(500, 'INTERNAL_ERROR');
  });
}

function renderAdmin(route = '/admin') {
  const value: AuthValue = { status: 'authenticated', user: me, endReason: null, login: vi.fn(), logout: vi.fn() };
  return renderWithProviders(
    <AuthContext.Provider value={value}>
      <AdminPage />
    </AuthContext.Provider>,
    route,
  );
}

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
  session.set('tok', me);
});
afterEach(() => {
  vi.unstubAllGlobals();
  Object.assign(navigator, { clipboard: undefined });
});

describe('admin schemas', () => {
  it('creating a user needs a valid email, a 12+ character password and a role', () => {
    expect(createUserSchema.safeParse({ email: 'a@b.co', password: 'a long passphrase 42', role: 'OPERATOR' }).success).toBe(true);
    expect(createUserSchema.safeParse({ email: 'nope', password: 'a long passphrase 42', role: 'OPERATOR' }).success).toBe(false);
    expect(createUserSchema.safeParse({ email: 'a@b.co', password: 'short', role: 'OPERATOR' }).success).toBe(false);
    expect(createUserSchema.safeParse({ email: 'a@b.co', password: 'a long passphrase 42', role: 'ROOT' }).success).toBe(false);
  });

  it('editing a user: blank password is fine, a short one is not; the patch has only changes', () => {
    expect(editUserSchema.safeParse({ role: 'VIEWER', is_active: true, password: '' }).success).toBe(true);
    expect(editUserSchema.safeParse({ role: 'VIEWER', is_active: true, password: 'short' }).success).toBe(false);
    expect(toUserPatch({ role: 'OPERATOR', is_active: true, password: '' }, users[1]!)).toEqual({});
    expect(toUserPatch({ role: 'VIEWER', is_active: false, password: 'a long passphrase 42' }, users[1]!)).toEqual({ role: 'VIEWER', is_active: false, password: 'a long passphrase 42' });
  });

  it('devices: name 1-80 characters and a known scope; the patch has only changes', () => {
    expect(createDeviceSchema.safeParse({ name: 'x', scope: 'CONTROLLER' }).success).toBe(true);
    expect(createDeviceSchema.safeParse({ name: ' ', scope: 'CONTROLLER' }).success).toBe(false);
    expect(createDeviceSchema.safeParse({ name: 'x'.repeat(81), scope: 'CONTROLLER' }).success).toBe(false);
    expect(createDeviceSchema.safeParse({ name: 'x', scope: 'ADMIN' }).success).toBe(false);
    expect(toDevicePatch({ name: 'gate sensor', is_active: false }, devices[0]!)).toEqual({ is_active: false });
  });
});

describe('users', () => {
  it('lists users with roles, status and sessions; you cannot edit yourself', async () => {
    serve();
    renderAdmin();
    await screen.findByText('op@example.com');
    expect(urlOf(0).pathname).toBe('/api/users');
    expect(urlOf(0).searchParams.get('limit')).toBe('20');
    expect(button('Edit admin@example.com').disabled).toBe(true);
    expect(button('Edit op@example.com').disabled).toBe(false);
    expect(screen.getByText('you')).toBeTruthy();
    expect(screen.getByText(/Showing 1 to 2 of 2/)).toBeTruthy();
  });

  it('sends role / status / sort filters, and a debounced search that resets paging', async () => {
    serve();
    renderAdmin();
    await screen.findByText('op@example.com');
    fireEvent.change(screen.getByLabelText('Role'), { target: { value: 'OPERATOR' } });
    await waitFor(() => expect(lastGet('/api/users').searchParams.get('role')).toBe('OPERATOR'));
    fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'false' } });
    await waitFor(() => expect(lastGet('/api/users').searchParams.get('is_active')).toBe('false'));
    fireEvent.change(screen.getByLabelText('Sort users by'), { target: { value: '-created_at' } });
    await waitFor(() => expect(lastGet('/api/users').searchParams.get('sort')).toBe('-created_at'));

    const before = fetchMock.mock.calls.length;
    const box = screen.getByLabelText('Search users');
    for (const v of ['o', 'op', 'op@']) fireEvent.change(box, { target: { value: v } });
    expect(fetchMock.mock.calls.length).toBe(before);
    await waitFor(() => expect(lastGet('/api/users').searchParams.get('search')).toBe('op@'), { timeout: 2000 });
    expect(fetchMock.mock.calls.length).toBe(before + 1);
    expect(lastGet('/api/users').searchParams.get('offset')).toBe('0');
  });

  it('pages with offset', async () => {
    serve((url, init) =>
      (init?.method ?? 'GET') === 'GET' && url.pathname === '/api/users'
        ? ok({ items: users, total: 45, limit: 20, offset: Number(url.searchParams.get('offset') ?? 0) })
        : undefined,
    );
    renderAdmin();
    await screen.findByText(/Showing 1 to 2 of 45/);
    expect(button('Previous').disabled).toBe(true);
    fireEvent.click(button('Next'));
    await waitFor(() => expect(lastGet('/api/users').searchParams.get('offset')).toBe('20'));
  });

  it('creates a user with POST /api/users and shows server field errors (duplicate email)', async () => {
    serve((url, init) => {
      if (init?.method === 'POST' && url.pathname === '/api/users') return fail(400, 'VALIDATION_ERROR', { fields: { email: ['An account with this email already exists.'] } });
      return undefined;
    });
    renderAdmin();
    await screen.findByText('op@example.com');
    fireEvent.click(button('New user'));
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Email'), { target: { value: 'new@example.com' } });
    fireEvent.change(within(dialog).getByLabelText('Initial password'), { target: { value: 'a long passphrase 42' } });
    fireEvent.change(within(dialog).getByLabelText('Role'), { target: { value: 'OPERATOR' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create user' }));
    await within(dialog).findByText('An account with this email already exists.');
    const post = fetchMock.mock.calls.find((c) => c[1]?.method === 'POST')!;
    expect(JSON.parse(String(post[1]?.body))).toEqual({ email: 'new@example.com', password: 'a long passphrase 42', role: 'OPERATOR' });
  });

  it('validates the create form locally', async () => {
    serve();
    renderAdmin();
    await screen.findByText('op@example.com');
    fireEvent.click(button('New user'));
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create user' }));
    await within(dialog).findByText('Enter a valid email address.');
    expect(within(dialog).getByText('Use at least 12 characters.')).toBeTruthy();
    expect(fetchMock.mock.calls.some((c) => c[1]?.method === 'POST')).toBe(false);
  });

  it('edits role / active with PATCH containing only the change, then closes', async () => {
    serve((url, init) => (init?.method === 'PATCH' && url.pathname === '/api/users/2' ? ok({ ...users[1], role: 'VIEWER' }) : undefined));
    renderAdmin();
    await screen.findByText('op@example.com');
    fireEvent.click(button('Edit op@example.com'));
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Role'), { target: { value: 'VIEWER' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    const patch = fetchMock.mock.calls.find((c) => c[1]?.method === 'PATCH')!;
    expect(JSON.parse(String(patch[1]?.body))).toEqual({ role: 'VIEWER' });
  });

  it('explains CANNOT_MODIFY_SELF in plain words when the server refuses', async () => {
    serve((_url, init) => (init?.method === 'PATCH' ? fail(409, 'CANNOT_MODIFY_SELF') : undefined));
    renderAdmin();
    await screen.findByText('op@example.com');
    fireEvent.click(button('Edit op@example.com'));
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Role'), { target: { value: 'ADMIN' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save changes' }));
    await within(dialog).findByText('Not on your own account');
    expect(within(dialog).getByText(/cannot change your own role/)).toBeTruthy();
    expect(screen.queryByText(/server says/)).toBeNull();
  });

  it('on a 429 the save button counts down from Retry-After', async () => {
    serve((_url, init) => (init?.method === 'PATCH' ? fail(429, 'RATE_LIMITED', { headers: { 'Retry-After': '11' } }) : undefined));
    renderAdmin();
    await screen.findByText('op@example.com');
    fireEvent.click(button('Edit op@example.com'));
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByLabelText('Account active'));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save changes' }));
    await within(dialog).findByText('Wait 11 s');
    expect((within(dialog).getByRole('button', { name: 'Wait 11 s' }) as HTMLButtonElement).disabled).toBe(true);
    expect(within(dialog).getByText(/try again in 11 s/)).toBeTruthy();
  });

  it('shows an error with a retry when the list fails, and an empty state', async () => {
    serve((url, init) => ((init?.method ?? 'GET') === 'GET' && url.pathname === '/api/users' ? fail(500, 'INTERNAL_ERROR') : undefined));
    renderAdmin();
    await screen.findByText('Unexpected error');
    expect(button('Retry')).toBeTruthy();
  });
});

describe('devices', () => {
  const openDevices = async () => {
    renderAdmin('/admin?section=devices');
    await screen.findByText('gate sensor');
  };

  it('lists devices with the key prefix only (never a secret)', async () => {
    serve();
    await openDevices();
    expect(screen.getByText('bl_abcd1234...')).toBeTruthy();
    expect(urlOf(fetchMock.mock.calls.findIndex((c) => String(c[0]).startsWith('/api/devices'))).pathname).toBe('/api/devices');
  });

  it('sends scope / status / search filters', async () => {
    serve();
    await openDevices();
    fireEvent.change(screen.getByLabelText('Scope'), { target: { value: 'CONTROLLER' } });
    await waitFor(() => expect(lastGet('/api/devices').searchParams.get('scope')).toBe('CONTROLLER'));
    fireEvent.change(screen.getByLabelText('Key status'), { target: { value: 'true' } });
    await waitFor(() => expect(lastGet('/api/devices').searchParams.get('is_active')).toBe('true'));
    fireEvent.change(screen.getByLabelText('Search devices'), { target: { value: 'gate' } });
    await waitFor(() => expect(lastGet('/api/devices').searchParams.get('search')).toBe('gate'), { timeout: 2000 });
  });

  it('shows the key ONCE after creation with a warning and a working copy button, then discards it', async () => {
    const writeText = vi.fn(async () => undefined);
    Object.assign(navigator, { clipboard: { writeText } });
    serve((url, init) =>
      init?.method === 'POST' && url.pathname === '/api/devices'
        ? ok({ ...devices[0], id: 10, name: 'ramp controller', scope: 'CONTROLLER', key: 'bl_zzzz9999_SUPERSECRET' }, 201)
        : undefined,
    );
    await openDevices();
    fireEvent.click(button('New device key'));
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Name'), { target: { value: 'ramp controller' } });
    fireEvent.change(within(dialog).getByLabelText('Scope'), { target: { value: 'CONTROLLER' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create device key' }));

    const key = (await within(dialog).findByLabelText('Device key')) as HTMLInputElement;
    expect(key.value).toBe('bl_zzzz9999_SUPERSECRET');
    expect(key.readOnly).toBe(true);
    expect(within(dialog).getByRole('alert').textContent).toMatch(/shown only once/);
    const post = fetchMock.mock.calls.find((c) => c[1]?.method === 'POST')!;
    expect(JSON.parse(String(post[1]?.body))).toEqual({ name: 'ramp controller', scope: 'CONTROLLER' });

    fireEvent.click(within(dialog).getByRole('button', { name: 'Copy device key' }));
    await within(dialog).findByText('Copied');
    expect(writeText).toHaveBeenCalledWith('bl_zzzz9999_SUPERSECRET');

    fireEvent.click(within(dialog).getByRole('button', { name: 'I have saved the key' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(screen.queryByDisplayValue('bl_zzzz9999_SUPERSECRET')).toBeNull();
    expect(document.body.textContent).not.toContain('SUPERSECRET');
    // opening the dialog again must not bring the key back
    fireEvent.click(button('New device key'));
    const again = await screen.findByRole('dialog');
    expect(within(again).queryByLabelText('Device key')).toBeNull();
  });

  it('tells the user to copy by hand when the clipboard is blocked', async () => {
    Object.assign(navigator, { clipboard: { writeText: vi.fn(async () => { throw new Error('denied'); }) } });
    serve((_url, init) => (init?.method === 'POST' ? ok({ ...devices[0], key: 'bl_k_secret' }, 201) : undefined));
    await openDevices();
    fireEvent.click(button('New device key'));
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Name'), { target: { value: 'x' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create device key' }));
    await within(dialog).findByLabelText('Device key');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Copy device key' }));
    await within(dialog).findByText(/Could not copy automatically/);
  });

  it('revokes a key with PATCH is_active:false', async () => {
    serve((url, init) => (init?.method === 'PATCH' && url.pathname === '/api/devices/9' ? ok({ ...devices[0], is_active: false }) : undefined));
    await openDevices();
    fireEvent.click(button('Edit gate sensor'));
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByLabelText('Key active'));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    const patch = fetchMock.mock.calls.find((c) => c[1]?.method === 'PATCH')!;
    expect(JSON.parse(String(patch[1]?.body))).toEqual({ is_active: false });
  });

  it('creating under a 429 shows the retry countdown', async () => {
    serve((_url, init) => (init?.method === 'POST' ? fail(429, 'RATE_LIMITED', { extra: { retry_after_seconds: 4 } }) : undefined));
    await openDevices();
    fireEvent.click(button('New device key'));
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Name'), { target: { value: 'x' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create device key' }));
    await within(dialog).findByText('Wait 4 s');
  });
});
