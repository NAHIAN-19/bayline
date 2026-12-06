import { act, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { connectivity } from '@/api/connectivity';
import { api } from '@/api/endpoints';
import { ok, renderWithProviders } from '@/test/utils';
import { ErrorBanner } from './ErrorBanner';

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  vi.useFakeTimers();
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
  connectivity.reset();
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('ErrorBanner', () => {
  it('is hidden while the backend is reachable', () => {
    renderWithProviders(<ErrorBanner probeIntervalMs={1000} />);
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('appears when the backend is unreachable and clears itself once it recovers', async () => {
    renderWithProviders(<ErrorBanner probeIntervalMs={1000} />);

    fetchMock.mockRejectedValue(new TypeError('Failed to fetch'));
    await act(async () => {
      await api.listJunctions().catch(() => undefined); // a real call failing flips the global flag
    });
    expect(screen.getByRole('alert').textContent).toContain('Cannot reach the Bayline server');

    // Still down at the next probe: banner stays.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });
    expect(screen.queryByRole('alert')).not.toBeNull();

    // Backend comes back: the periodic health probe succeeds and the banner disappears by itself.
    fetchMock.mockImplementation(async () => ok({ status: 'ok' }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });
    expect(screen.queryByRole('alert')).toBeNull();
    expect(connectivity.get().apiDown).toBe(false);
  });

  it('Retry now probes immediately', async () => {
    renderWithProviders(<ErrorBanner probeIntervalMs={60_000} />);
    act(() => connectivity.apiDown());
    fetchMock.mockImplementation(async () => ok({ status: 'ok' }));
    await act(async () => {
      screen.getByRole('button', { name: 'Retry now' }).click();
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(String(fetchMock.mock.calls[0]?.[0])).toBe('/api/health');
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('shows the polling notice (without claiming the server is down) when only the stream is down', () => {
    renderWithProviders(<ErrorBanner />);
    act(() => connectivity.setStreamDown(true));
    expect(screen.getByRole('alert').textContent).toContain('Live stream reconnecting');
    expect(screen.getByRole('alert').textContent).not.toContain('Cannot reach');
  });
});
