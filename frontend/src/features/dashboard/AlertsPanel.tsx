import { AlertOctagon, CheckCircle2, TriangleAlert } from 'lucide-react';
import type { Alert } from '@/api/schemas';
import { formatClock } from '@/lib/time';
import { alertInfo } from './alertInfo';

export function FailSafeBanner() {
  return (
    <div
      role="alert"
      data-testid="fail-safe-banner"
      className="mb-4 flex items-start gap-3 rounded-lg border-4 border-red-900 bg-red-700 p-4 text-white shadow-lg"
    >
      <AlertOctagon aria-hidden="true" size={32} className="bl-pulse shrink-0" />
      <div>
        <p className="text-lg font-extrabold uppercase tracking-wide">Fail-safe: all signals RED</p>
        <p className="text-sm">{alertInfo('FAIL_SAFE').action}</p>
      </div>
    </div>
  );
}

export function AlertsPanel({ alerts }: { alerts: Alert[] }) {
  if (alerts.length === 0) {
    return (
      <p className="flex items-center gap-2 text-sm text-slate-700">
        <CheckCircle2 aria-hidden="true" size={18} className="text-green-700" /> No active alerts.
      </p>
    );
  }
  const sorted = [...alerts].sort((a, b) => alertInfo(a.code).severity - alertInfo(b.code).severity);
  return (
    <ul className="space-y-2" aria-label="Active alerts">
      {sorted.map((a) => {
        const info = alertInfo(a.code);
        const loud = a.code === 'FAIL_SAFE';
        return (
          <li
            key={a.code}
            data-alert={a.code}
            className={`rounded-md border p-3 text-sm ${loud ? 'border-red-800 bg-red-100 text-red-950' : 'border-amber-400 bg-amber-50 text-amber-950'}`}
          >
            <p className="flex items-center gap-2 font-bold">
              <TriangleAlert aria-hidden="true" size={16} /> {info.title}
            </p>
            <p className="mt-1">{info.explanation}</p>
            <p className="mt-1 font-semibold">What to do: <span className="font-normal">{info.action}</span></p>
            <p className="mt-1 text-xs opacity-75">{info.timeLabel ?? 'Since'} {formatClock(a.since)}</p>
          </li>
        );
      })}
    </ul>
  );
}
