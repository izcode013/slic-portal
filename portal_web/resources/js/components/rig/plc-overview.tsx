import { Deferred, router, usePage } from '@inertiajs/react';
import { useEcho } from '@laravel/echo-react';
import {
    Binary,
    BookOpen,
    Download,
    GitBranch,
    List,
    RefreshCw,
} from 'lucide-react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { DocList } from '@/components/rig/knowledge-sheet';
import { PlcDetails } from '@/components/rig/plc-details';
import { PlcLadder } from '@/components/rig/plc-ladder';
import { PlcProgramTags } from '@/components/rig/plc-program-tags';
import { StatusDot } from '@/components/status-dot';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { Spinner } from '@/components/ui/spinner';
import { toast } from 'sonner';
import { localTime, rigParam, sendJson } from '@/lib/http';
import { cn } from '@/lib/utils';
import { live } from '@/routes/rigs';
import type { KbDoc, Plc, PlcSnapshot, Rig } from '@/types/portal';

type Panel = 'ladder' | 'tags' | 'program-tags' | 'docs' | null;

function changeText(changes?: {
    blocks_added?: string[];
    blocks_removed?: string[];
    blocks_changed?: string[];
    rungs_added?: string[];
    rungs_removed?: string[];
    rungs_changed?: string[];
}): string {
    if (!changes) {
        return '';
    }
    const parts: string[] = [];
    const add = (label: string, items?: string[]) => {
        if (items?.length) {
            parts.push(`${label}: ${items.length}`);
        }
    };
    add('blocks added', changes.blocks_added);
    add('blocks removed', changes.blocks_removed);
    add('blocks changed', changes.blocks_changed);
    add('rungs added', changes.rungs_added);
    add('rungs removed', changes.rungs_removed);
    add('rungs changed', changes.rungs_changed);

    return parts.length ? parts.join(', ') : 'No block or rung changes';
}

function refreshedLabel(at?: string | null, version?: string | null): string {
    if (!at && !version) {
        return '';
    }
    const when = at ? new Date(at) : null;
    const time =
        when && !Number.isNaN(when.getTime())
            ? when.toLocaleString()
            : at || '';

    return `Last refreshed ${time || '—'} · reader v${version || '—'}`;
}

function programLine(plc: Plc): string {
    const p = plc.program;

    if (!p) {
        return 'Program unknown';
    }

    const name = p.name || p.pack || 'Program';

    return p.has_program
        ? `${name} · Version ${p.number ?? p.label}`
        : 'No program yet';
}

