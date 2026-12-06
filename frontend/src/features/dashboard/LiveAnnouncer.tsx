import type { Snapshot } from '@/api/schemas';

/** Screen-reader announcements for mode, phase and alert changes (polite live region, visually hidden). */
export function LiveAnnouncer({ snapshot }: { snapshot: Snapshot | null }) {
  const s = snapshot?.state;
  const text = s
    ? `Junction ${snapshot?.code}: mode ${s.mode.replace('_', ' ')}, phase ${s.phase.replace('_', ' ')}${
        s.active_group ? `, group ${s.active_group}` : ''
      }.${s.alerts.length ? ` Alerts: ${s.alerts.map((a) => a.code.replaceAll('_', ' ')).join(', ')}.` : ''}`
    : '';
  return (
    <div role="status" aria-live="polite" aria-atomic="true" className="sr-only" data-testid="live-announcer">
      {text}
    </div>
  );
}
