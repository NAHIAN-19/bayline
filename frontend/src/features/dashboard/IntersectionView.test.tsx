import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { makeSnapshot, signals, THREE_GROUPS } from '@/test/factories';
import { IntersectionView } from './IntersectionView';
import { computeArms } from './layout';

function armNames(container: HTMLElement): string[] {
  return [...container.querySelectorAll('[data-arm]')].map((el) => el.getAttribute('data-arm') ?? '');
}

describe('IntersectionView with a 3-group topology (NORTH / EAST+WEST / RAMP)', () => {
  it('draws one labelled arm per direction taken from config, with no hard-coded N/S/E/W', () => {
    const { container } = render(<IntersectionView snapshot={makeSnapshot()} />);
    expect(armNames(container).sort()).toEqual(['EAST', 'NORTH', 'RAMP', 'WEST']);
    for (const name of ['NORTH', 'EAST', 'WEST', 'RAMP']) expect(screen.getAllByText(name).length).toBeGreaterThan(0);
    // The classic single-letter names must not appear anywhere in the drawing.
    for (const letter of ['N', 'S', 'E', 'W']) {
      expect([...container.querySelectorAll('text')].some((t) => t.textContent === letter)).toBe(false);
    }
    // Group membership is visible on each arm.
    expect(container.querySelector('[data-arm="EAST"]')?.getAttribute('data-group')).toBe('CROSS');
    expect(container.querySelector('[data-arm="WEST"]')?.getAttribute('data-group')).toBe('CROSS');
    expect(container.querySelector('[data-arm="RAMP"]')?.getAttribute('data-group')).toBe('RAMP');
  });

  it('shows two indicators per arm (desired and actual), each with colour, shape and letter', () => {
    const snap = makeSnapshot({ desired: { ...signals(THREE_GROUPS, 'RED'), NORTH: 'GREEN' }, actual: { ...signals(THREE_GROUPS, 'RED'), NORTH: 'GREEN' } });
    const { container } = render(<IntersectionView snapshot={snap} />);
    const north = container.querySelector('[data-arm="NORTH"]')!;
    expect(north.querySelectorAll('[data-signal]')).toHaveLength(2);
    const green = north.querySelector('[data-signal="GREEN"]')!;
    expect(green.querySelector('circle')).not.toBeNull(); // shape, not only colour
    expect(green.querySelector('text')?.textContent).toBe('G');
    expect(container.querySelector('[data-arm="RAMP"] [data-signal="RED"] rect')).not.toBeNull();
  });

  it('shows no divergence marker when desired equals actual', () => {
    const { container } = render(<IntersectionView snapshot={makeSnapshot()} />);
    expect(container.querySelectorAll('[data-divergent="true"]')).toHaveLength(0);
    expect(screen.queryByTestId('divergence-banner')).toBeNull();
  });

  it('marks exactly the arms where desired != actual and raises a prominent banner', () => {
    const snap = makeSnapshot({
      desired: { ...signals(THREE_GROUPS, 'RED'), EAST: 'GREEN', WEST: 'GREEN' },
      actual: { ...signals(THREE_GROUPS, 'RED'), EAST: 'GREEN', WEST: 'RED' },
    });
    const { container } = render(<IntersectionView snapshot={snap} />);
    const marked = [...container.querySelectorAll('[data-divergent="true"]')].map((e) => e.getAttribute('data-arm'));
    expect(marked).toEqual(['WEST']);
    expect(screen.getByTestId('divergence-WEST')).not.toBeNull();
    expect(screen.queryByTestId('divergence-EAST')).toBeNull();
    const banner = screen.getByTestId('divergence-banner');
    expect(banner.textContent).toContain('DIVERGENCE');
    expect(banner.textContent).toContain('WEST');
  });

  it('calls it "waiting for the controller" (not a fault) while a command is pending', () => {
    const snap = makeSnapshot({
      desired: { ...signals(THREE_GROUPS, 'RED'), NORTH: 'GREEN' },
      pending: { command_id: 4, issued_at: '2026-12-07T04:00:00Z', ack_deadline: '2026-12-07T04:00:05Z' },
    });
    render(<IntersectionView snapshot={snap} />);
    const banner = screen.getByTestId('divergence-banner');
    expect(banner.textContent).toContain('Waiting for the controller');
    expect(banner.textContent).not.toContain('DIVERGENCE');
  });
});

describe('computeArms geometry', () => {
  it.each([2, 3, 5, 8])('spreads %i arms evenly around the circle', (n) => {
    const groups = [{ name: 'G', directions: Array.from({ length: n }, (_, i) => `D${i}`) }];
    const arms = computeArms(groups);
    expect(arms).toHaveLength(n);
    arms.forEach((a, i) => expect(a.angle).toBeCloseTo((i * 360) / n));
    for (const a of arms) for (const p of [a.desired, a.actual, a.label, a.groupTag]) {
      expect(p.x).toBeGreaterThan(0);
      expect(p.x).toBeLessThan(480);
      expect(p.y).toBeGreaterThan(0);
      expect(p.y).toBeLessThan(480);
    }
  });

  it('interleaves groups so members of one group are spread apart', () => {
    const arms = computeArms([
      { name: 'A', directions: ['a1', 'a2'] },
      { name: 'B', directions: ['b1', 'b2'] },
    ]);
    expect(arms.map((a) => a.direction)).toEqual(['a1', 'b1', 'a2', 'b2']);
  });
});
