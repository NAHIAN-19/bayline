import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { session } from '@/api/session';
import { makeSnapshot, signals, THREE_GROUPS } from '@/test/factories';
import { fail, ok, renderWithProviders } from '@/test/utils';
import { StressTest } from './StressTest';

const fetchMock = vi.fn<typeof fetch>();
const snapshot = makeSnapshot();

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
  session.set('tok', { id: 1, email: 'op@example.com', role: 'OPERATOR' });
});
afterEach(() => {
  vi.unstubAllGlobals();
});

describe('StressTest', () => {
  it('fires N conflicting requests simultaneously and renders a table plus a computed verdict', async () => {
    let inFlight = 0;
    let peak = 0;
    let accepted = false;
    fetchMock.mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith('/commands')) {
        inFlight += 1;
        peak = Math.max(peak, inFlight);
        await new Promise((r) => setTimeout(r, 15)); // hold every request open so overlap is observable
        inFlight -= 1;
        if (!accepted) {
          accepted = true;
          return ok({ command_id: 1, outcome: 'ACCEPTED', replayed: false, state: {} }, 202);
        }
        return fail(409, 'TRANSITION_IN_PROGRESS');
      }
      return ok(makeSnapshot({ desired: { ...signals(THREE_GROUPS, 'RED'), NORTH: 'GREEN' } }));
    });
    renderWithProviders(<StressTest snapshot={snapshot} canOperate />);
    fireEvent.click(screen.getByRole('button', { name: 'Run concurrent stress test' }));
    const verdict = await screen.findByTestId('stress-verdict');
    expect(peak).toBe(8); // default N, all in flight at once
    expect(verdict.textContent).toContain('PASS');
    expect(verdict.textContent).toContain('Exactly one accepted');
    const rows = within(screen.getByTestId('stress-table')).getAllByRole('row');
    expect(rows).toHaveLength(1 + 8);
    const keys = fetchMock.mock.calls.filter((c) => String(c[0]).endsWith('/commands')).map((c) => (c[1]?.headers as Record<string, string>)['Idempotency-Key']);
    expect(new Set(keys).size).toBe(8); // every request has its own key
    const groups = fetchMock.mock.calls.filter((c) => String(c[0]).endsWith('/commands')).map((c) => JSON.parse(String(c[1]?.body)).direction);
    expect(new Set(groups).size).toBeGreaterThan(1); // different groups => genuinely conflicting
  });

  it('SAME_EVENT sends one event_id N times and verifies a single application', async () => {
    let first = true;
    fetchMock.mockImplementation(async (input) => {
      if (String(input).endsWith('/events')) {
        const dup = !first;
        first = false;
        return ok({ event_id: 'e', outcome: 'APPLIED', duplicate: dup, queue_counts: {}, mode: 'AUTOMATIC', version: 3 }, dup ? 200 : 201);
      }
      return ok(makeSnapshot());
    });
    renderWithProviders(<StressTest snapshot={snapshot} canOperate />);
    fireEvent.change(screen.getByLabelText('Scenario'), { target: { value: 'SAME_EVENT' } });
    fireEvent.change(screen.getByLabelText(/Simultaneous requests/), { target: { value: '4' } });
    fireEvent.click(screen.getByRole('button', { name: 'Run concurrent stress test' }));
    const verdict = await screen.findByTestId('stress-verdict');
    expect(verdict.textContent).toContain('Exactly one applied; 3 returned');
    const ids = fetchMock.mock.calls.filter((c) => String(c[0]).endsWith('/events')).map((c) => JSON.parse(String(c[1]?.body)).event_id);
    expect(ids).toHaveLength(4);
    expect(new Set(ids).size).toBe(1);
  });

  it('caps N at 20', async () => {
    fetchMock.mockImplementation(async (input) => (String(input).endsWith('/commands') ? fail(409, 'COMMAND_NOT_ALLOWED') : ok(makeSnapshot())));
    renderWithProviders(<StressTest snapshot={snapshot} canOperate />);
    fireEvent.change(screen.getByLabelText(/Simultaneous requests/), { target: { value: '500' } });
    fireEvent.click(screen.getByRole('button', { name: 'Run concurrent stress test' }));
    await waitFor(() => expect(screen.getByTestId('stress-table')).toBeTruthy());
    expect(fetchMock.mock.calls.filter((c) => String(c[0]).endsWith('/commands'))).toHaveLength(20);
  });

  it('is disabled for a viewer', () => {
    renderWithProviders(<StressTest snapshot={snapshot} canOperate={false} />);
    expect((screen.getByRole('button', { name: 'Run concurrent stress test' }) as HTMLButtonElement).disabled).toBe(true);
  });
});
