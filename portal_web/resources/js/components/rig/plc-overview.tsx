import { Deferred, Link, router, usePage } from '@inertiajs/react';
import { useEcho } from '@laravel/echo-react';
import {
    ArrowLeft,
    BookOpen,
    ChevronDown,
    ChevronUp,
    GitBranch,
    List,
    RefreshCw,
} from 'lucide-react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useConfirmDownload } from '@/components/download-confirm';
import { DocList } from '@/components/rig/knowledge-sheet';
import { PlcDetails } from '@/components/rig/plc-details';
import { type LadderJumpTarget, PlcLadder } from '@/components/rig/plc-ladder';
import {
    PlcProgramTags,
    TAG_NOTE_ROLES,
} from '@/components/rig/plc-program-tags';
import { StatusDot } from '@/components/status-dot';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { Spinner } from '@/components/ui/spinner';
import { toast } from 'sonner';
import { fileStem } from '@/lib/download';
import { rigParam, sendJson } from '@/lib/http';
import {
    type HistoryTag,
    type HistoryView,
    openHistoryPage,
} from '@/lib/tag-history';
import { normTagAddress, useTagSelection } from '@/lib/tag-selection';
import { live } from '@/routes/rigs';
import type { KbDoc, Plc, PlcSnapshot, Rig } from '@/types/portal';

type Panel = PlcPanel | null;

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

export const PANELS = ['ladder', 'program-tags', 'docs'] as const;

export type PlcPanel = (typeof PANELS)[number];

export function parsePanel(value: string | null | undefined): Panel {
    // Old ?panel=tags links (the former separate live values panel) open Tags.
    if (value === 'tags') {
        return 'program-tags';
    }
    // Old symbol search links open the ladder; its search box takes the ?q= text.
    if (value === 'symbol-search') {
        return 'ladder';
    }

    return PANELS.includes(value as PlcPanel) ? (value as PlcPanel) : null;
}

/** Short label for the PLCs tab: the part before " - ", else the whole name, clipped. */
export function plcTabLabel(name: string, max = 18): string {
    const trimmed = name.trim();
    const dash = trimmed.indexOf(' - ');
    const base = dash > 0 ? trimmed.slice(0, dash).trim() : trimmed;

    return base.length > max ? `${base.slice(0, max - 1).trimEnd()}…` : base;
}

function uptimeText(plc: Plc): string {
    return plc.online ? plc.uptime_label || '—' : 'Offline';
}

