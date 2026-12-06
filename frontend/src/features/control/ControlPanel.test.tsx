import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { connectivity } from '@/api/connectivity';
import { session } from '@/api/session';
import { makeSnapshot } from '@/test/factories';
import { fail, ok, renderWithProviders } from '@/test/utils';
import { ControlPanel } from './ControlPanel';

const fetchMock = vi.fn<typeof fetch>();
const snapshot = makeSnapshot();
const commandData = { command_id: 7, outcome: 'ACCEPTED', replayed: false, state: { version: 2, mode: 'MANUAL', phase: 'YELLOW' } };

const keyOf = (call: Parameters<typeof fetch> | undefined) => (call?.[1]?.headers as Record<string, string>)['Idempotency-Key'];
const button = (name: string) => screen.getByRole('button', { name }) as HTMLButtonElement;

function renderPanel(canOperate = true) {
  return renderWithProviders(<ControlPanel snapshot={snapshot} canOperate={canOperate} role={canOperate ? 'OPERATOR' : 'VIEWER'} retryOptions={{ baseMs: 1, maxMs: 5 }} />);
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

describe('ControlPanel', () => {
  it('builds its buttons from the config and sends a fresh uuid Idempotency-Key with the intent', async () => {
    fetchMock.mockImplementation(async () => ok(commandData, 202));
    renderPanel();
    for (const d of ['NORTH', 'EAST', 'WEST', 'RAMP']) expect(button(`Request green for ${d}`)).toBeTruthy();
    fireEvent.click(button('Request green for EAST'));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(String(url)).toBe(`/api/junctions/${snapshot.id}/commands`);
    expect(JSON.parse(String(init?.body))).toEqual({ type: 'MANUAL_GREEN_REQUEST', direction: 'EAST' });
    expect(keyOf(fetchMock.mock.calls[0])).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
    await screen.findByText(/Accepted \(command #7\)/);
    // A second user action uses a DIFFERENT key.
    fireEvent.click(button('Request green for RAMP'));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(keyOf(fetchMock.mock.calls[1])).not.toBe(keyOf(fetchMock.mock.calls[0]));
  });

  it('retries after a network error with the SAME Idempotency-Key and then succeeds', async () => {
    fetchMock.mockRejectedValueOnce(new TypeError('Failed to fetch')).mockResolvedValueOnce(ok(commandData, 202));
    renderPanel();
    fireEvent.click(button('Request green for NORTH'));
    await screen.findByText(/Accepted \(command #7\)/);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(keyOf(fetchMock.mock.calls[0])).toBeTruthy();
    expect(keyOf(fetchMock.mock.calls[1])).toBe(keyOf(fetchMock.mock.calls[0]));
  });

  it('retries JUNCTION_BUSY with the same key and says so', async () => {
    fetchMock.mockResolvedValueOnce(fail(503, 'JUNCTION_BUSY')).mockResolvedValueOnce(ok(commandData, 202));
    renderPanel();
    fireEvent.click(button('Request green for NORTH'));
    await screen.findByText(/Accepted/);
    expect(keyOf(fetchMock.mock.calls[1])).toBe(keyOf(fetchMock.mock.calls[0]));
  });

  it('does not retry a 409 and shows the mapped plain-English message for TRANSITION_IN_PROGRESS', async () => {
    fetchMock.mockImplementation(async () => fail(409, 'TRANSITION_IN_PROGRESS'));
    renderPanel();
    fireEvent.click(button('Request green for EAST'));
    await screen.findByText(/already switching toward another direction/);
    expect(screen.getByText('Clearance already under way')).toBeTruthy();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(screen.queryByText(/server says/)).toBeNull(); // the raw server message is never shown
  });

  it('maps COMMAND_NOT_ALLOWED and IDEMPOTENCY_KEY_REUSED', async () => {
    fetchMock.mockResolvedValueOnce(fail(409, 'COMMAND_NOT_ALLOWED', { extra: { mode: 'FAIL_SAFE' } }));
    renderPanel();
    fireEvent.click(button('Request green for EAST'));
    await screen.findByText(/FAIL SAFE mode/);
    fetchMock.mockResolvedValueOnce(fail(409, 'IDEMPOTENCY_KEY_REUSED'));
    fireEvent.click(button('Request green for EAST'));
    await screen.findByText(/request key was already used/);
  });

  it('disables every control while a request is in flight', async () => {
    let release: (r: Response) => void = () => undefined;
    fetchMock.mockReturnValue(new Promise<Response>((r) => (release = r)));
    renderPanel();
    fireEvent.click(button('Request green for EAST'));
    await waitFor(() => expect(button('Request green for NORTH').disabled).toBe(true));
    expect(button('Return to automatic').disabled).toBe(true);
    expect(screen.getByText('Sending...')).toBeTruthy();
    release(ok(commandData, 202));
    await waitFor(() => expect(button('Request green for NORTH').disabled).toBe(false));
  });

  it('on 429 disables the controls for Retry-After seconds and shows the countdown', async () => {
    fetchMock.mockImplementation(async () => fail(429, 'RATE_LIMITED', { headers: { 'Retry-After': '7' } }));
    renderPanel();
    fireEvent.click(button('Request green for EAST'));
    await screen.findByText('Wait 7 s');
    expect(button('Request green for NORTH').disabled).toBe(true);
    expect(button('Return to automatic').disabled).toBe(true);
  });

  it('shows server field errors from error.fields inline, and validates the hold time client-side', async () => {
    fetchMock.mockImplementation(async () => fail(400, 'VALIDATION_ERROR', { fields: { ttl_seconds: ['Ensure this value is less than or equal to 600.'] } }));
    renderPanel();
    fireEvent.change(screen.getByLabelText(/Hold time/), { target: { value: '5' } });
    fireEvent.click(button('Request green for EAST'));
    await screen.findByText(/whole number from 10 to 600/);
    expect(fetchMock).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText(/Hold time/), { target: { value: '300' } });
    fireEvent.click(button('Request green for EAST'));
    await screen.findByText(/less than or equal to 600/);
    expect(JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body))).toMatchObject({ ttl_seconds: 300 });
  });

  it('sends RETURN_TO_AUTOMATIC with no direction', async () => {
    fetchMock.mockImplementation(async () => ok({ ...commandData, outcome: 'NOOP' }, 200));
    renderPanel();
    fireEvent.click(button('Return to automatic'));
    await screen.findByText(/No change/);
    expect(JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body))).toEqual({ type: 'RETURN_TO_AUTOMATIC' });
  });

  it('is read-only for a VIEWER: controls disabled and explained, nothing is sent', () => {
    renderPanel(false);
    expect(button('Request green for EAST').disabled).toBe(true);
    expect(button('Return to automatic').disabled).toBe(true);
    expect(screen.getByText(/read-only/)).toBeTruthy();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('shows the request id (and a generic message) for an unexpected 500', async () => {
    fetchMock.mockImplementation(async () => fail(500, 'INTERNAL_ERROR'));
    renderPanel();
    fireEvent.click(button('Request green for EAST'));
    await screen.findByText('req-123', {}, { timeout: 3000 });
    expect(screen.getByText('Unexpected error')).toBeTruthy();
  });
});
