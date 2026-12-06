import { zodResolver } from '@hookform/resolvers/zod';
import { useForm } from 'react-hook-form';
import { Navigate, useLocation } from 'react-router';
import { z } from 'zod';
import { isApiError } from '@/api/errors';
import type { EndReason } from '@/api/session';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { ErrorNotice } from '@/components/ui/ErrorNotice';
import { Field, Input } from '@/components/ui/field';
import { fieldErrors } from '@/lib/errors';
import { useGuardedMutation } from '@/lib/useGuardedMutation';
import { useAuth } from './useAuth';

const schema = z.object({
  email: z.email('Enter a valid email address.').max(254),
  password: z.string().min(1, 'Enter your password.').max(128),
});
type Values = z.infer<typeof schema>;

/** Why the user is back here. A plain sign-out needs no explanation. */
const END_NOTICE: Partial<Record<NonNullable<EndReason>, string>> = {
  expired:
    'Your session expired or was ended (it timed out, you signed out on another device, or your account was changed or deactivated). Please sign in again.',
  revoked: 'Your session was ended by the server (for example your account was changed or deactivated). Please sign in again.',
  password_changed: 'Your password was changed and every device was signed out. Sign in with the new password.',
};

function safeRedirect(from: unknown): string {
  return typeof from === 'string' && from.startsWith('/') && !from.startsWith('//') ? from : '/';
}

export function LoginPage() {
  const { status, login, endReason } = useAuth();
  const location = useLocation();
  const from = safeRedirect((location.state as { from?: unknown } | null)?.from);
  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<Values>({ resolver: zodResolver(schema), defaultValues: { email: '', password: '' } });
  const submit = useGuardedMutation(async (v: Values) => {
    await login(v.email, v.password);
    return true as const;
  });

  if (status === 'authenticated') return <Navigate to={from} replace />;
  const server = fieldErrors(submit.error);

  return (
    <div className="mx-auto mt-16 w-full max-w-md px-4">
      <h1 className="mb-1 text-2xl font-bold">Bayline operator console</h1>
      <p className="mb-4 text-sm text-slate-600">Sign in to monitor and operate factory junctions.</p>
      <Card>
        {endReason && END_NOTICE[endReason] ? (
          <p role="status" className="mb-3 rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">
            {END_NOTICE[endReason]}
          </p>
        ) : null}
        <form onSubmit={handleSubmit((v) => void submit.run(v))} noValidate className="space-y-3">
          <Field label="Email" error={errors.email?.message ?? server.email}>
            {(f) => (
              <Input {...register('email')} id={f.id} type="email" autoComplete="username" invalid={f.invalid} aria-describedby={f.describedBy} />
            )}
          </Field>
          <Field label="Password" error={errors.password?.message ?? server.password}>
            {(f) => (
              <Input
                {...register('password')}
                id={f.id}
                type="password"
                autoComplete="current-password"
                invalid={f.invalid}
                aria-describedby={f.describedBy}
              />
            )}
          </Field>
          {isApiError(submit.error) && submit.error.code === 'RATE_LIMITED' ? null : <ErrorNotice error={submit.error} />}
          {submit.cooldown > 0 ? (
            <p role="status" className="text-sm text-slate-700">
              Too many attempts. You can try again in {submit.cooldown} s.
            </p>
          ) : null}
          <Button type="submit" variant="primary" className="w-full" disabled={submit.blocked}>
            {submit.pending ? 'Signing in...' : submit.cooldown > 0 ? `Wait ${submit.cooldown} s` : 'Sign in'}
          </Button>
        </form>
      </Card>
    </div>
  );
}
