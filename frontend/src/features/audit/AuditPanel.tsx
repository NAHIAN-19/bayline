import { useState } from 'react';
import type { HistoryFilters } from '@/api/endpoints';
import type { AuditItem, Snapshot } from '@/api/schemas';
import { allDirections } from '@/lib/topology';
import { AuditFilters } from './AuditFilters';
import { AuditResults } from './AuditResults';

export function AuditPanel({ snapshot, subscribeAudit }: { snapshot: Snapshot; subscribeAudit: (cb: (item: AuditItem) => void) => () => void }) {
  const [filters, setFilters] = useState<HistoryFilters>({});
  return (
    <div className="space-y-4">
      <AuditFilters directions={allDirections(snapshot.config.phase_groups)} onApply={setFilters} />
      <AuditResults key={`${snapshot.id}:${JSON.stringify(filters)}`} junctionId={snapshot.id} filters={filters} subscribeAudit={subscribeAudit} />
    </div>
  );
}
