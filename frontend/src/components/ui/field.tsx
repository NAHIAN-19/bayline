import { useId, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes } from 'react';
import { cn } from '@/lib/cn';

const CONTROL =
  'block w-full rounded-md border bg-white px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 disabled:bg-slate-100 disabled:text-slate-500';

interface FieldProps {
  label: string;
  error?: string | string[];
  hint?: string;
  children: (ids: { id: string; describedBy: string | undefined; invalid: boolean }) => ReactNode;
  className?: string;
}

/** Label + control + hint + error, wired with htmlFor / aria-describedby / aria-invalid. */
export function Field({ label, error, hint, children, className }: FieldProps) {
  const id = useId();
  const messages = Array.isArray(error) ? error : error ? [error] : [];
  const invalid = messages.length > 0;
  const describedBy = [invalid ? `${id}-err` : null, hint ? `${id}-hint` : null].filter(Boolean).join(' ') || undefined;
  return (
    <div className={cn('space-y-1', className)}>
      <label htmlFor={id} className="block text-sm font-medium text-slate-800">
        {label}
      </label>
      {children({ id, describedBy, invalid })}
      {hint ? (
        <p id={`${id}-hint`} className="text-xs text-slate-600">
          {hint}
        </p>
      ) : null}
      {invalid ? (
        <p id={`${id}-err`} role="alert" className="text-xs font-medium text-red-700">
          {messages.join(' ')}
        </p>
      ) : null}
    </div>
  );
}

type ControlProps<T> = T & { invalid?: boolean };

export function Input({ invalid, className, ...rest }: ControlProps<InputHTMLAttributes<HTMLInputElement>>) {
  return (
    <input
      aria-invalid={invalid || undefined}
      className={cn(CONTROL, invalid ? 'border-red-500' : 'border-slate-300', className)}
      {...rest}
    />
  );
}

export function Select({ invalid, className, ...rest }: ControlProps<SelectHTMLAttributes<HTMLSelectElement>>) {
  return (
    <select
      aria-invalid={invalid || undefined}
      className={cn(CONTROL, invalid ? 'border-red-500' : 'border-slate-300', className)}
      {...rest}
    />
  );
}
