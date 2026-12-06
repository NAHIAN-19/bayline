import { z } from 'zod';
import type { CreateJunctionBody } from '@/api/endpoints';

/** Same rules as the API (docs/06 + openapi): the server stays the authority, this just saves a round trip. */
export const TIMING_FIELDS = [
  { key: 'yellow_seconds', label: 'Yellow (s)', min: 5, max: 60, hint: 'min 5' },
  { key: 'all_red_seconds', label: 'All red (s)', min: 2, max: 60, hint: 'min 2' },
  { key: 'min_green_seconds', label: 'Min green (s)', min: 1, max: 600, hint: '' },
  { key: 'max_green_seconds', label: 'Max green (s)', min: 2, max: 3600, hint: 'above min green' },
  { key: 'ack_timeout_seconds', label: 'Ack timeout (s)', min: 1, max: 60, hint: '' },
  { key: 'recall_seconds', label: 'Recall (s)', min: 0, max: 3600, hint: '0 = off' },
] as const;

export type TimingKey = (typeof TIMING_FIELDS)[number]['key'];

export function parseDirections(text: string): string[] {
  return text
    .split(/[\s,]+/)
    .map((d) => d.trim())
    .filter(Boolean);
}

const timingShape = Object.fromEntries(
  TIMING_FIELDS.map((f) => [
    f.key,
    z
      .string()
      .trim()
      .refine((v) => v === '' || (/^\d+$/.test(v) && Number(v) >= f.min && Number(v) <= f.max), `Whole number ${f.min} to ${f.max}.`),
  ]),
) as Record<TimingKey, z.ZodString>;

export const createJunctionSchema = z
  .object({
    code: z.string().regex(/^[A-Z0-9]{1,8}$/, 'Uppercase letters and digits, 1 to 8 characters.'),
    name: z.string().trim().min(1, 'Enter a name.').max(80, 'At most 80 characters.'),
    groups: z
      .array(
        z.object({
          name: z.string().regex(/^[A-Z0-9_]{1,8}$/, 'Uppercase letters, digits or _, 1 to 8 characters.'),
          directions: z.string().superRefine((text, ctx) => {
            const dirs = parseDirections(text);
            if (dirs.length < 1 || dirs.length > 8) ctx.addIssue({ code: 'custom', message: 'Give 1 to 8 directions, separated by commas.' });
            else if (dirs.some((d) => d.length > 8)) ctx.addIssue({ code: 'custom', message: 'Each direction is at most 8 characters.' });
            else if (new Set(dirs).size !== dirs.length) ctx.addIssue({ code: 'custom', message: 'Directions must be unique.' });
          }),
        }),
      )
      .min(2, 'A junction needs at least 2 phase groups.')
      .max(8, 'At most 8 phase groups.'),
    timings: z.object(timingShape),
    controller_mode: z.enum(['AUTO', 'MANUAL']),
  })
  .superRefine((v, ctx) => {
    const seen = new Map<string, number>();
    const names = new Set<string>();
    v.groups.forEach((g, i) => {
      if (names.has(g.name)) ctx.addIssue({ code: 'custom', path: ['groups', i, 'name'], message: 'Group names must be unique.' });
      names.add(g.name);
      for (const d of parseDirections(g.directions)) {
        if (seen.has(d) && seen.get(d) !== i) {
          ctx.addIssue({ code: 'custom', path: ['groups', i, 'directions'], message: `Direction ${d} is already in another group.` });
        }
        seen.set(d, i);
      }
    });
    const min = v.timings.min_green_seconds;
    const max = v.timings.max_green_seconds;
    if (min !== '' && max !== '' && Number(max) <= Number(min)) {
      ctx.addIssue({ code: 'custom', path: ['timings', 'max_green_seconds'], message: 'Must be greater than min green.' });
    }
  });

export type CreateJunctionValues = z.infer<typeof createJunctionSchema>;

export const EMPTY_CREATE_VALUES: CreateJunctionValues = {
  code: '',
  name: '',
  groups: [
    { name: '', directions: '' },
    { name: '', directions: '' },
  ],
  timings: { yellow_seconds: '', all_red_seconds: '', min_green_seconds: '', max_green_seconds: '', ack_timeout_seconds: '', recall_seconds: '' },
  controller_mode: 'AUTO',
};

export function toCreatePayload(v: CreateJunctionValues): CreateJunctionBody {
  const timings: Record<string, number> = {};
  for (const f of TIMING_FIELDS) {
    const raw = v.timings[f.key];
    if (raw !== '') timings[f.key] = Number(raw);
  }
  return {
    code: v.code,
    name: v.name.trim(),
    phase_groups: v.groups.map((g) => ({ name: g.name, directions: parseDirections(g.directions) })),
    ...(Object.keys(timings).length > 0 ? { timings } : {}),
    controller_mode: v.controller_mode,
  };
}

/** Map a server `error.fields` key (phase_groups.0.directions.1) onto the form's field path (groups.0.directions). */
export function serverKeyToFormKey(key: string): string {
  const m = /^phase_groups\.(\d+)\.(name|directions)(?:\..*)?$/.exec(key);
  if (m) return `groups.${m[1]}.${m[2]}`;
  return key;
}