/** One selected PLC, full width: summary, tools and the open panel (ladder, tags, …). */
export function PlcDetail({
    plc,
    snap,
    docs,
    onSplit,
    onBack,
    initialPanel = null,
    initialTarget = null,
    onPanelChange,
}: {
    plc: Plc;
    snap?: PlcSnapshot;
    docs?: KbDoc[];
    onSplit?: (doc: KbDoc) => void;
    onBack: () => void;
    initialPanel?: Panel;
    initialTarget?: LadderJumpTarget | null;
    onPanelChange?: (panel: Panel) => void;
}) {
    const [panel, setPanel] = useState<Panel>(initialPanel);
    // Details collapse while a panel is open so the ladder gets the height.
    const [detailsOpen, setDetailsOpen] = useState(false);
    const panelChange = useRef(onPanelChange);

    useEffect(() => {
        panelChange.current = onPanelChange;
    });

    useEffect(() => {
        panelChange.current?.(panel);
    }, [panel]);

    function togglePanel(next: Panel) {
        setPanel((cur) => (cur === next ? null : next));
    }

    const hasProgram = Boolean(plc.program?.has_program);
    const download = useConfirmDownload();
    const user = usePage().props.auth.user;
    const userId = user?.id ?? 'anon';
    const selection = useTagSelection(userId, plc.id);
    const openHistory = (view: HistoryView) =>
        openHistoryPage(
            plc.rig_id,
            plc.id,
            selection.addresses.map((address) => ({ address, name: address })),
            view,
            (url) => router.visit(url),
        );
    const historyKeys = useMemo(
        () => new Set(selection.addresses.map(normTagAddress)),
        [selection.addresses],
    );
    const role = user?.role;
    const canRefresh = role === 'Admin' || role === 'Technician';
    const [refreshBusy, setRefreshBusy] = useState(false);
    const [refreshError, setRefreshError] = useState<string | null>(null);
    const [ladderReload, setLadderReload] = useState(0);
    const [ladderTarget, setLadderTarget] = useState<LadderJumpTarget | null>(
        initialTarget,
    );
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

    const downloadTagList = () =>
        download.ask({
            url: `/rigs/${rigParam(plc.rig_id)}/plcs/${encodeURIComponent(plc.id)}/program-tags.csv`,
            filename: `${fileStem(plc.name)}-program-tags.csv`,
            detail: 'every tag in the active uploaded program',
        });

    const toggleHistoryTag = (tag: HistoryTag, on: boolean) => {
        if (on) {
            selection.add(tag.address);
        } else {
            selection.remove(tag.address);
        }
    };
    // Ladder can open offline to show structure (or a clear format message).
    // Battleship live values do not need the PLC online.
    const canLadder = plc.online || hasProgram;

    const showDetails = panel === null || detailsOpen;

    return (
        <div className="flex min-w-0 flex-col gap-3">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="-ml-2"
                    onClick={onBack}
                >
                    <ArrowLeft />
                    All PLCs
                </Button>
                <StatusDot online={plc.online} />
                <h2 className="font-medium">{plc.name}</h2>
                <Badge variant={plc.online ? 'default' : 'secondary'}>
                    {plc.online ? 'Online' : 'Offline'}
                </Badge>
                {plc.equipment &&
                    !plc.name
                        .toLowerCase()
                        .includes(plc.equipment.trim().toLowerCase()) && (
                        <span className="text-sm font-semibold">
                            {plc.equipment}
                        </span>
                    )}
                {!showDetails && (
                    <span className="text-xs text-muted-foreground">
                        {programLine(plc)} · {uptimeText(plc)}
                    </span>
                )}
                {panel !== null && (
                    <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        className="ml-auto"
                        aria-expanded={detailsOpen}
                        onClick={() => setDetailsOpen((o) => !o)}
                    >
                        {detailsOpen ? <ChevronUp /> : <ChevronDown />}
                        {detailsOpen ? 'Hide details' : 'Details'}
                    </Button>
                )}
            </div>

            {
                <div className="space-y-3">
                    {showDetails && (
                        <section className="space-y-2 rounded-xl border bg-card px-4 py-3">
                            <p className="truncate font-mono text-xs text-muted-foreground">
                                {plc.host}
                            </p>
                            <dl className="grid gap-2 text-sm sm:grid-cols-3">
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
                                        {uptimeText(plc)}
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
                    )}

                    <div
                        role="tablist"
                        aria-label={`${plc.name} tools`}
                        className="flex flex-wrap items-center justify-start gap-2"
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
                            // The wrapper keeps the tooltip when the button is disabled.
                            <span
                                className="inline-flex"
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
                                    ? 'Tags from the uploaded program, with live values'
                                    : 'Upload a program under Admin → Programs'
                            }
                            onClick={() => togglePanel('program-tags')}
                        >
                            <List />
                            Tags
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
                    {canRefresh &&
                        hasProgram &&
                        refreshedLabel(refreshedAt, readerVersion) && (
                            <p className="-mt-1 text-[11px] text-muted-foreground">
                                {refreshedLabel(refreshedAt, readerVersion)}
                            </p>
                        )}

                    {refreshError && (
                        <p className="text-sm text-destructive-text">
                            {refreshError}
                        </p>
                    )}

                    {panel === 'program-tags' && hasProgram && (
                        <PlcProgramTags
                            rigId={plc.rig_id}
                            plcId={plc.id}
                            plcName={plc.name}
                            onOpenAddress={(address) => {
                                setLadderTarget({
                                    block: '',
                                    network: null,
                                    nonce: Date.now(),
                                    searchQuery: address,
                                });
                                setPanel('ladder');
                            }}
                            selected={historyKeys}
                            onToggleTag={toggleHistoryTag}
                            onClearSelection={selection.clear}
                            onPruneSelection={selection.prune}
                            onOpenHistory={openHistory}
                            onDownloadTagList={downloadTagList}
                            canEditNotes={TAG_NOTE_ROLES.includes(role ?? '')}
                        />
                    )}

                    {download.dialog}

                    {panel === 'ladder' && canLadder && (
                        <PlcLadder
                            rigId={plc.rig_id}
                            plcId={plc.id}
                            online={plc.online}
                            liveSource={plc.source}
                            dataAgeS={plc.data_age_s}
                            tick={snap?.time}
                            reload={ladderReload}
                            target={ladderTarget}
                        />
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
                            <div className="overflow-hidden rounded-xl border">
                                <DocList docs={docs ?? []} onSplit={onSplit} />
                            </div>
                        </Deferred>
                    )}
                </div>
            }
        </div>
    );
}

function ProgramCell({ plc }: { plc: Plc }) {
    if (!plc.program) {
        return <span className="text-muted-foreground">—</span>;
    }

    return (
        <>
            <span className="font-medium">
                {plc.program.name || plc.program.pack || 'Program'}
            </span>
            <span className="text-muted-foreground">
                {' '}
                · {plc.program.has_program ? `v${plc.program.number}` : 'none'}
            </span>
        </>
    );
}

