import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { session } from '@/api/session';
import { makeSnapshot } from '@/test/factories';
import { ok, renderWithProviders } from '@/test/utils';
import { TelemetrySim } from './TelemetrySim';

const fetchMock = vi.fn<typeof fetch>();
const snapshot = makeSnapshot();
const result = (over: object = {}) => ({ event_id: 'e', outcome: 'APPLIED', duplicate: false, queue_counts: { NORTH: 1 }, mode: 'AUTOMATIC', version: 2, ...over });
const body = (i: number) => JSON.parse(String(fetchMock.mock.calls[i]?.[1]?.body));
const btn = (n: string) => screen.getByRole('button', { name: n }) as HTMLButtonElement;

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
  session.set('tok', { id: 1, email: 'op@example.com', role: 'OPERATOR' });
});
afterEach(() => {
  vi.unstubAllGlobals();
});

describe('TelemetrySim', () => {
  it('lists directions from config, sends a uuid event_id and an offset timestamp, and advances the sequence', async () => {
    fetchMock.mockImplementation(async () => ok(result(), 201));
    renderWithProviders(<TelemetrySim snapshot={snapshot} canOperate retryOptions={{ baseMs: 1 }} />);
    const options = [...(screen.getByLabelText('Direction') as HTMLSelectElement).options].map((o) => o.value);
    expect(options).toEqual(['NORTH', 'EAST', 'WEST', 'RAMP']);
    fireEvent.click(btn('Send event'));
    await screen.findByText(/applied: the queue changed/);
    const first = body(0);
    expect(first).toMatchObject({ junction_id: snapshot.id, direction: 'NORTH', vehicle_id: 'TRUCK-1', vehicle_type: 'TRUCK', event_type: 'VEHICLE_ARRIVED', sequence_no: 1 });
    expect(first.event_id).toMatch(/^[0-9a-f-]{36}$/);
    expect(first.timestamp).toMatch(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(Z|[+-]\d{2}:\d{2})$/);
    expect((screen.getByLabelText(/Sequence no/) as HTMLInputElement).value).toBe('2');
  });

  it('duplicate button resends the exact same event_id; stale button sends a new id with an older sequence', async () => {
    fetchMock.mockImplementation(async () => ok(result(), 201));
    renderWithProviders(<TelemetrySim snapshot={snapshot} canOperate retryOptions={{ baseMs: 1 }} />);
    expect(btn('Send duplicate of last event').disabled).toBe(true); // nothing to duplicate yet
    fireEvent.click(btn('Send event')); // seq 1
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(btn('Send event').disabled).toBe(false));
    fireEvent.click(btn('Send event')); // seq 2
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(btn('Send event').disabled).toBe(false));

    fireEvent.click(btn('Send duplicate of last event'));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));
    expect(body(2).event_id).toBe(body(1).event_id);
    expect(body(2).sequence_no).toBe(2);
    await waitFor(() => expect(btn('Send event').disabled).toBe(false));

    fireEvent.click(btn('Send stale event (older sequence)'));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(4));
    expect(body(3).event_id).not.toBe(body(1).event_id);
    expect(body(3).sequence_no).toBe(1);
    expect(body(3).vehicle_id).toBe(body(1).vehicle_id);
  });

  it('shows each outcome, including a duplicate flagged as such', async () => {
    fetchMock.mockImplementationOnce(async () => ok(result({ outcome: 'IGNORED_STALE' }), 201));
    renderWithProviders(<TelemetrySim snapshot={snapshot} canOperate retryOptions={{ baseMs: 1 }} />);
    fireEvent.click(btn('Send event'));
    await screen.findByText(/older than this vehicle's latest sequence/);
    fetchMock.mockImplementationOnce(async () => ok(result({ outcome: 'IGNORED_STALE', duplicate: true }), 200));
    await waitFor(() => expect(btn('Send duplicate of last event').disabled).toBe(false));
    fireEvent.click(btn('Send duplicate of last event'));
    await screen.findByText(/DUPLICATE \(stored outcome IGNORED_STALE\)/);
  });

  it('retries a network failure with the same event_id', async () => {
    fetchMock.mockRejectedValueOnce(new TypeError('offline')).mockImplementationOnce(async () => ok(result(), 201));
    renderWithProviders(<TelemetrySim snapshot={snapshot} canOperate retryOptions={{ baseMs: 1 }} />);
    fireEvent.click(btn('Send event'));
    await screen.findByText(/applied: the queue changed/);
    expect(body(1).event_id).toBe(body(0).event_id);
  });

  it('rejects a non-numeric sequence before sending', () => {
    renderWithProviders(<TelemetrySim snapshot={snapshot} canOperate />);
    fireEvent.change(screen.getByLabelText(/Sequence no/), { target: { value: 'abc' } });
    expect(btn('Send event').disabled).toBe(true);
    expect(screen.getByText(/whole number, 0 or more/)).toBeTruthy();
  });
});
