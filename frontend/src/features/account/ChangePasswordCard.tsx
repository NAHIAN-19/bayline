import { zodResolver } from '@hookform/resolvers/zod';
import { useForm } from 'react-hook-form';
import { api } from '@/api/endpoints';
import { isApiError } from '@/api/errors';
import { session } from '@/api/session';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { ErrorNotice } from '@/components/ui/ErrorNotice';
import { Field, Input } from '@/components/ui/field';
import { fieldErrors } from '@/lib/errors';
import { useGuardedMutation } from '@/lib/useGuardedMutation';
import { passwordSchema, MIN_PASSWORD, type PasswordValues } from './passwordSchema';

export function ChangePasswordCard() {
  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<PasswordValues>({
    resolver: zodResolver(passwordSchema),
    defaultValues: { current_password: '', new_password: '', confirm: '' },
  });
  const change = useGuardedMutation(async (v: PasswordValues) => {
    await api.changePassword({ current_password: v.current_password, new_password: v.new_password });
    // The server ended EVERY session (this one too): go to the sign-in screen with an explanation.
    session.clear('password_changed');
    return true as const;
  });

  const server = fieldErrors(change.error);
  // A wrong current password is 401 INVALID_CREDENTIALS: say so on the field instead of "Incorrect email or password".
  const wrongCurrent = isApiError(change.error) && change.error.code === 'INVALID_CREDENTIALS';
  const showNotice = change.error && !wrongCurrent && !(isApiError(change.error) && change.error.code === 'RATE_LIMITED');

  return (
    <Card title="Change password">
      <form onSubmit={handleSubmit((v) => void change.run(v))} noValidate className="max-w-md space-y-3">
        <Field label="Current password" error={errors.current_password?.message ?? (wrongCurrent ? 'Your current password is incorrect.' : server.current_password)}>
          {(f) => <Input {...register('current_password')} id={f.id} type="password" autoComplete="current-password" invalid={f.invalid} aria-describedby={f.describedBy} />}
        </Field>
        <Field label="New password" hint={`At least ${MIN_PASSWORD} characters, not a common password.`} error={errors.new_password?.message ?? server.new_password}>
          {(f) => <Input {...register('new_password')} id={f.id} type="password" autoComplete="new-password" invalid={f.invalid} aria-describedby={f.describedBy} />}
        </Field>
        <Field label="Confirm new password" error={errors.confirm?.message}>
          {(f) => <Input {...register('confirm')} id={f.id} type="password" autoComplete="new-password" invalid={f.invalid} aria-describedby={f.describedBy} />}
        </Field>
        <p className="text-xs text-slate-600">Changing your password signs you out on every device.</p>
        {showNotice ? <ErrorNotice error={change.error} /> : null}
        {change.cooldown > 0 ? (
          <p role="status" className="text-sm text-slate-700">Too many attempts. You can try again in {change.cooldown} s.</p>
        ) : null}
        <Button type="submit" variant="primary" disabled={change.blocked}>
          {change.pending ? 'Changing...' : change.cooldown > 0 ? `Wait ${change.cooldown} s` : 'Change password'}
        </Button>
      </form>
    </Card>
  );
}
