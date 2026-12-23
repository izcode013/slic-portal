import {
    ChevronLeft,
    ChevronRight,
    CircleAlert,
    Download,
    History,
    RotateCw,
} from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
    Select,
    SelectContent,
    SelectItem,
    SelectTrigger,
    SelectValue,
} from '@/components/ui/select';
import { Spinner } from '@/components/ui/spinner';
import { sendJson } from '@/lib/http';
import { cn } from '@/lib/utils';

const ALL = '__all__';

type AuditRow = {
    id: number;
    at: string;
    at_local: string;
    username: string | null;
    role: string | null;
    action: string;
    target: string | null;
    result: string;
    ip_address: string | null;
};

type AuditPage = {
    data: AuditRow[];
    current_page: number;
    last_page: number;
    total: number;
    users: string[];
    actions: string[];
    timezone: string;
};

type Filters = {
    user: string;
    action: string;
    from: string;
    to: string;
    search: string;
};

const EMPTY: Filters = { user: ALL, action: ALL, from: '', to: '', search: '' };

function queryString(f: Filters, page?: number): string {
    const p = new URLSearchParams();
    if (f.user !== ALL) {
        p.set('user', f.user);
    }
    if (f.action !== ALL) {
        p.set('action', f.action);
    }
    if (f.from) {
        p.set('from', f.from);
    }
    if (f.to) {
        p.set('to', f.to);
    }
    if (f.search.trim()) {
        p.set('search', f.search.trim());
    }
    if (page && page > 1) {
        p.set('page', String(page));
    }

    return p.toString();
}