/** Overview tab: one card per PLC. Opening a card selects it in the PLCs tab. */
export function PlcCards({
    plcs,
    plcUrl,
}: {
    plcs: Plc[];
    plcUrl: (plcId: string) => string;
}) {
    if (!plcs.length) {
        return (
            <p className="py-12 text-center text-sm text-muted-foreground">
                This rig has no PLCs yet.
            </p>
        );
    }

    return (
        <ul className="space-y-3">
            {plcs.map((plc) => (
                <li key={plc.id}>
                    <Link
                        href={plcUrl(plc.id)}
                        prefetch
                        title={`Open ${plc.name} in the PLCs tab`}
                        className="flex w-full items-start gap-3 rounded-xl border bg-card px-4 py-3 text-left hover:bg-muted/50 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
                    >
                        <StatusDot online={plc.online} className="mt-1.5" />
                        <div className="min-w-0 flex-1">
                            <div className="flex flex-wrap items-center gap-2">
                                <span className="font-medium">{plc.name}</span>
                                <Badge
                                    variant={
                                        plc.online ? 'default' : 'secondary'
                                    }
                                >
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
                            <dd className="tabular-nums">{uptimeText(plc)}</dd>
                        </dl>
                    </Link>
                </li>
            ))}
        </ul>
    );
}

/** PLCs tab list view. Clicking a row selects that PLC. */
function PlcTable({
    plcs,
    onSelect,
}: {
    plcs: Plc[];
    onSelect: (plcId: string) => void;
}) {
    return (
        <div className="overflow-x-auto rounded-lg border">
            <table className="w-full text-sm">
                <thead className="bg-muted/50 text-left text-xs text-muted-foreground">
                    <tr>
                        <th className="px-3 py-2 font-medium">PLC</th>
                        <th className="px-3 py-2 font-medium">Equipment</th>
                        <th className="px-3 py-2 font-medium">Program</th>
                        <th className="px-3 py-2 font-medium">Address</th>
                        <th className="px-3 py-2 font-medium">Uptime</th>
                    </tr>
                </thead>
                <tbody>
                    {plcs.map((plc) => (
                        <tr
                            key={plc.id}
                            onClick={() => onSelect(plc.id)}
                            className="cursor-pointer border-t hover:bg-muted/50"
                        >
                            <td className="px-3 py-2">
                                <button
                                    type="button"
                                    title={`Open ${plc.name}`}
                                    onClick={(e) => {
                                        e.stopPropagation();
                                        onSelect(plc.id);
                                    }}
                                    className="flex items-center gap-2 text-left font-medium hover:underline focus-visible:rounded-sm focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
                                >
                                    <StatusDot online={plc.online} />
                                    {plc.name}
                                </button>
                            </td>
                            <td className="px-3 py-2 font-semibold">
                                {plc.equipment || (
                                    <span className="font-normal text-muted-foreground">
                                        —
                                    </span>
                                )}
                            </td>
                            <td className="px-3 py-2 text-xs">
                                <ProgramCell plc={plc} />
                            </td>
                            <td className="px-3 py-2 font-mono text-xs">
                                {plc.host}
                            </td>
                            <td className="px-3 py-2">{uptimeText(plc)}</td>
                        </tr>
                    ))}
                    {plcs.length === 0 && (
                        <tr>
                            <td
                                colSpan={5}
                                className="px-3 py-6 text-center text-muted-foreground"
                            >
                                No PLCs on this rig yet.
                            </td>
                        </tr>
                    )}
                </tbody>
            </table>
        </div>
    );
}

/**
 * PLCs tab: the table of PLCs, or (when one is selected in the URL) that PLC's detail
 * view taking over the whole tab.
 */
export function PlcOverview({
    rig,
    channel,
    selectedPlc,
    initialPanel = null,
    initialTarget = null,
    docs,
    onSplit,
    onSelect,
    onPanelChange,
}: {
    rig: Rig;
    channel: string;
    selectedPlc?: string | null;
    initialPanel?: Panel;
    initialTarget?: LadderJumpTarget | null;
    docs?: KbDoc[];
    onSplit?: (doc: KbDoc) => void;
    onSelect: (plcId: string | null) => void;
    onPanelChange?: (panel: Panel) => void;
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

    const selected = selectedPlc
        ? rig.plcs.find((p) => p.id === selectedPlc)
        : undefined;

    if (selected) {
        return (
            <PlcDetail
                key={selected.id}
                plc={selected}
                snap={snaps[selected.id]}
                docs={docs}
                onSplit={onSplit}
                onBack={() => onSelect(null)}
                initialPanel={initialPanel}
                initialTarget={initialTarget}
                onPanelChange={onPanelChange}
            />
        );
    }

    return (
        <div className="space-y-3">
            <div className="flex items-center justify-between gap-2">
                <p className="text-sm text-muted-foreground">
                    {selectedPlc
                        ? 'That PLC is not on this rig any more. '
                        : ''}
                    {rig.plc_online}/{rig.plc_total} PLCs reporting. Select a
                    PLC for its program, ladder, live tags and documentation.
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
            {error && <p className="text-sm text-destructive-text">{error}</p>}
            <PlcTable plcs={rig.plcs} onSelect={onSelect} />
        </div>
    );
}
