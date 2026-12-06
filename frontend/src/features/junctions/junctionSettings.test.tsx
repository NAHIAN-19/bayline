import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { session } from '@/api/session';
import { LiveView } from '@/features/dashboard/LiveView';
import { makeSnapshot } from '@/test/factories';
import { fail, ok, renderWithProviders } from '@/test/utils';
import { JunctionSettingsDialog } from './JunctionSettingsDialog';
import { junctionSettingsSchema, settingsDefaults, toUpdatePayload } from './junctionSettingsSchema';

const fetchMock = vi.fn<typeof fetch>();
const snapshot = makeSnapshot();

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
  session.set('tok', { id: 1, email: 'admin@example.com', role: 'ADMIN' });
});
afterEach(() => {
  vi.unstubAllGlobals();
});

describe('junctionSettingsSchema', () => {
  const ok0 = settingsDefaults(snapshot);
  const withTiming = (key: keyof typeof ok0.timings, v: string) => ({ ...ok0, timings: { ...ok0.timings, [key]: v } });

  it('accepts the current values and sends nothing when nothing changed', () => {
    expect(junctionSettingsSchema.safeParse(ok0).success).toBe(true);
    expect(toUpdatePayload(ok0, snapshot)).toEqual({});
  });

  it('builds a minimal PATCH body: only changed fields, timings nested', () => {
    const v = { ...withTiming('presence_max_seconds', '0'), name: ' Renamed ', controller_mode: 'MANUAL' as const };
    expect(toUpdatePayload(v, snapshot)).toEqual({ name: 'Renamed', controller_mode: 'MANUAL', timings: { presence_max_seconds: 0 } });
  });

  it.each([
    ['yellow below the safety minimum', withTiming('yellow_seconds', '4')],
    ['all red below the safety minimum', withTiming('all_red_seconds', '1')],
    ['ghost expiry between 1 and 59', withTiming('presence_max_seconds', '30')],
    ['ghost expiry above one day', withTiming('presence_max_seconds', '86401')],
    ['max green not above min green', { ...ok0, timings: { ...ok0.timings, min_green_seconds: '20', max_green_seconds: '20' } }],
    ['blank timing', withTiming('recall_seconds', '')],
    ['empty name', { ...ok0, name: '  ' }],
  ])('rejects %s', (_n, values) => {
    expect(junctionSettingsSchema.safeParse(values).success).toBe(false);
  });

  it('accepts ghost expiry 0 (never) and 60', () => {
    expect(junctionSettingsSchema.safeParse(withTiming('presence_max_seconds', '0')).success).toBe(true);
    expect(junctionSettingsSchema.safeParse(withTiming('presence_max_seconds', '60')).success).toBe(true);
  });
});

describe('JunctionSettingsDialog', () => {
  const open = () => fireEvent.click(screen.getByRole('button', { name: /Settings/ }));

  it('PATCHes only what changed and closes on success', async () => {
    fetchMock.mockImplementation(async () => ok(makeSnapshot({ presenceMaxSeconds: 3600 })));
    renderWithProviders(<JunctionSettingsDialog snapshot={snapshot} />);
    open();
    expect((screen.getByLabelText('Ghost expiry (s)') as HTMLInputElement).value).toBe('1800');
    fireEvent.change(screen.getByLabelText('Ghost expiry (s)'), { target: { value: '3600' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(String(url)).toBe(`/api/junctions/${snapshot.id}`);
    expect(init?.method).toBe('PATCH');
    expect(JSON.parse(String(init?.body))).toEqual({ timings: { presence_max_seconds: 3600 } });
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  });

  it('validates like the server (ghost expiry 30) and does not call it', async () => {
    renderWithProviders(<JunctionSettingsDialog snapshot={snapshot} />);
    open();
    fireEvent.change(screen.getByLabelText('Ghost expiry (s)'), { target: { value: '30' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
    await screen.findByText('Use 0 (never) or at least 60 seconds.');
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('says so when nothing changed, without a request', async () => {
    renderWithProviders(<JunctionSettingsDialog snapshot={snapshot} />);
    open();
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
    await screen.findByText(/Nothing to save/);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('shows server field errors on the timing field, and 429 cooldown on the button', async () => {
    fetchMock.mockImplementation(async () => fail(400, 'VALIDATION_ERROR', { fields: { timings: { max_green_seconds: ['Must be greater than min_green_seconds.'] } } }));
    renderWithProviders(<JunctionSettingsDialog snapshot={snapshot} />);
    open();
    fireEvent.change(screen.getByLabelText('Max green (s)'), { target: { value: '90' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
    await screen.findByText('Must be greater than min_green_seconds.');

    fetchMock.mockImplementation(async () => fail(429, 'RATE_LIMITED', { headers: { 'Retry-After': '6' } }));
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
    await screen.findByText('Wait 6 s');
  });
});

describe('LiveView role gating', () => {
  const stream = {
    held: { snapshot, receivedAt: 0 },
    status: 'live' as const,
    subscribeAudit: () => () => undefined,
    reconnectNow: () => undefined,
  };
  const renderLive = (role: 'VIEWER' | 'OPERATOR' | 'ADMIN') =>
    renderWithProviders(<LiveView stream={stream} user={{ id: 1, email: 'a@b.co', role }} />);

  it('only an ADMIN gets the Settings button', () => {
    const admin = renderLive('ADMIN');
    expect(screen.getByRole('button', { name: /Settings/ })).toBeTruthy();
    admin.unmount();
    const operator = renderLive('OPERATOR');
    expect(screen.queryByRole('button', { name: /Settings/ })).toBeNull();
    operator.unmount();
    renderLive('VIEWER');
    expect(screen.queryByRole('button', { name: /Settings/ })).toBeNull();
  });

  it('the queue-hold control is enabled for an OPERATOR and disabled for a VIEWER', () => {
    const operator = renderLive('OPERATOR');
    expect((screen.getByRole('button', { name: 'Hold queue' }) as HTMLButtonElement).disabled).toBe(false);
    operator.unmount();
    renderLive('VIEWER');
    expect((screen.getByRole('button', { name: 'Hold queue' }) as HTMLButtonElement).disabled).toBe(true);
  });
});
