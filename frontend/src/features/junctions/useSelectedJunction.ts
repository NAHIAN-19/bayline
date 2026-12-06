import { useCallback, useState } from 'react';
import type { JunctionListItem } from '@/api/schemas';

const KEY = 'bayline.junction';

function read(): string | null {
  try {
    return window.localStorage.getItem(KEY);
  } catch {
    return null;
  }
}

/** Persists only the junction id (never tokens or data). Falls back to the first junction if the stored one is gone. */
export function useSelectedJunction(list: JunctionListItem[] | undefined) {
  const [stored, setStored] = useState<string | null>(read);
  const select = useCallback((id: string) => {
    setStored(id);
    try {
      window.localStorage.setItem(KEY, id);
    } catch {
      // storage unavailable (private mode): the choice just lasts for this page view
    }
  }, []);
  const selected = list?.find((j) => j.id === stored)?.id ?? list?.[0]?.id ?? null;
  return [selected, select] as const;
}
