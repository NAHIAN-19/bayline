import type { Signal } from '@/api/schemas';

export const SIGNAL_META: Record<Signal | 'UNKNOWN', { label: string; glyph: string; fill: string; ink: string }> = {
  GREEN: { label: 'GREEN', glyph: '●', fill: '#15803d', ink: '#ffffff' },
  YELLOW: { label: 'YELLOW', glyph: '▲', fill: '#facc15', ink: '#422006' },
  RED: { label: 'RED', glyph: '■', fill: '#b91c1c', ink: '#ffffff' },
  UNKNOWN: { label: 'UNKNOWN', glyph: '?', fill: '#e2e8f0', ink: '#334155' },
};
