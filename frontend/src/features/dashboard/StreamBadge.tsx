import { Radio } from 'lucide-react';
import { Badge, type Tone } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import type { StreamStatus } from '@/realtime/JunctionStream';

const VIEW: Record<StreamStatus, { tone: Tone; text: string }> = {
  connecting: { tone: 'neutral', text: 'Connecting...' },
  live: { tone: 'green', text: 'Live' },
  polling: { tone: 'amber', text: 'Live stream reconnecting - polling' },
  gone: { tone: 'red', text: 'Junction no longer exists' },
  auth: { tone: 'red', text: 'Signed out' },
};

export function StreamBadge({ status, onRetry }: { status: StreamStatus; onRetry: () => void }) {
  const view = VIEW[status];
  return (
    <span className="inline-flex items-center gap-2" data-testid="stream-badge">
      <Badge tone={view.tone}>
        <Radio aria-hidden="true" size={12} className={status === 'live' ? '' : 'bl-pulse'} /> {view.text}
      </Badge>
      {status === 'polling' ? (
        <Button size="sm" onClick={onRetry}>
          Reconnect now
        </Button>
      ) : null}
    </span>
  );
}
