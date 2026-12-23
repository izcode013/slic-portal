import { Head, Link } from '@inertiajs/react';
import { useConnectionStatus } from '@laravel/echo-react';
import { Activity, Cpu, MessageSquare, Search, Server } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import { StatusDot } from '@/components/status-dot';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group';
import { useRigs } from '@/hooks/use-rigs';
import { rigParam } from '@/lib/http';
import { show as rigShow } from '@/routes/rigs';
import type { Rig } from '@/types/portal';

type Filter = 'all' | 'online' | 'offline';

function useNow(everyMs: number): number {
    const [now, setNow] = useState(() => Date.now());

    useEffect(() => {
        const timer = window.setInterval(() => setNow(Date.now()), everyMs);

        return () => window.clearInterval(timer);
    }, [everyMs]);

    return now;
}

function timeAgo(iso: string | null | undefined, now: number): string {
    if (!iso) {
        return 'never';
    }

    const s = Math.max(0, (now - new Date(iso).getTime()) / 1000);

    if (s < 60) {
        return `${Math.round(s)}s ago`;
    }

    if (s < 3600) {
        return `${Math.round(s / 60)} min ago`;
    }

    return new Date(iso).toLocaleTimeString();
}

function SummaryCard({
    icon: Icon,
    label,
    value,
    hint,
}: {
    icon: typeof Server;
    label: string;
    value: string;
    hint?: string;
}) {
    return (
        <Card className="gap-2 py-4">
            <CardHeader className="flex flex-row items-center justify-between px-4">
                <CardTitle className="text-sm font-medium text-muted-foreground">
                    {label}
                </CardTitle>
                <Icon className="size-4 text-muted-foreground" />
            </CardHeader>
            <CardContent className="px-4">
                <div className="text-2xl font-semibold tabular-nums">
                    {value}
                </div>
                {hint && (
                    <p className="text-xs text-muted-foreground">{hint}</p>
                )}
            </CardContent>
        </Card>
    );
}

function RigCard({ rig }: { rig: Rig }) {
    const online = rig.plc_online > 0;

    return (
        <Link
            href={rigShow.url({ rig: rigParam(rig.id) })}
            prefetch
            className="group rounded-xl focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
        >
            <Card className="h-full gap-3 py-4 transition-colors group-hover:border-primary/40">
                <CardHeader className="flex flex-row items-start justify-between gap-2 px-4">
                    <div className="min-w-0">
                        <CardTitle className="truncate text-base">
                            {rig.name}
                        </CardTitle>
                        <p className="truncate text-xs text-muted-foreground">
                            {rig.site || 'No site set'}
                        </p>
                    </div>
                    <Badge
                        className={
                            online
                                ? 'border-transparent bg-emerald-600 text-white dark:bg-success dark:text-success-foreground'
                                : 'border-transparent bg-red-600 text-white dark:bg-muted dark:text-foreground'
                        }
                    >
                        <StatusDot
                            online={online}
                            className={
                                online
                                    ? 'bg-white shadow-none'
                                    : 'bg-white/90 shadow-none'
                            }
                        />
                        {online ? 'Online' : 'Offline'}
                    </Badge>
                </CardHeader>
                <CardContent className="space-y-1.5 px-4">
                    <p className="text-sm text-muted-foreground">
                        <span className="font-medium text-foreground tabular-nums">
                            {rig.plc_online}/{rig.plc_total}
                        </span>{' '}
                        PLCs reporting
                    </p>
                    <ul className="flex flex-wrap gap-1.5">
                        {rig.plcs.map((p) => (
                            <li
                                key={p.id}
                                className="flex items-center gap-1.5 rounded-md border px-1.5 py-0.5 text-xs"
                                title={p.host}
                            >
                                <StatusDot online={p.online} />
                                {p.name}
                            </li>
                        ))}
                    </ul>
                </CardContent>
            </Card>
        </Link>
    );
}

export default function RigsIndex({ apiError }: { apiError: string | null }) {
    const status = useRigs();
    const socket = useConnectionStatus();
    const now = useNow(2000);
    const [query, setQuery] = useState('');
    const [filter, setFilter] = useState<Filter>('all');
    const { summary } = status;

    const rigs = useMemo(() => {
        const q = query.trim().toLowerCase();

        return status.rigs.filter((r) => {
            const online = r.plc_online > 0;

            if (filter === 'online' && !online) {
                return false;
            }

            if (filter === 'offline' && online) {
                return false;
            }

            return (
                !q ||
                r.name.toLowerCase().includes(q) ||
                r.site.toLowerCase().includes(q) ||
                r.plcs.some((p) => p.name.toLowerCase().includes(q))
            );
        });
    }, [status.rigs, query, filter]);

    return (
        <>
            <Head title="Rigs" />
            <div className="flex flex-1 flex-col gap-4 p-4">
                <div className="flex flex-wrap items-end justify-between gap-2">
                    <div>
                        <h1 className="text-xl font-semibold">Rigs</h1>
                        <p className="text-sm text-muted-foreground">
                            Status updates live every few seconds.
                        </p>
                    </div>
                    <span className="flex items-center gap-2 text-xs text-muted-foreground">
                        <StatusDot online={socket === 'connected'} />
                        {socket === 'connected'
                            ? `Live · checked ${timeAgo(status.checked_at, now)}`
                            : `Live updates ${socket}`}
                    </span>
                </div>

                {(apiError || status.error) && (
                    <Alert variant="destructive">
                        <AlertDescription>
                            {apiError || status.error}
                        </AlertDescription>
                    </Alert>
                )}

                <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                    <SummaryCard
                        icon={Server}
                        label="Rigs online"
                        value={`${summary.rigs_online}/${summary.rigs_total}`}
                    />
                    <SummaryCard
                        icon={Cpu}
                        label="PLCs reporting"
                        value={`${summary.plcs_online}/${summary.plcs_total}`}
                    />
                    <SummaryCard
                        icon={MessageSquare}
                        label="Questions today"
                        value={String(summary.questions_today)}
                    />
                    <SummaryCard
                        icon={Activity}
                        label="Last check"
                        value={timeAgo(status.checked_at, now)}
                    />
                </div>

                <div className="flex flex-wrap items-center gap-2">
                    <div className="relative max-w-sm flex-1">
                        <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
                        <Input
                            value={query}
                            onChange={(e) => setQuery(e.target.value)}
                            placeholder="Search rigs, sites or PLCs"
                            className="pl-8"
                        />
                    </div>
                    <ToggleGroup
                        type="single"
                        variant="outline"
                        value={filter}
                        onValueChange={(v) => v && setFilter(v as Filter)}
                    >
                        <ToggleGroupItem value="all">All</ToggleGroupItem>
                        <ToggleGroupItem value="online">Online</ToggleGroupItem>
                        <ToggleGroupItem value="offline">
                            Offline
                        </ToggleGroupItem>
                    </ToggleGroup>
                </div>

                {rigs.length ? (
                    <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
                        {rigs.map((rig) => (
                            <RigCard key={rig.id} rig={rig} />
                        ))}
                    </div>
                ) : (
                    <p className="py-12 text-center text-sm text-muted-foreground">
                        {status.rigs.length
                            ? 'No rigs match your search.'
                            : 'No rigs yet.'}
                    </p>
                )}
            </div>
        </>
    );
}

RigsIndex.layout = {
    breadcrumbs: [],
};