function PlcRow({
    plc,
    snap,
    selected,
    docs,
    onSplit,
}: {
    plc: Plc;
    snap?: PlcSnapshot;
    selected: boolean;
    docs?: KbDoc[];
    onSplit?: (doc: KbDoc) => void;
}) {
    const [open, setOpen] = useState(false);
    const [panel, setPanel] = useState<Panel>(null);
    const ref = useRef<HTMLLIElement>(null);

    useEffect(() => {
        if (selected) {
            ref.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }
    }, [selected]);

    function togglePanel(next: Panel) {
        setPanel((cur) => (cur === next ? null : next));
    }

    const hasProgram = Boolean(plc.program?.has_program);
    const [csvError, setCsvError] = useState<string | null>(null);
    const [csvBusy, setCsvBusy] = useState(false);
    const role = usePage().props.auth.user?.role;
    const canRefresh = role === 'Admin' || role === 'Technician';
    const [refreshBusy, setRefreshBusy] = useState(false);
    const [refreshError, setRefreshError] = useState<string | null>(null);
    const [ladderReload, setLadderReload] = useState(0);
    const [refreshedAt, setRefreshedAt] = useState(
        plc.program?.refreshed_at ?? null,
    );
    const [readerVersion, setReaderVersion] = useState(
        plc.program?.importer_version ?? plc.program?.reader_version ?? null,
    );
    const [readerStale, setReaderStale] = useState(
        Boolean(plc.program?.importer_stale),
    );

    useEffect(() => {
        setRefreshedAt(plc.program?.refreshed_at ?? null);
        setReaderVersion(
            plc.program?.importer_version ??
                plc.program?.reader_version ??
                null,
        );
        setReaderStale(Boolean(plc.program?.importer_stale));
    }, [
        plc.program?.refreshed_at,
        plc.program?.importer_version,
        plc.program?.reader_version,
        plc.program?.importer_stale,
    ]);

    const refreshLogic = async () => {
        setRefreshBusy(true);
        setRefreshError(null);
        try {
            const result = await sendJson<{
                message: string;
                refreshed_at?: string;
                importer_version?: string;
                changes?: Parameters<typeof changeText>[0];
            }>(
                'POST',
                `/rigs/${rigParam(plc.rig_id)}/plcs/${encodeURIComponent(plc.id)}/program/refresh`,
            );
            setRefreshedAt(result.refreshed_at ?? new Date().toISOString());
            setReaderVersion(result.importer_version ?? readerVersion);
            setReaderStale(false);
            setPanel('ladder');
            setLadderReload((n) => n + 1);
            const changes = changeText(result.changes);
            toast.success(
                changes ? `${result.message}. ${changes}` : result.message,
            );
            router.reload();
        } catch (e) {
            setRefreshError(e instanceof Error ? e.message : String(e));
        } finally {
            setRefreshBusy(false);
        }
    };

    const downloadCsv = async () => {
        setCsvBusy(true);
        setCsvError(null);
        try {
            const res = await fetch(
                `/rigs/${rigParam(plc.rig_id)}/plcs/${encodeURIComponent(plc.id)}/program-tags.csv`,
                { credentials: 'same-origin' },
            );
            if (!res.ok) {
                const body = (await res.json().catch(() => ({}))) as {
                    message?: string;
                };
                throw new Error(body.message || `CSV failed (${res.status})`);
            }
            const blob = await res.blob();
            const header = res.headers.get('Content-Disposition') || '';
            const match = header.match(/filename="?([^";]+)"?/i);
            const href = URL.createObjectURL(blob);
            const link = document.createElement('a');
            link.href = href;
            link.download = match?.[1] || `${plc.name}-program-tags.csv`;
            link.click();
            URL.revokeObjectURL(href);
        } catch (e) {
            setCsvError(e instanceof Error ? e.message : String(e));
        } finally {
            setCsvBusy(false);
        }
    };
    // Ladder can open offline to show structure (or a clear format message). Live tags still need online.
    const canLadder = plc.online || hasProgram;

    return (
        <li
            ref={ref}
            className={cn(
                'overflow-hidden rounded-xl border bg-card transition-shadow',
                selected && 'ring-2 ring-primary',
            )}
        >
            <button
                type="button"
                aria-expanded={open}
                onClick={() => setOpen((o) => !o)}
                className="flex w-full items-start gap-3 px-4 py-3 text-left hover:bg-muted/50"
            >
                <StatusDot online={plc.online} className="mt-1.5" />
                <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium">{plc.name}</span>
                        <Badge variant={plc.online ? 'default' : 'secondary'}>
                            {plc.online ? 'Online' : 'Offline'}
                        </Badge>
                    </div>
                    {plc.equipment && (
                        <p className="mt-0.5 text-sm font-semibold">
                            {plc.equipment}
                        </p>
                    )}
                    <p className="truncate font-mono text-xs text-muted-foreground">
                        {plc.host}
                    </p>
                    <p className="mt-1 text-xs text-muted-foreground">
                        {programLine(plc)}
                    </p>
                </div>
                <dl className="hidden shrink-0 grid-cols-2 gap-x-4 gap-y-0.5 text-right text-xs sm:grid">
                    <dt className="text-muted-foreground">Uptime</dt>
                    <dd className="tabular-nums">
                        {plc.online ? plc.uptime_label || '—' : 'Offline'}
                    </dd>
                    <dt className="text-muted-foreground">Ping</dt>
                    <dd className="tabular-nums">
                        {plc.latency_ms != null
                            ? `${Math.round(plc.latency_ms)} ms`
                            : '—'}
                    </dd>
                </dl>
            </button>

            {open && (
                <div className="space-y-3 border-t px-4 py-3">
                    <section className="space-y-2">
                        <h3 className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
                            Overview
                        </h3>
                        <dl className="grid gap-2 text-sm sm:grid-cols-2">
                            <div>
                                <dt className="text-xs text-muted-foreground">
                                    Program
                                </dt>
                                <dd className="font-medium">
                                    {plc.program?.has_program
                                        ? plc.program.name ||
                                          plc.program.pack ||
                                          'Program'
                                        : '—'}
                                </dd>
                            </div>
                            <div>
                                <dt className="text-xs text-muted-foreground">
                                    Version
                                </dt>
                                <dd className="font-medium">
                                    {plc.program?.has_program
                                        ? `Version ${plc.program.number}`
                                        : 'No program yet'}
                                </dd>
                            </div>
                            <div>
                                <dt className="text-xs text-muted-foreground">
                                    Uptime
                                </dt>
                                <dd className="tabular-nums">
                                    {plc.online
                                        ? plc.uptime_label || '—'
                                        : 'Offline'}
                                </dd>
                            </div>
                            <div>
                                <dt className="text-xs text-muted-foreground">
                                    Ping
                                </dt>
                                <dd className="tabular-nums">
                                    {plc.latency_ms != null
                                        ? `${Math.round(plc.latency_ms)} ms`
                                        : '—'}
                                </dd>
                            </div>
                        </dl>
                        <PlcDetails
                            plc={plc}
                            omit={['equipment']}
                            className="border-t pt-3"
                        />
                        {plc.notes && (
                            <p className="text-xs text-muted-foreground">
                                {plc.notes}
                            </p>
                        )}
                    </section>

                    <div
                        role="tablist"
                        aria-label={`${plc.name} tools`}
                        className="flex flex-wrap gap-2"
                    >
                        <Button
                            type="button"
                            size="sm"
                            variant={panel === 'ladder' ? 'default' : 'outline'}
                            disabled={!canLadder}
                            title={
                                canLadder
                                    ? plc.online
                                        ? 'Ladder logic'
                                        : 'Ladder structure (PLC offline — monitors blank)'
                                    : 'Upload a program under Admin → Programs'
                            }
                            onClick={() => togglePanel('ladder')}
                        >
                            <GitBranch />
                            Ladder logic
                        </Button>
                        {canRefresh && (
                            <span
                                className="inline-flex flex-col items-start gap-1"
                                title={
                                    !hasProgram
                                        ? 'Upload a program first'
                                        : readerStale
                                          ? 'Logic was built with an older reader. Refresh to update'
                                          : 'Refresh logic'
                                }
                            >
                                <Button
                                    type="button"
                                    size="sm"
                                    variant="outline"
                                    className="relative"
                                    disabled={!hasProgram || refreshBusy}
                                    title={
                                        !hasProgram
                                            ? 'Upload a program first'
                                            : readerStale
                                              ? 'Logic was built with an older reader. Refresh to update'
                                              : 'Refresh logic'
                                    }
                                    onClick={() => void refreshLogic()}
                                >
                                    {refreshBusy ? <Spinner /> : <RefreshCw />}
                                    Refresh logic
                                    {readerStale && hasProgram && (
                                        <span className="absolute top-1 right-1 size-1.5 rounded-full bg-amber-500" />
                                    )}
                                </Button>
                                {hasProgram && (
                                    <span className="text-[11px] text-muted-foreground">
                                        {refreshedLabel(
                                            refreshedAt,
                                            readerVersion,
                                        )}
                                    </span>
                                )}
                            </span>
                        )}
                        <Button
                            type="button"
                            size="sm"
                            variant={
                                panel === 'program-tags' ? 'default' : 'outline'
                            }
                            disabled={!hasProgram}
                            title={
                                hasProgram
                                    ? 'Tags from the uploaded program'
                                    : 'Upload a program under Admin → Programs'
                            }
                            onClick={() => togglePanel('program-tags')}
                        >
                            <List />
                            Program tags
                        </Button>
                        <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            disabled={!hasProgram || csvBusy}
                            title={
                                hasProgram
                                    ? `Create a CSV of the program tags for ${plc.name}`
                                    : 'Upload a program under Admin → Programs'
                            }
                            onClick={() => void downloadCsv()}
                        >
                            {csvBusy ? <Spinner /> : <Download />}
                            Create CSV
                        </Button>
                        <Button
                            type="button"
                            size="sm"
                            variant={panel === 'tags' ? 'default' : 'outline'}
                            disabled={!plc.online}
                            title={
                                plc.online
                                    ? 'Live tag values'
                                    : 'Connect to the PLC to read tags'
                            }
                            onClick={() => togglePanel('tags')}
                        >
                            <Binary />
                            Live tag values
                        </Button>
                        <Button
                            type="button"
                            size="sm"
                            variant={panel === 'docs' ? 'default' : 'outline'}
                            onClick={() => togglePanel('docs')}
                        >
                            <BookOpen />
                            Documentation
                        </Button>
                    </div>

                    {csvError && (
                        <p className="text-sm text-destructive">{csvError}</p>
                    )}
                    {refreshError && (
                        <p className="text-sm text-destructive">
                            {refreshError}
                        </p>
                    )}

                    {panel === 'program-tags' && hasProgram && (
                        <PlcProgramTags
                            rigId={plc.rig_id}
                            plcId={plc.id}
                            plcName={plc.name}
                        />
                    )}

                    {panel === 'ladder' && canLadder && (
                        <PlcLadder
                            rigId={plc.rig_id}
                            plcId={plc.id}
                            tick={snap?.time}
                            reload={ladderReload}
                        />
                    )}

                    {panel === 'tags' && plc.online && (
                        <div className="space-y-1">
                            {snap?.time && (
                                <p className="text-xs text-muted-foreground">
                                    {localTime(snap.time)}
                                </p>
                            )}
                            {!snap ? (
                                <p className="flex items-center gap-2 py-2 text-sm text-muted-foreground">
                                    <Spinner /> Reading the PLC…
                                </p>
                            ) : snap.error ? (
                                <p className="py-2 text-sm text-destructive">
                                    {snap.error}
                                </p>
                            ) : (
                                <pre className="max-h-[60vh] overflow-auto rounded-md bg-muted p-3 font-mono text-xs leading-relaxed whitespace-pre-wrap">
                                    {snap.live_text || 'No values returned.'}
                                </pre>
                            )}
                        </div>
                    )}

                    {panel === 'docs' && (
                        <Deferred
                            data="docs"
                            fallback={
                                <div className="space-y-2 py-2">
                                    <Skeleton className="h-8 w-full" />
                                    <Skeleton className="h-16 w-full" />
                                </div>
                            }
                        >
                            <div className="-mx-4">
                                <DocList docs={docs ?? []} onSplit={onSplit} />
                            </div>
                        </Deferred>
                    )}
                </div>
            )}
        </li>
    );
}

