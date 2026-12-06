import { AlertTriangle } from 'lucide-react';
import { describeError } from '@/lib/errors';

/** Inline, accessible error box. Shows the X-Request-ID only for unexpected failures so it can be quoted. */
export function ErrorNotice({ error, className }: { error: unknown; className?: string }) {
  if (!error) return null;
  const view = describeError(error);
  return (
    <div role="alert" className={`flex gap-2 rounded-md border border-red-300 bg-red-50 p-3 text-sm text-red-900 ${className ?? ''}`}>
      <AlertTriangle aria-hidden="true" size={18} className="mt-0.5 shrink-0" />
      <div className="min-w-0">
        <p className="font-semibold">{view.title}</p>
        <p>{view.message}</p>
        {view.showRequestId && view.requestId ? (
          <p className="mt-1 text-xs">
            Reference: <code className="break-all rounded bg-red-100 px-1">{view.requestId}</code>
          </p>
        ) : null}
      </div>
    </div>
  );
}
