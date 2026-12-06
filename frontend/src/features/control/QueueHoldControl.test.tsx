import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { connectivity } from '@/api/connectivity';
import { session } from '@/api/session';
import { StatusPanel } from '@/features/dashboard/StatusPanel';
import { AlertsPanel } from '@/features/dashboard/AlertsPanel';
import { makeSnapshot } from '@/test/factories';
import { fail, ok, renderWithProviders } from '@/test/utils';
import { QueueHoldControl } from './QueueHoldControl';

const fetchMock = vi.fn<typeof fetch>();
const button = (name: string) => screen.getByRole('button', { name }) as HTMLButtonElement;
const held = (over: Parameters<typeof makeSnapshot>[0] = {}) => ({ snapshot: makeSnapshot(over), receivedAt: 0 });
const HOLD_UNTIL = '2026-12-07T04:10:00Z'; // 600 s after the factory's server_time

function renderControl(h = held(), canOperate = true) {
  return renderWithProviders(<QueueHoldControl held={h} now={0} canOperate={canOperate} role={canOperate ? 'OPERATOR' : 'VIEWER'} />);
}

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
  session.set('tok', { id: 1, email: 'op@example.com', role: 'OPERATOR' });
  connectivity.reset();
});
afterEach(() => {
  vi.unstubAllGlobals();
});

describe('QueueHoldControl', () => {
  it('sets a hold: PUT with ttl_seconds converted from minutes', async () => {
    fetchMock.mockImplementation(async () => ok(makeSnapshot({ queueHoldUntil: HOLD_UNTIL })));
    renderControl();
    expect(screen.getByText('Not active')).toBeTruthy();
    fireEvent.change(screen.getByLabelText(/Hold length/), { target: { value: '10' } });
    fireEvent.click(button('Hold queue'));
    await screen.findByText(/Hold set/);
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(String(url)).toMatch(/\/queue-hold$/);
    expect(init?.method).toBe('PUT');
    expect(JSON.parse(String(init?.body))).toEqual({ ttl_seconds: 600 });
  });

  it('blank length sends an empty body (server default 30 min)', async () => {
    fetchMock.mockImplementation(async () => ok(makeSnapshot({ queueHoldUntil: HOLD_UNTIL })));
    renderControl();
    fireEvent.click(button('Hold queue'));
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body))).toEqual({});
  });

  it('validates the length client-side (1 to 240 minutes) without calling the server', async () => {
    renderControl();
    fireEvent.change(screen.getByLabelText(/Hold length/), { target: { value: '500' } });
    fireEvent.click(button('Hold queue'));
    await screen.findByText(/whole number of minutes from 1 to 240/);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('shows the countdown while a hold is active, and releases it with DELETE', async () => {
    fetchMock.mockImplementation(async () => ok(makeSnapshot()));
    renderControl(held({ queueHoldUntil: HOLD_UNTIL }));
    expect(screen.getByTestId('queue-hold-countdown').textContent).toContain('10m 00s');
    expect(button('Extend hold')).toBeTruthy();
    fireEvent.click(button('Release hold'));
    await screen.findByText(/Hold released/);
    expect(fetchMock.mock.calls[0]?.[1]?.method).toBe('DELETE');
  });

  it('the countdown comes from the server clock plus the monotonic clock', () => {
    renderWithProviders(<QueueHoldControl held={held({ queueHoldUntil: HOLD_UNTIL })} now={60_000} canOperate role="OPERATOR" />);
    expect(screen.getByTestId('queue-hold-countdown').textContent).toContain('9m 00s');
  });

  it('is disabled for a VIEWER with an explanation, and sends nothing', () => {
    renderControl(held({ queueHoldUntil: HOLD_UNTIL }), false);
    expect(button('Extend hold').disabled).toBe(true);
    expect(button('Release hold').disabled).toBe(true);
    expect((screen.getByLabelText(/Hold length/) as HTMLInputElement).disabled).toBe(true);
    expect(screen.getByText(/read-only/)).toBeTruthy();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('explains when ghost expiry is off (presence_max_seconds = 0)', () => {
    renderControl(held({ presenceMaxSeconds: 0 }));
    expect(screen.getByText(/switched off for this junction/)).toBeTruthy();
  });

  it('disables during the request, and on 429 shows the retry countdown from Retry-After', async () => {
    fetchMock.mockImplementation(async () => fail(429, 'RATE_LIMITED', { headers: { 'Retry-After': '8' } }));
    renderControl();
    fireEvent.click(button('Hold queue'));
    await screen.findByText('Wait 8 s');
    expect(button('Hold queue').disabled).toBe(true);
    expect(screen.queryByText(/server says/)).toBeNull();
  });

  it('429 with only extra.retry_after_seconds (fractional) still cools down, rounded up', async () => {
    fetchMock.mockImplementation(async () => fail(429, 'RATE_LIMITED', { extra: { retry_after_seconds: 3.4 } }));
    renderControl();
    fireEvent.click(button('Hold queue'));
    await screen.findByText('Wait 4 s');
    expect(screen.getByText(/try again in 4 s/)).toBeTruthy();
  });

  it('shows server field errors for ttl_seconds', async () => {
    fetchMock.mockImplementation(async () => fail(400, 'VALIDATION_ERROR', { fields: { ttl_seconds: ['Ensure this value is greater than or equal to 60.'] } }));
    renderControl();
    fireEvent.click(button('Hold queue'));
    await screen.findByText(/greater than or equal to 60/);
  });
});

describe('queue hold in the status and alert panels', () => {
  it('the status panel shows the hold countdown only while it is in the future', () => {
    const { unmount } = renderWithProviders(<StatusPanel held={held({ queueHoldUntil: HOLD_UNTIL })} now={0} />);
    expect(screen.getByTestId('queue-hold-status').textContent).toContain('10m 00s');
    unmount();
    renderWithProviders(<StatusPanel held={held({ queueHoldUntil: HOLD_UNTIL })} now={700_000} />);
    expect(screen.queryByTestId('queue-hold-status')).toBeNull();
  });

  it('renders the QUEUE_HOLD alert with an "Until" time, and an unknown alert code without crashing', () => {
    const snap = makeSnapshot({
      alerts: [{ code: 'QUEUE_HOLD', since: HOLD_UNTIL }, { code: 'SOMETHING_NEW', since: '2026-12-07T04:00:00Z' }],
    });
    renderWithProviders(<AlertsPanel alerts={snap.state.alerts} />);
    expect(screen.getByText('Queue hold: ghost-vehicle expiry paused')).toBeTruthy();
    expect(screen.getByText(/^Until /)).toBeTruthy();
    expect(screen.getByText('SOMETHING_NEW')).toBeTruthy();
  });
});
