import { z } from 'zod';
import type { TimingApiKey, UpdateJunctionBody } from '@/api/endpoints';
import type { Snapshot } from '@/api/schemas';
import { TIMING_FIELDS } from './createJunctionSchema';

/** The create form's timings plus the ghost-vehicle expiry. Same limits as `PATCH /api/junctions/{id}` in openapi.yaml. */
export const SETTINGS_TIMING_FIELDS = [
  ...TIMING_FIELDS,
  { key: 'presence_max_seconds', label: 'Ghost expiry (s)', min: 0, max: 86400, hint: '0 = never, otherwise 60 or more' },
] as const;

type SettingsKey = (typeof SETTINGS_TIMING_FIELDS)[number]['key'];

const timingShape = Object.fromEntries(
  SETTINGS_TIMING_FIELDS.map((f) => [
    f.key,
    z
      .string()
      .trim()
      .refine((v) => /^\d+$/.test(v) && Number(v) >= f.min && Number(v) <= f.max, `Whole number ${f.min} to ${f.max}.`)
      .refine((v) => f.key !== 'presence_max_seconds' || Number(v) === 0 || Number(v) >= 60, 'Use 0 (never) or at least 60 seconds.'),
  ]),
) as Record<SettingsKey, z.ZodString>;

export const junctionSettingsSchema = z
  .object({
    name: z.string().trim().min(1, 'Enter a name.').max(80, 'At most 80 characters.'),
    controller_mode: z.enum(['AUTO', 'MANUAL']),
    timings: z.object(timingShape),
  })
  .superRefine((v, ctx) => {
    const min = Number(v.timings.min_green_seconds);
    const max = Number(v.timings.max_green_seconds);
    if (/^\d+$/.test(v.timings.min_green_seconds) && /^\d+$/.test(v.timings.max_green_seconds) && max <= min) {
      ctx.addIssue({ code: 'custom', path: ['timings', 'max_green_seconds'], message: 'Must be greater than min green.' });
    }
  });

export type JunctionSettingsValues = z.infer<typeof junctionSettingsSchema>;

export function settingsDefaults(snapshot: Snapshot): JunctionSettingsValues {
  const t = snapshot.config.timings;
  return {
    name: snapshot.name,
    controller_mode: snapshot.config.controller_mode,
    timings: Object.fromEntries(SETTINGS_TIMING_FIELDS.map((f) => [f.key, String(t[f.key])])) as Record<SettingsKey, string>,
  };
}

/** Only what changed (the server also ignores no-op values). An empty object means there is nothing to save. */
export function toUpdatePayload(v: JunctionSettingsValues, snapshot: Snapshot): UpdateJunctionBody {
  const body: UpdateJunctionBody = {};
  const name = v.name.trim();
  if (name !== snapshot.name) body.name = name;
  if (v.controller_mode !== snapshot.config.controller_mode) body.controller_mode = v.controller_mode;
  const timings: Partial<Record<TimingApiKey, number>> = {};
  for (const f of SETTINGS_TIMING_FIELDS) {
    const next = Number(v.timings[f.key]);
    if (next !== snapshot.config.timings[f.key]) timings[f.key] = next;
  }
  if (Object.keys(timings).length > 0) body.timings = timings;
  return body;
}
