import type { JunctionListItem } from '@/api/schemas';
import { Field, Select } from '@/components/ui/field';

export function JunctionSwitcher({
  junctions,
  selected,
  onSelect,
}: {
  junctions: JunctionListItem[];
  selected: string | null;
  onSelect: (id: string) => void;
}) {
  return (
    <Field label="Junction" className="min-w-[14rem]">
      {(f) => (
        <Select id={f.id} value={selected ?? ''} onChange={(e) => onSelect(e.target.value)}>
          {junctions.map((j) => (
            <option key={j.id} value={j.id}>
              {j.code} - {j.name} ({j.mode.replace('_', ' ')})
            </option>
          ))}
        </Select>
      )}
    </Field>
  );
}
