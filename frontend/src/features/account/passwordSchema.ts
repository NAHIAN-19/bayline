import { z } from 'zod';

/** Mirrors POST /api/auth/password (openapi + docs/06): the server also rejects common passwords and stays the authority. */
export const MIN_PASSWORD = 12;

export const passwordSchema = z
  .object({
    current_password: z.string().min(1, 'Enter your current password.').max(128),
    new_password: z
      .string()
      .min(MIN_PASSWORD, `Use at least ${MIN_PASSWORD} characters.`)
      .max(128, 'At most 128 characters.'),
    confirm: z.string(),
  })
  .superRefine((v, ctx) => {
    if (v.confirm !== v.new_password) ctx.addIssue({ code: 'custom', path: ['confirm'], message: 'The two new passwords do not match.' });
    if (v.new_password !== '' && v.new_password === v.current_password) {
      ctx.addIssue({ code: 'custom', path: ['new_password'], message: 'Choose a password different from the current one.' });
    }
  });

export type PasswordValues = z.infer<typeof passwordSchema>;