/** PLCs on one rig: open a row for overview, program, ladder, live tags and docs. */
export function PlcOverview({
    rig,
    channel,
    selectedPlc,
    docs,
    onSplit,
}: {
    rig: Rig;
    channel: string;
    selectedPlc?: string | null;
    docs?: KbDoc[];
    onSplit?: (doc: KbDoc) => void;
}) {
    const [snaps, setSnaps] = useState<Record<string, PlcSnapshot>>({});
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState<string | null>(null);

    const store = (s: PlcSnapshot) =>
        setSnaps((cur) => ({ ...cur, [s.plc_id]: s }));

    useEcho<PlcSnapshot>(channel, '.plc.live', store, [channel]);

    const refresh = useCallback(async () => {
        setLoading(true);
        setError(null);

        try {
            const res = await sendJson<{ snapshots: PlcSnapshot[] }>(
                'POST',
                live.url(rigParam(rig.id)),
            );
            setSnaps(
                Object.fromEntries(res.snapshots.map((s) => [s.plc_id, s])),
            );
        } catch (e) {
            setError(e instanceof Error ? e.message : String(e));
        } finally {
            setLoading(false);
        }
    }, [rig.id]);

    useEffect(() => {
        setSnaps({});

        if (rig.plcs.some((p) => p.online)) {
            void refresh();
        }
        // Only on opening a rig; the websocket keeps values fresh afterwards.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [rig.id]);

    return (
        <div className="space-y-3">
            <div className="flex items-center justify-between gap-2">
                <p className="text-sm text-muted-foreground">
                    {rig.plc_online}/{rig.plc_total} PLCs reporting. Open a PLC
                    for its program, ladder, live tags and documentation.
                </p>
                <Button
                    variant="outline"
                    size="sm"
                    onClick={refresh}
                    disabled={loading || rig.plc_online === 0}
                >
                    {loading ? <Spinner /> : <RefreshCw />}
                    Refresh
                </Button>
            </div>
            {error && <p className="text-sm text-destructive">{error}</p>}
            <ul className="space-y-3">
                {rig.plcs.map((plc) => (
                    <PlcRow
                        key={plc.id}
                        plc={plc}
                        snap={snaps[plc.id]}
                        selected={plc.id === selectedPlc}
                        docs={docs}
                        onSplit={onSplit}
                    />
                ))}
            </ul>
            {!rig.plcs.length && (
                <p className="py-12 text-center text-sm text-muted-foreground">
                    This rig has no PLCs yet.
                </p>
            )}
        </div>
    );
}
