import { useSearchParams } from 'react-router';
import { Card } from '@/components/ui/card';
import { Tabs } from '@/components/ui/tabs';
import { DevicesPanel } from './DevicesPanel';
import { UsersPanel } from './UsersPanel';

const TAB_VALUES = ['users', 'devices'];

/** ADMIN only (the route sits behind RequireRole). */
export function AdminPage() {
  const [params, setParams] = useSearchParams();
  const requested = params.get('section');
  const tab = requested && TAB_VALUES.includes(requested) ? requested : 'users';
  return (
    <div className="space-y-4">
      <h1 className="text-xl font-bold">Administration</h1>
      <Card>
        <Tabs
          value={tab}
          onValueChange={(v) => setParams({ section: v }, { replace: true })}
          tabs={[
            { value: 'users', label: 'Users', content: <UsersPanel /> },
            { value: 'devices', label: 'Device keys', content: <DevicesPanel /> },
          ]}
        />
      </Card>
    </div>
  );
}
