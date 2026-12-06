import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { session } from '@/api/session';
import { makeSnapshot, signals, THREE_GROUPS } from '@/test/factories';
import { ok, renderWithProviders } from '@/test/utils';
import { ControllerSim } from './ControllerSim';

const fetchMock = vi.fn<typeof fetch>();
const pending = { command_id: 12, issued_at: '2026-12-07T04:00:00Z', ack_deadline: '2026-12-07T04:00:05Z' };
const manualSnap = makeSnapshot({ controllerMode: 'MANUAL', pending, desired: { ...signals(THREE_GROUPS, 'RED'), NORTH: 'GREEN' } });
const ackData = { command_id: 12, status: 'ACKED', outcome: 'CONFIRMED', mode: 'AUTOMATIC', version: 4, late: false };
const btn = (n: string) => screen.getByRole('button', { name: n }) as HTMLButtonElement;
const lastBody = () => JSON.parse(String(fetchMock.mock.calls[fetchMock.mock.calls.length - 1]?.[1]?.body));

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
  fetchMock.mockImplementation(async () => ok(ackData));
  session.set('tok', { id: 1, email: 'op@example.com', role: 'OPERATOR' });
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('ControllerSim', () => {
  it('explains itself and disables everything when the controller is AUTO', () => {
    renderWithProviders(<ControllerSim snapshot={makeSnapshot({ controllerMode: 'AUTO', pending })} canOperate />);
    expect(screen.getByText(/acknowledges every command by itself/)).toBeTruthy();
    for (const n of ['ACK', 'NACK', 'OFFLINE', 'Delayed ACK', 'Divergent ACK']) expect(btn(n).disabled).toBe(true);
  });

  it('is disabled when nothing is pending', () => {
    renderWithProviders(<ControllerSim snapshot={makeSnapshot({ controllerMode: 'MANUAL' })} canOperate />);
    expect(screen.getByText(/No command is waiting/)).toBeTruthy();
    expect(btn('ACK').disabled).toBe(true);
  });

  it('sends ACK / NACK / OFFLINE for the pending command id', async () => {
    renderWithProviders(<ControllerSim snapshot={manualSnap} canOperate />);
    fireEvent.click(btn('NACK'));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    expect(lastBody()).toEqual({ junction_id: manualSnap.id, command_id: 12, result: 'NACK' });
    await screen.findByTestId('ack-result');
    fireEvent.click(btn('OFFLINE'));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(lastBody().result).toBe('OFFLINE');
    expect(String(fetchMock.mock.calls[0]?.[0])).toBe('/api/controller/ack');
  });

  it('Divergent ACK reports signals that differ from the desired ones', async () => {
    renderWithProviders(<ControllerSim snapshot={manualSnap} canOperate />);
    fireEvent.click(btn('Divergent ACK'));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    const body = lastBody();
    expect(body.result).toBe('ACK');
    expect(body.reported_signals).toBeTruthy();
    expect(body.reported_signals).not.toEqual(manualSnap.state.desired_signals);
  });

  it('Delayed ACK waits ack_timeout + 1 s (6 s here) before sending, and can be cancelled', async () => {
    vi.useFakeTimers();
    renderWithProviders(<ControllerSim snapshot={manualSnap} canOperate />);
    fireEvent.click(btn('Delayed ACK'));
    expect(screen.getByText(/late ACK for #12 in 6 s/)).toBeTruthy();
    for (let i = 0; i < 5; i++) {
      await act(async () => { await vi.advanceTimersByTimeAsync(1000); }); // one render per tick, like a real clock
      expect(fetchMock).not.toHaveBeenCalled();
    }
    expect(screen.getByText(/late ACK for #12 in 1 s/)).toBeTruthy();
    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(lastBody()).toEqual({ junction_id: manualSnap.id, command_id: 12, result: 'ACK' });

    fireEvent.click(btn('Delayed ACK'));
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