/** Admin tools -> System: read-only Activity log with filters, paging and CSV export. */
export function ActivityLog() {
    const [filters, setFilters] = useState<Filters>(EMPTY);
    const [search, setSearch] = useState('');
    const [page, setPage] = useState(1);
    const [data, setData] = useState<AuditPage | null>(null);
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const [reloadKey, setReloadKey] = useState(0);

    // Debounce the search box into the filters.
    useEffect(() => {
        const t = window.setTimeout(() => {
            setFilters((f) => (f.search === search ? f : { ...f, search }));
            setPage(1);
        }, 300);

        return () => window.clearTimeout(t);
    }, [search]);

    useEffect(() => {
        let cancelled = false;
        setLoading(true);
        setError(null);
        const qs = queryString(filters, page);
        sendJson<AuditPage>('GET', `/admin/activity-log${qs ? `?${qs}` : ''}`)
            .then((res) => {
                if (!cancelled) {
                    setData(res);
                }
            })
            .catch((e: unknown) => {
                if (!cancelled) {
                    setError(e instanceof Error ? e.message : String(e));
                }
            })
            .finally(() => {
                if (!cancelled) {
                    setLoading(false);
                }
            });

        return () => {
            cancelled = true;
        };
    }, [filters, page, reloadKey]);

    const csvUrl = useMemo(() => {
        const qs = queryString(filters);

        return `/admin/activity-log/csv${qs ? `?${qs}` : ''}`;
    }, [filters]);

    function update(patch: Partial<Filters>) {
        setFilters((f) => ({ ...f, ...patch }));
        setPage(1);
    }

    const rows = data?.data ?? [];
    const filtered =
        filters.user !== ALL ||
        filters.action !== ALL ||
        filters.from !== '' ||
        filters.to !== '' ||
        filters.search.trim() !== '';

    return (
        <div className="space-y-4 rounded-lg border p-4">
            <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="space-y-1">
                    <h3 className="flex items-center gap-2 font-medium">
                        <History className="size-4" />
                        Activity log
                    </h3>
                    <p className="text-sm text-muted-foreground">
                        What users did in the portal: sign-ins, uploads,
                        settings and other changes. Read-only; rows are never
                        edited. Times are this PC&apos;s local time
                        {data?.timezone ? ` (${data.timezone})` : ''}.
                    </p>
                </div>
                <div className="flex gap-2">
                    <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        onClick={() => setReloadKey((k) => k + 1)}
                        disabled={loading}
                    >
                        {loading ? <Spinner /> : <RotateCw />}
                        Refresh
                    </Button>
                    <Button asChild variant="outline" size="sm">
                        <a href={csvUrl}>
                            <Download />
                            Download CSV
                        </a>
                    </Button>
                </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
                <div className="space-y-1">
                    <Label>User</Label>
                    <Select
                        value={filters.user}
                        onValueChange={(v) => update({ user: v })}
                    >
                        <SelectTrigger size="sm" className="w-full">
                            <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                            <SelectItem value={ALL}>All users</SelectItem>
                            {(data?.users ?? []).map((u) => (
                                <SelectItem key={u} value={u}>
                                    {u}
                                </SelectItem>
                            ))}
                        </SelectContent>
                    </Select>
                </div>
                <div className="space-y-1">
                    <Label>Action</Label>
                    <Select
                        value={filters.action}
                        onValueChange={(v) => update({ action: v })}
                    >
                        <SelectTrigger size="sm" className="w-full">
                            <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                            <SelectItem value={ALL}>All actions</SelectItem>
                            {(data?.actions ?? []).map((a) => (
                                <SelectItem key={a} value={a}>
                                    {a}
                                </SelectItem>
                            ))}
                        </SelectContent>
                    </Select>
                </div>
                <div className="space-y-1">
                    <Label htmlFor="activity-from">From</Label>
                    <Input
                        id="activity-from"
                        type="date"
                        className="h-8"
                        value={filters.from}
                        onChange={(e) => update({ from: e.target.value })}
                    />
                </div>
                <div className="space-y-1">
                    <Label htmlFor="activity-to">To</Label>
                    <Input
                        id="activity-to"
                        type="date"
                        className="h-8"
                        value={filters.to}
                        onChange={(e) => update({ to: e.target.value })}
                    />
                </div>
                <div className="space-y-1">
                    <Label htmlFor="activity-search">Search</Label>
                    <Input
                        id="activity-search"
                        type="search"
                        className="h-8"
                        placeholder="User, target, IP…"
                        value={search}
                        onChange={(e) => setSearch(e.target.value)}
                        maxLength={200}
                    />
                </div>
            </div>

            {error && <p className="text-sm text-destructive-text">{error}</p>}

            <div className="overflow-x-auto rounded-md border">
                <table className="w-full text-left text-xs">
                    <thead className="bg-muted/60 text-[11px] text-muted-foreground">
                        <tr>
                            <th className="px-2.5 py-1.5 font-medium">Time</th>
                            <th className="px-2 py-1.5 font-medium">User</th>
                            <th className="px-2 py-1.5 font-medium">Role</th>
                            <th className="px-2 py-1.5 font-medium">Action</th>
                            <th className="px-2 py-1.5 font-medium">Target</th>
                            <th className="px-2 py-1.5 font-medium">Result</th>
                            <th className="px-2.5 py-1.5 font-medium">IP</th>
                        </tr>
                    </thead>
                    <tbody className="divide-y">
                        {rows.map((r) => (
                            <tr key={r.id} className="align-top">
                                <td className="px-2.5 py-1.5 font-mono whitespace-nowrap">
                                    {r.at_local}
                                </td>
                                <td className="px-2 py-1.5">
                                    {r.username || '—'}
                                </td>
                                <td className="px-2 py-1.5 text-muted-foreground">
                                    {r.role || '—'}
                                </td>
                                <td className="px-2 py-1.5 font-mono">
                                    {r.action}
                                </td>
                                <td
                                    className="max-w-[16rem] truncate px-2 py-1.5"
                                    title={r.target || undefined}
                                >
                                    {r.target || '—'}
                                </td>
                                <td className="px-2 py-1.5">
                                    <Badge
                                        variant="secondary"
                                        className={cn(
                                            'h-5 px-1.5 text-[10px]',
                                            r.result === 'ok'
                                                ? 'bg-emerald-500/15 text-emerald-800 dark:bg-success/20 dark:text-success'
                                                : 'bg-red-500/15 text-red-800 dark:border-destructive dark:bg-destructive-surface dark:text-destructive-text',
                                        )}
                                    >
                                        {r.result !== 'ok' && (
                                            <CircleAlert aria-hidden />
                                        )}
                                        {r.result}
                                    </Badge>
                                </td>
                                <td className="px-2.5 py-1.5 font-mono whitespace-nowrap text-muted-foreground">
                                    {r.ip_address || '—'}
                                </td>
                            </tr>
                        ))}
                    </tbody>
                </table>
                {!loading && rows.length === 0 && (
                    <p className="px-3 py-4 text-sm text-muted-foreground">
                        {filtered
                            ? 'No activity matches these filters.'
                            : 'No activity recorded yet.'}
                    </p>
                )}
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
                <span>
                    {data
                        ? `${data.total} ${data.total === 1 ? 'row' : 'rows'}`
                        : ''}
                </span>
                <div className="flex items-center gap-2">
                    <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={loading || !data || data.current_page <= 1}
                        onClick={() => setPage((p) => Math.max(1, p - 1))}
                    >
                        <ChevronLeft />
                        Previous
                    </Button>
                    <span>
                        Page {data?.current_page ?? 1} of{' '}
                        {Math.max(1, data?.last_page ?? 1)}
                    </span>
                    <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={
                            loading ||
                            !data ||
                            data.current_page >= data.last_page
                        }
                        onClick={() => setPage((p) => p + 1)}
                    >
                        Next
                        <ChevronRight />
                    </Button>
                </div>
            </div>
        </div>
    );
}
