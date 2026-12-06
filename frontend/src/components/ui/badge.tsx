import type { ReactNode } from 'react';
import { cn } from '@/lib/cn';

export type Tone = 'neutral' | 'green' | 'amber' | 'red' | 'blue';

const TONES: Record<Tone, string> = {
  neutral: 'bg-slate-100 text-slate-800 border-slate-300',
  green: 'bg-green-100 text-green-900 border-green-300',
  amber: 'bg-amber-100 text-amber-900 border-amber-400',
  red: 'bg-red-100 text-red-900 border-red-400',
  blue: 'bg-blue-100 text-blue-900 border-blue-300',
};

export function Badge({ tone = 'neutral', children, className }: { tone?: Tone; children: ReactNode; className?: string }) {
  return (
    <span className={cn('inline-flex items-center gap-1 rounded border px-2 py-0.5 text-xs font-semibold', TONES[tone], className)}>
      {children}
    </span>
  );
}
