import { Button } from './button';

/** Previous / Next for offset-paged lists that report a `total`. */
export function OffsetPager({
  offset,
  limit,
  total,
  shown,
  onChange,
  disabled,
}: {
  offset: number;
  limit: number;
  total: number;
  shown: number;
  onChange: (offset: number) => void;
  disabled?: boolean;
}) {
  const from = total === 0 ? 0 : offset + 1;
  const to = offset + shown;
  return (
    <nav aria-label="Pagination" className="flex flex-wrap items-center gap-3">
      <span className="text-xs text-slate-600" role="status">
        {total === 0 ? 'No results' : `Showing ${from} to ${to} of ${total}`}
      </span>
      <Button size="sm" disabled={disabled || offset <= 0} onClick={() => onChange(Math.max(0, offset - limit))}>
        Previous
      </Button>
      <Button size="sm" disabled={disabled || offset + limit >= total} onClick={() => onChange(offset + limit)}>
        Next
      </Button>
    </nav>
  );
}
