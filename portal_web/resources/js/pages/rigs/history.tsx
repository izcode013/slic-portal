import { Head, Link, router, usePage } from '@inertiajs/react';
import {
    ArrowLeft,
    Download,
    LineChart,
    Printer,
    RefreshCw,
    Table2,
    X,
} from 'lucide-react';
import {
    type MouseEvent,
    useCallback,
    useEffect,
    useMemo,
    useRef,
    useState,
} from 'react';
import { useConfirmDownload } from '@/components/download-confirm';
import { HistoryGraph } from '@/components/rig/history-graph';
import {
    type PrintHeader,
    type PrintPanel,
    HistoryPrintView,
    renderPrintPanels,
} from '@/components/rig/history-print';
import { HistoryTable, type PinState } from '@/components/rig/history-table';
import { StatusDot } from '@/components/status-dot';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
    Select,
    SelectContent,
    SelectItem,
    SelectTrigger,
    SelectValue,
} from '@/components/ui/select';
import { Spinner } from '@/components/ui/spinner';
import { useRig } from '@/hooks/use-rigs';
import {
    browserTimeZone,
    fileStem,
    localDateTime,
    utcStamp,
} from '@/lib/download';
import { rigParam, sendJson } from '@/lib/http';
import {
    buildHistoryCsv,
    type ColumnFormat,
    EMPTY_LAYOUT,
    fetchHistory,
    HISTORY_DEBOUNCE_MS,
    HISTORY_FROM_KEY,
    HISTORY_MAX_DAYS,
    HISTORY_MAX_PINS,
    HISTORY_MAX_TAGS,
    historyExportedBody,
    historyExportedUrl,
    historyPrintedUrl,
    historyQuery,
    historyRangeText,
    historyRequestKey,
    isRawResult,
    type HistoryLayout,
    type HistoryPreset,
    type HistoryRequest,
    type HistoryResult,
    type HistoryStep,
    type HistoryTag,
    type HistoryView,
    lastValues,
    layoutColumns,
    loadLayout,
    loadLoggedTags,
    type LoggedTag,
    noteText,
    parseHistoryQuery,
    PIN_LOOKBACK_MS,
    PRESETS,
    saveLayout,
    STEP_OPTIONS,
    stepLabel,
    tagHistoryPageUrl,
    type TimeSort,
} from '@/lib/tag-history';
import {
    createTagSelectionStore,
    staleSelectionNotice,
    useTagSelection,
} from '@/lib/tag-selection';
import { cn } from '@/lib/utils';
import { show as rigShow } from '@/routes/rigs';
import type { Rig } from '@/types/portal';

type Props = { rig: Rig; plcId: string };
type Preset = HistoryPreset | 'custom';
type FieldErrors = { tags?: string; from?: string; to?: string };
type Loaded = { request: HistoryRequest; data: HistoryResult; gen: number };

const PIN_CONCURRENCY = 2;

const norm = (address: string) => address.replace(/\s+/g, '').toUpperCase();

const p2 = (n: number) => String(n).padStart(2, '0');

/** "2026-12-18T14:05:09" in local time, for a datetime-local input. */
function toLocalInput(ms: number): string {
    const d = new Date(ms);

    return `${d.getFullYear()}-${p2(d.getMonth() + 1)}-${p2(d.getDate())}T${p2(d.getHours())}:${p2(d.getMinutes())}:${p2(d.getSeconds())}`;
}

function fromLocalInput(text: string): number | null {
    if (!text) {
        return null;
    }
    const ms = new Date(text).getTime();

    return Number.isFinite(ms) ? ms : null;
}

function presetRange(preset: HistoryPreset): { from: string; to: string } {
    const ms = PRESETS.find((p) => p.value === preset)?.ms ?? 3_600_000;
    const now = Date.now();

    return { from: toLocalInput(now - ms), to: toLocalInput(now) };
}

/** Moves one column next to another in the full order (hidden ones included). */
function moveTo(order: string[], from: string, to: string): string[] {
    const fromIdx = order.indexOf(from);
    const toIdx = order.indexOf(to);
    if (fromIdx < 0 || toIdx < 0 || from === to) {
        return order;
    }
    const rest = order.filter((a) => a !== from);
    const at = rest.indexOf(to) + (fromIdx < toIdx ? 1 : 0);
    rest.splice(at, 0, from);

    return rest;
}

/**
 * History of logged values for one PLC: a table and a graph of the same loaded
 * data, plus a CSV of exactly what the table shows. Read-only: only the layout
 * (columns, formats, pinned times) can be changed.
 */
export default function TagHistoryPage({ rig: initialRig, plcId }: Props) {
    const rig = useRig(initialRig.id) ?? initialRig;
    const plc =
        rig.plcs.find((p) => p.id === plcId) ??
        initialRig.plcs.find((p) => p.id === plcId)!;
    const { auth } = usePage().props;
    const userId = auth.user?.id ?? 'anon';
    const store = useMemo(() => createTagSelectionStore(userId), [userId]);
    const pageUrl = usePage().url;
    const boot = useMemo(() => {
        const search = new URL(pageUrl, window.location.origin).search;
        const params = new URLSearchParams(search);
        const parsed = parseHistoryQuery(search);
        const savedPrefs = store.getPrefs(plcId);
        const hasUrlTags = params.has('tags') && parsed.tags.length > 0;
        const hasUrlRange =
            params.has('range') || (params.has('from') && params.has('to'));
        const hasUrlStep = params.has('step');
        const hasUrlView = params.has('view');

        if (hasUrlTags) {
            store.set(plcId, parsed.tags);
        }

        const preset: Preset = hasUrlRange
            ? (parsed.preset ?? 'custom')
            : (savedPrefs?.preset ?? parsed.preset ?? 'custom');
        const range =
            preset !== 'custom'
                ? presetRange(preset)
                : hasUrlRange
                  ? {
                        from: toLocalInput(parsed.fromMs!),
                        to: toLocalInput(parsed.toMs!),
                    }
                  : savedPrefs?.fromMs != null && savedPrefs?.toMs != null
                    ? {
                          from: toLocalInput(savedPrefs.fromMs),
                          to: toLocalInput(savedPrefs.toMs),
                      }
                    : presetRange('1h');

        return {
            preset,
            range,
            step: hasUrlStep ? parsed.step : (savedPrefs?.step ?? parsed.step),
            view: hasUrlView ? parsed.view : (savedPrefs?.view ?? parsed.view),
        };
        // Read once; afterwards the page writes the address and store itself.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, []);

    const selection = useTagSelection(userId, plcId);
    const [nameMap, setNameMap] = useState<Map<string, string>>(
        () => new Map(),
    );
    const [staleNotice, setStaleNotice] = useState<string | null>(null);
    const tags = useMemo<HistoryTag[]>(
        () =>
            selection.addresses.map((address) => ({
                address,
                name: nameMap.get(norm(address)) ?? address,
            })),
        [selection.addresses, nameMap],
    );
    const [preset, setPreset] = useState<Preset>(boot.preset);
    const [range, setRange] = useState(boot.range);
    const [step, setStep] = useState<HistoryStep>(boot.step);
    const [view, setView] = useState<HistoryView>(boot.view);
    const [errors, setErrors] = useState<FieldErrors>({});
    const [loaded, setLoaded] = useState<Loaded | null>(null);
    const [busy, setBusy] = useState(false);
    const [loadError, setLoadError] = useState<string | null>(null);
    const [utc, setUtc] = useState(false);
    const [timeSort, setTimeSort] = useState<TimeSort>('asc');
    const [layout, setLayoutState] = useState<HistoryLayout>(() =>
        loadLayout(plcId),
    );
    const [pins, setPins] = useState<PinState[]>([]);
    const [search, setSearch] = useState('');
    const [logged, setLogged] = useState<LoggedTag[] | null>(null);
    const [loggedError, setLoggedError] = useState<string | null>(null);
    const searchRef = useRef<HTMLInputElement>(null);
    const inflight = useRef<AbortController | null>(null);
    const lastRequestKey = useRef<string | null>(null);
    const didMount = useRef(false);
    const autoLoaded = useRef(false);
    const pinStarted = useRef(new Set<string>());
    const nextPinId = useRef(1);
    const genRef = useRef(0);
    const download = useConfirmDownload();
    const [zoom, setZoom] = useState<{ min: number; max: number } | null>(null);
    const [printBusy, setPrintBusy] = useState(false);
    const [printJob, setPrintJob] = useState<{
        header: PrintHeader;
        panels: PrintPanel[];
    } | null>(null);
    const timeZone = useMemo(() => browserTimeZone(), []);

    const setLayout = (update: (cur: HistoryLayout) => HistoryLayout) =>
        setLayoutState((cur) => {
            const next = update(cur);
            saveLayout(plcId, next);

            return next;
        });

    useEffect(() => {
        store.setPrefs(plcId, {
            preset,
            fromMs: preset === 'custom' ? fromLocalInput(range.from) : null,
            toMs: preset === 'custom' ? fromLocalInput(range.to) : null,
            step,
            view,
        });
    }, [store, plcId, preset, range.from, range.to, step, view]);

    useEffect(() => {
        let cancelled = false;
        loadLoggedTags(rig.id, plcId)
            .then((list) => {
                if (cancelled) {
                    return;
                }
                setLogged(list);
                setNameMap((cur) => {
                    const next = new Map(cur);
                    for (const t of list) {
                        next.set(norm(t.address), t.name);
                    }

                    return next;
                });
                const removed = store.prune(
                    plcId,
                    list.map((t) => t.address),
                );
                if (removed > 0) {
                    setStaleNotice(staleSelectionNotice(removed));
                }
            })
            .catch(
                (e: unknown) =>
                    !cancelled &&
                    setLoggedError(e instanceof Error ? e.message : String(e)),
            );

        return () => {
            cancelled = true;
        };
    }, [rig.id, plcId, store]);

    useEffect(() => () => inflight.current?.abort(), []);

    const tagKeys = useMemo(
        () => new Set(tags.map((t) => norm(t.address))),
        [tags],
    );

    const writeUrl = useCallback(
        (next: {
            tags: HistoryTag[];
            preset: Preset;
            fromMs: number | null;
            toMs: number | null;
            step: HistoryStep;
            view: HistoryView;
        }) => {
            const url = tagHistoryPageUrl(
                rig.id,
                plcId,
                historyQuery({
                    tags: next.tags.map((t) => t.address),
                    preset: next.preset === 'custom' ? null : next.preset,
                    fromMs: next.fromMs,
                    toMs: next.toMs,
                    step: next.step,
                    view: next.view,
                }),
            );
            if (url !== window.location.pathname + window.location.search) {
                router.replace({
                    url,
                    preserveState: true,
                    preserveScroll: true,
                });
            }
        },
        [rig.id, plcId],
    );

    /** Validates the controls; manual refresh re-anchors a preset to "now" first. */
    const buildRequest = (reanchorPreset = false): HistoryRequest | null => {
        const current =
            reanchorPreset && preset !== 'custom'
                ? presetRange(preset)
                : range;
        if (reanchorPreset && preset !== 'custom') {
            setRange(current);
        }
        const fromMs = fromLocalInput(current.from);
        const toMs = fromLocalInput(current.to);
        const next: FieldErrors = {};
        if (tags.length === 0) {
            next.tags = 'Pick at least one tag.';
        } else if (tags.length > HISTORY_MAX_TAGS) {
            next.tags = `Pick at most ${HISTORY_MAX_TAGS} tags.`;
        }
        if (fromMs === null) {
            next.from = 'Enter a start date and time.';
        }
        if (toMs === null) {
            next.to = 'Enter an end date and time.';
        }
        if (fromMs !== null && toMs !== null) {
            if (fromMs >= toMs) {
                next.to = 'To must be after From.';
            } else if (toMs - fromMs > HISTORY_MAX_DAYS * 86_400_000) {
                next.to = `Pick a range of at most ${HISTORY_MAX_DAYS} days.`;
            }
        }
        setErrors(next);
        if (Object.keys(next).length > 0 || fromMs === null || toMs === null) {
            return null;
        }

        return { rigId: rig.id, plcId, tags, fromMs, toMs, step };
    };

    const load = async (opts?: {
        force?: boolean;
        reanchorPreset?: boolean;
    }) => {
        const request = buildRequest(opts?.reanchorPreset ?? false);
        if (!request) {
            return;
        }
        const key = historyRequestKey(request);
        if (!opts?.force && key === lastRequestKey.current) {
            return;
        }
        lastRequestKey.current = key;
        writeUrl({
            tags,
            preset,
            fromMs: request.fromMs,
            toMs: request.toMs,
            step,
            view,
        });
        inflight.current?.abort();
        const controller = new AbortController();
        inflight.current = controller;
        setBusy(true);
        setLoadError(null);
        try {
            const data = await fetchHistory(request, controller.signal);
            if (inflight.current !== controller || controller.signal.aborted) {
                return;
            }
            const gen = ++genRef.current;
            setLoaded({ request, data, gen });
            setNameMap((cur) => {
                const next = new Map(cur);
                for (const s of data.series) {
                    if (s.name && !next.has(norm(s.address))) {
                        next.set(norm(s.address), s.name);
                    }
                }

                return next;
            });
            // Pinned times are looked up again for the new tags.
            setPins((cur) =>
                cur.map((p) => ({ ...p, gen, status: 'queued', values: null })),
            );
        } catch (e) {
            if (!controller.signal.aborted && inflight.current === controller) {
                lastRequestKey.current = null;
                setLoadError(e instanceof Error ? e.message : String(e));
            }
        } finally {
            if (inflight.current === controller) {
                setBusy(false);
            }
        }
    };

    // Opening with tags (from URL or remembered selection) loads straight away.
    useEffect(() => {
        if (autoLoaded.current || tags.length === 0) {
            return;
        }
        autoLoaded.current = true;
        void load({ reanchorPreset: true });
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, []);

    // Auto-apply control changes after a short debounce so typing doesn't spam requests.
    useEffect(() => {
        if (!didMount.current) {
            didMount.current = true;

            return;
        }
        const timer = window.setTimeout(() => {
            void load();
        }, HISTORY_DEBOUNCE_MS);

        return () => window.clearTimeout(timer);
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [tags, range.from, range.to, step, preset]);

    useEffect(() => () => inflight.current?.abort(), []);

    // Pinned times: a short raw lookup each, at most two at a time.
    useEffect(() => {
        if (!loaded) {
            return;
        }
        const active = pins.filter((p) => p.status === 'loading').length;
        const next = pins
            .filter(
                (p) =>
                    p.status === 'queued' &&
                    !pinStarted.current.has(`${p.id}:${p.gen}`),
            )
            .slice(0, Math.max(0, PIN_CONCURRENCY - active));
        if (!next.length) {
            return;
        }
        const ids = new Set(next.map((p) => p.id));
        setPins((cur) =>
            cur.map((p) => (ids.has(p.id) ? { ...p, status: 'loading' } : p)),
        );
        for (const pin of next) {
            pinStarted.current.add(`${pin.id}:${pin.gen}`);
            const request: HistoryRequest = {
                ...loaded.request,
                fromMs: pin.ms - PIN_LOOKBACK_MS,
                toMs: pin.ms,
                step: 'raw',
            };
            const settle = (patch: Partial<PinState>) =>
                setPins((cur) =>
                    cur.map((p) =>
                        p.id === pin.id && p.gen === pin.gen
                            ? { ...p, ...patch }
                            : p,
                    ),
                );
            fetchHistory(request)
                .then((data) =>
                    settle({ status: 'done', values: lastValues(data) }),
                )
                .catch((e: unknown) =>
                    settle({
                        status: 'error',
                        values: null,
                        error: e instanceof Error ? e.message : String(e),
                    }),
                );
        }
    }, [pins, loaded]);

    const columns = useMemo(
        () => (loaded ? layoutColumns(loaded.data, tagKeys, layout) : []),
        [loaded, tagKeys, layout],
    );
    const notes = useMemo(() => {
        const map = new Map<string, string>();
        for (const t of logged ?? []) {
            const text = noteText(t.note, t.units);
            if (text) {
                map.set(norm(t.address), text);
            }
        }

        return map;
    }, [logged]);
    // layoutColumns matches on the address as the API sent it.
    const visible = columns.filter((c) => !c.hidden);
    const visibleKey = visible.map((c) => c.index).join(',');
    const graphData = useMemo<HistoryResult | null>(() => {
        if (!loaded) {
            return null;
        }
        const idx = visibleKey ? visibleKey.split(',').map(Number) : [];

        return {
            ...loaded.data,
            series: idx.map((i) => loaded.data.series[i]),
            values: idx.map((i) => loaded.data.values[i]),
            ...(loaded.data.changed
                ? { changed: idx.map((i) => loaded.data.changed![i]) }
                : {}),
            ...(loaded.data.mins
                ? { mins: idx.map((i) => loaded.data.mins![i] ?? null) }
                : {}),
            ...(loaded.data.maxs
                ? { maxs: idx.map((i) => loaded.data.maxs![i] ?? null) }
                : {}),
        };
    }, [loaded, visibleKey]);

    const fullOrder = () => columns.map((c) => c.address);

    const removeTag = (address: string) => {
        const nextAddrs = selection.remove(address);
        const nextTags = nextAddrs.map((a) => ({
            address: a,
            name: nameMap.get(norm(a)) ?? a,
        }));
        if (loaded) {
            writeUrl({
                tags: nextTags,
                preset,
                fromMs: loaded.request.fromMs,
                toMs: loaded.request.toMs,
                step: loaded.request.step,
                view,
            });
        }
    };

    const hideColumn = (address: string) => {
        setLayout((cur) => ({
            ...cur,
            hidden: cur.hidden.includes(address)
                ? cur.hidden
                : [...cur.hidden, address],
        }));
    };

    const clearSelection = () => {
        selection.clear();
        setErrors((e) => ({ ...e, tags: undefined }));
        writeUrl({
            tags: [],
            preset,
            fromMs: loaded?.request.fromMs ?? null,
            toMs: loaded?.request.toMs ?? null,
            step: loaded?.request.step ?? step,
            view,
        });
    };

    const moveColumn = (address: string, dir: -1 | 1) => {
        const vi = visible.findIndex((c) => c.address === address);
        const target = visible[vi + dir];
        if (target) {
            setLayout((cur) => ({
                ...cur,
                order: moveTo(fullOrder(), address, target.address),
            }));
        }
    };

    const chooseView = (next: HistoryView) => {
        setView(next);
        writeUrl({
            tags: loaded ? loaded.request.tags : tags,
            preset,
            fromMs: loaded?.request.fromMs ?? null,
            toMs: loaded?.request.toMs ?? null,
            step: loaded?.request.step ?? step,
            view: next,
        });
    };

    const addTag = (tag: HistoryTag) => {
        if (tags.length >= HISTORY_MAX_TAGS || tagKeys.has(norm(tag.address))) {
            return;
        }
        setNameMap((cur) => {
            const next = new Map(cur);
            next.set(norm(tag.address), tag.name);

            return next;
        });
        selection.add(tag.address);
        setSearch('');
        setErrors((e) => ({ ...e, tags: undefined }));
    };

    const results = useMemo(() => {
        const q = search.trim().toLowerCase();
        if (!q || !logged) {
            return [];
        }

        return logged
            .filter(
                (t) =>
                    !tagKeys.has(norm(t.address)) &&
                    (t.name.toLowerCase().includes(q) ||
                        t.address.toLowerCase().includes(q)),
            )
            .slice(0, 8);
    }, [search, logged, tagKeys]);

    const pinsBusy = pins.some(
        (p) => p.status === 'queued' || p.status === 'loading',
    );

    const exportCsv = () => {
        if (!loaded || !visible.length) {
            return;
        }
        const { data } = loaded;
        const audited: HistoryRequest = {
            ...loaded.request,
            tags: visible.map((c) => ({ address: c.address, name: c.name })),
        };
        const n = visible.length;
        download.ask({
            filename: `${fileStem(plc.name)}-history-${utcStamp(data.from_ms)}.csv`,
            detail: `${n} ${n === 1 ? 'tag' : 'tags'}, ${historyRangeText(data.from_ms, data.to_ms)}`,
            make: () =>
                new Blob(
                    [
                        buildHistoryCsv(
                            data,
                            columns,
                            pins.map((p) => ({ ms: p.ms, values: p.values })),
                            timeSort,
                        ),
                    ],
                    { type: 'text/csv;charset=utf-8' },
                ),
            onSaved: () =>
                void sendJson(
                    'POST',
                    historyExportedUrl(audited),
                    historyExportedBody(audited),
                ).catch(() => {}),
        });
    };

    // Print: the graph as drawn (zoomed range included), black on white, landscape.
    const printGraph = async () => {
        if (!loaded || !graphData || !graphData.times.length) {
            return;
        }
        setPrintBusy(true);
        try {
            const full = {
                min: graphData.times[0],
                max: graphData.times[graphData.times.length - 1],
            };
            const range = zoom ?? full;
            const panels = await renderPrintPanels(graphData, range);
            const printed: HistoryRequest = {
                ...loaded.request,
                tags: visible.map((c) => ({
                    address: c.address,
                    name: c.name,
                })),
                fromMs: Math.floor(range.min),
                toMs: Math.max(Math.ceil(range.max), Math.floor(range.min) + 1),
            };
            const user = auth.user?.name || auth.user?.username || 'unknown';
            const raw = isRawResult(loaded.data);
            setPrintJob({
                panels,
                header: {
                    plcName: plc.name,
                    rigName: rig.name,
                    rangeText: `${historyRangeText(range.min, range.max, raw)} (${timeZone})`,
                    zoomedFrom: zoom
                        ? historyRangeText(
                              loaded.data.from_ms,
                              loaded.data.to_ms,
                              raw,
                          )
                        : null,
                    interval: stepLabel(loaded.data.step_s),
                    printedText: `Printed ${localDateTime(Date.now())} by ${user}`,
                },
            });
            void sendJson(
                'POST',
                historyPrintedUrl(printed),
                historyExportedBody(printed),
            ).catch(() => {});
        } catch (e) {
            setLoadError(e instanceof Error ? e.message : String(e));
        } finally {
            setPrintBusy(false);
        }
    };

    useEffect(() => {
        if (!printJob) {
            return;
        }
        const done = () => setPrintJob(null);
        window.addEventListener('afterprint', done);
        // Let the print view mount and its images decode first.
        const timer = window.setTimeout(() => window.print(), 150);

        return () => {
            window.clearTimeout(timer);
            window.removeEventListener('afterprint', done);
        };
    }, [printJob]);

    const backUrl = rigShow.url(
        { rig: rigParam(rig.id), tab: 'plcs' },
        { query: { plc: plc.id, panel: 'program-tags' } },
    );
    const goBack = (e: MouseEvent) => {
        try {
            if (
                window.sessionStorage.getItem(HISTORY_FROM_KEY) ===
                    `${rig.id}|${plc.id}` &&
                window.history.length > 1
            ) {
                e.preventDefault();
                window.sessionStorage.removeItem(HISTORY_FROM_KEY);
                // The PLC page comes back with its ticked tags.
                window.history.back();
            }
        } catch {
            // Without session storage the link opens the PLC page fresh.
        }
    };

    const inputClass =
        'h-8 w-full rounded-md border bg-background px-2 text-sm text-foreground aria-invalid:border-destructive';
    const data = loaded?.data;

    return (
        <>
            <Head title={`History · ${plc.name}`} />
            <div className="flex flex-1 flex-col gap-3 p-4">
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                    <Button
                        asChild
                        type="button"
                        variant="ghost"
                        size="sm"
                        className="-ml-2"
                    >
                        <Link href={backUrl} onClick={goBack}>
                            <ArrowLeft />
                            Back to {plc.name}
                        </Link>
                    </Button>
                    <StatusDot online={plc.online} />
                    <h1 className="font-medium">{plc.name}</h1>
                    <Badge variant={plc.online ? 'default' : 'secondary'}>
                        {plc.online ? 'Online' : 'Offline'}
                    </Badge>
                    <span className="text-sm text-muted-foreground">
                        History · {rig.name}
                    </span>
                </div>

                <section className="space-y-3 rounded-xl border bg-card px-4 py-3">
                    <div className="space-y-2">
                        <div className="flex flex-wrap items-center gap-1.5">
                            {tags.map((tag) => (
                                <span
                                    key={tag.address}
                                    className="inline-flex max-w-full items-center gap-1.5 rounded-full border bg-muted/50 py-0.5 pr-1 pl-2.5 text-xs"
                                >
                                    <span className="truncate font-medium">
                                        {tag.name}
                                    </span>
                                    {tag.name !== tag.address && (
                                        <span className="shrink-0 font-mono text-muted-foreground">
                                            {tag.address}
                                        </span>
                                    )}
                                    <button
                                        type="button"
                                        aria-label={`Remove ${tag.name}`}
                                        title="Remove"
                                        className="rounded-full p-0.5 hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
                                        onClick={() => removeTag(tag.address)}
                                    >
                                        <X className="size-3" />
                                    </button>
                                </span>
                            ))}
                            <div className="relative min-w-56 flex-1">
                                <input
                                    ref={searchRef}
                                    type="search"
                                    value={search}
                                    disabled={tags.length >= HISTORY_MAX_TAGS}
                                    onChange={(e) => setSearch(e.target.value)}
                                    placeholder={
                                        tags.length >= HISTORY_MAX_TAGS
                                            ? `${HISTORY_MAX_TAGS} tags is the most`
                                            : 'Add a logged tag by name or address'
                                    }
                                    aria-label="Add a logged tag"
                                    aria-invalid={Boolean(errors.tags)}
                                    className={inputClass}
                                />
                                {search.trim() && (
                                    <ul className="absolute inset-x-0 top-9 z-40 max-h-56 overflow-y-auto rounded-md border bg-popover p-1 text-sm shadow-md">
                                        {!logged && !loggedError && (
                                            <li className="flex items-center gap-2 px-2 py-1.5 text-muted-foreground">
                                                <Spinner /> Reading logged tags…
                                            </li>
                                        )}
                                        {loggedError && (
                                            <li className="px-2 py-1.5 text-destructive-text">
                                                {loggedError}
                                            </li>
                                        )}
                                        {logged && results.length === 0 && (
                                            <li className="px-2 py-1.5 text-muted-foreground">
                                                No logged tags match.
                                            </li>
                                        )}
                                        {results.map((tag) => (
                                            <li key={tag.address}>
                                                <button
                                                    type="button"
                                                    className="flex w-full items-baseline gap-2 rounded-sm px-2 py-1.5 text-left hover:bg-muted focus-visible:bg-muted focus-visible:outline-none"
                                                    onClick={() => addTag(tag)}
                                                >
                                                    <span className="truncate">
                                                        {tag.name}
                                                    </span>
                                                    <span className="ml-auto shrink-0 font-mono text-xs text-muted-foreground">
                                                        {tag.address}
                                                    </span>
                                                </button>
                                            </li>
                                        ))}
                                    </ul>
                                )}
                            </div>
                            <span className="text-xs text-muted-foreground tabular-nums">
                                {tags.length} / {HISTORY_MAX_TAGS}
                            </span>
                            {tags.length > 0 && (
                                <Button
                                    type="button"
                                    size="sm"
                                    variant="ghost"
                                    className="h-7 px-2 text-xs"
                                    onClick={clearSelection}
                                >
                                    <X className="size-3.5" />
                                    Clear selection
                                </Button>
                            )}
                        </div>
                        {staleNotice && (
                            <div className="flex items-center justify-between gap-2 rounded-md border bg-muted/40 px-2.5 py-1.5 text-xs text-muted-foreground">
                                <span>{staleNotice}</span>
                                <button
                                    type="button"
                                    aria-label="Dismiss notice"
                                    className="rounded p-0.5 hover:bg-muted"
                                    onClick={() => setStaleNotice(null)}
                                >
                                    <X className="size-3.5" />
                                </button>
                            </div>
                        )}
                        {errors.tags && (
                            <p className="text-xs text-destructive-text">
                                {errors.tags}
                            </p>
                        )}
                    </div>

                    <div
                        role="group"
                        aria-label="Time range"
                        className="flex flex-wrap gap-1.5"
                    >
                        {[
                            ...PRESETS,
                            { value: 'custom' as const, label: 'Custom' },
                        ].map((p) => (
                            <button
                                key={p.value}
                                type="button"
                                aria-pressed={preset === p.value}
                                onClick={() => {
                                    setPreset(p.value);
                                    if (p.value !== 'custom') {
                                        setRange(presetRange(p.value));
                                    }
                                    setErrors((e) => ({
                                        ...e,
                                        from: undefined,
                                        to: undefined,
                                    }));
                                }}
                                className={cn(
                                    'h-7 rounded-md border px-2.5 text-xs font-medium transition-colors',
                                    preset === p.value
                                        ? 'bg-primary text-primary-foreground'
                                        : 'hover:bg-muted',
                                )}
                            >
                                {p.label}
                            </button>
                        ))}
                    </div>

                    <div className="grid items-start gap-3 sm:grid-cols-[1fr_1fr_10rem_auto]">
                        <label className="space-y-1 text-xs text-muted-foreground">
                            From
                            <input
                                type="datetime-local"
                                step={1}
                                value={range.from}
                                aria-invalid={Boolean(errors.from)}
                                onChange={(e) => {
                                    setPreset('custom');
                                    setRange((r) => ({
                                        ...r,
                                        from: e.target.value,
                                    }));
                                }}
                                className={inputClass}
                            />
                            {errors.from && (
                                <span className="block text-destructive-text">
                                    {errors.from}
                                </span>
                            )}
                        </label>
                        <label className="space-y-1 text-xs text-muted-foreground">
                            To
                            <input
                                type="datetime-local"
                                step={1}
                                value={range.to}
                                aria-invalid={Boolean(errors.to)}
                                onChange={(e) => {
                                    setPreset('custom');
                                    setRange((r) => ({
                                        ...r,
                                        to: e.target.value,
                                    }));
                                }}
                                className={inputClass}
                            />
                            {errors.to && (
                                <span className="block text-destructive-text">
                                    {errors.to}
                                </span>
                            )}
                        </label>
                        <div className="space-y-1 text-xs text-muted-foreground">
                            <span id="history-interval">Interval</span>
                            <Select
                                value={step}
                                onValueChange={(v) => setStep(v as HistoryStep)}
                            >
                                <SelectTrigger
                                    size="sm"
                                    aria-labelledby="history-interval"
                                    className="w-full text-foreground"
                                >
                                    <SelectValue />
                                </SelectTrigger>
                                <SelectContent>
                                    {STEP_OPTIONS.map((o) => (
                                        <SelectItem
                                            key={o.value}
                                            value={o.value}
                                        >
                                            {o.label}
                                        </SelectItem>
                                    ))}
                                </SelectContent>
                            </Select>
                        </div>
                        <Button
                            type="button"
                            className="sm:mt-5"
                            disabled={busy}
                            onClick={() =>
                                void load({
                                    force: true,
                                    reanchorPreset: true,
                                })
                            }
                        >
                            {busy ? <Spinner /> : <RefreshCw />}
                            Refresh
                        </Button>
                    </div>

                    <div className="flex flex-wrap items-center gap-2 border-t pt-3">
                        <div
                            role="group"
                            aria-label="View"
                            className="inline-flex h-8 overflow-hidden rounded-md border text-xs"
                        >
                            {(
                                [
                                    ['table', 'Table', Table2],
                                    ['graph', 'Graph', LineChart],
                                ] as const
                            ).map(([value, label, Icon]) => (
                                <button
                                    key={value}
                                    type="button"
                                    aria-pressed={view === value}
                                    onClick={() => chooseView(value)}
                                    className={cn(
                                        'inline-flex items-center gap-1 px-2.5 font-medium transition-colors',
                                        view === value
                                            ? 'bg-primary text-primary-foreground'
                                            : 'hover:bg-muted',
                                    )}
                                >
                                    <Icon className="size-3.5" />
                                    {label}
                                </button>
                            ))}
                        </div>
                        <p className="min-w-0 flex-1 text-xs text-muted-foreground tabular-nums">
                            {data
                                ? `${data.points.toLocaleString()} points · interval ${stepLabel(data.step_s)} · ${historyRangeText(data.from_ms, data.to_ms)} · ${timeZone}`
                                : busy
                                  ? 'Loading…'
                                  : `Pick tags and a time range. Times are in ${timeZone}.`}
                        </p>
                        {view === 'table' ? (
                            <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                disabled={!data || !visible.length || pinsBusy}
                                title={
                                    pinsBusy
                                        ? 'Waiting for pinned times'
                                        : 'Save what the table shows as a CSV file'
                                }
                                onClick={exportCsv}
                            >
                                <Download />
                                Export CSV
                            </Button>
                        ) : (
                            <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                disabled={
                                    !data ||
                                    !data.times.length ||
                                    !visible.length ||
                                    printBusy
                                }
                                title="Print the graph"
                                onClick={() => void printGraph()}
                            >
                                {printBusy ? <Spinner /> : <Printer />}
                                Print
                            </Button>
                        )}
                    </div>
                    {loadError && (
                        <p className="text-sm text-destructive-text">
                            {loadError}
                        </p>
                    )}
                </section>

                {data?.truncated && (
                    <p className="rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm">
                        Only the first 20,000 rows are shown. Pick a larger
                        interval or a shorter range.
                    </p>
                )}

                {tags.length === 0 && !data && !busy ? (
                    <p className="rounded-md border px-3 py-6 text-center text-sm text-muted-foreground">
                        No tags selected — add a logged tag above
                    </p>
                ) : data && data.times.length === 0 ? (
                    <p className="rounded-md border px-3 py-6 text-center text-sm text-muted-foreground">
                        No logged data for these tags in this time range.
                    </p>
                ) : data && (view === 'table' || (graphData && view === 'graph')) ? (
                    <div className="relative">
                        {busy && (
                            <div
                                role="status"
                                aria-live="polite"
                                className="pointer-events-none absolute top-2 right-2 z-30 inline-flex items-center gap-1.5 rounded-md border bg-background/90 px-2 py-1 text-xs font-medium text-muted-foreground shadow-sm backdrop-blur-xs"
                            >
                                <Spinner className="size-3" />
                                Loading…
                            </div>
                        )}
                        {view === 'table' ? (
                            <HistoryTable
                                data={data}
                                columns={columns}
                                noteFor={(address) =>
                                    notes.get(norm(address)) ?? ''
                                }
                                pins={pins}
                                utc={utc}
                                timeSort={timeSort}
                                onUtcChange={setUtc}
                                onTimeSortChange={() =>
                                    setTimeSort((s) =>
                                        s === 'asc' ? 'desc' : 'asc',
                                    )
                                }
                                onMove={moveColumn}
                                onDropOn={(from, to) =>
                                    setLayout((cur) => ({
                                        ...cur,
                                        order: moveTo(fullOrder(), from, to),
                                    }))
                                }
                                onRemove={hideColumn}
                                onToggleHidden={(address) =>
                                    setLayout((cur) => ({
                                        ...cur,
                                        hidden: cur.hidden.includes(address)
                                            ? cur.hidden.filter(
                                                  (a) => a !== address,
                                              )
                                            : [...cur.hidden, address],
                                    }))
                                }
                                onFormat={(address, format: ColumnFormat) =>
                                    setLayout((cur) => ({
                                        ...cur,
                                        formats: {
                                            ...cur.formats,
                                            [address]: format,
                                        },
                                    }))
                                }
                                onResetLayout={() =>
                                    setLayout(() => EMPTY_LAYOUT)
                                }
                                onAddTag={() => searchRef.current?.focus()}
                                onAddPin={(ms) =>
                                    setPins((cur) =>
                                        cur.length >= HISTORY_MAX_PINS
                                            ? cur
                                            : [
                                                  ...cur,
                                                  {
                                                      id: nextPinId.current++,
                                                      ms,
                                                      gen: loaded?.gen ?? 0,
                                                      status: 'queued' as const,
                                                      values: null,
                                                  },
                                              ].sort((a, b) => a.ms - b.ms),
                                    )
                                }
                                onRemovePin={(id) =>
                                    setPins((cur) =>
                                        cur.filter((p) => p.id !== id),
                                    )
                                }
                            />
                        ) : graphData ? (
                            <HistoryGraph
                                data={graphData}
                                onZoomChange={setZoom}
                            />
                        ) : null}
                    </div>
                ) : null}
            </div>
            {download.dialog}
            {printJob && (
                <HistoryPrintView
                    header={printJob.header}
                    panels={printJob.panels}
                />
            )}
        </>
    );
}

TagHistoryPage.layout = {
    breadcrumbs: [],
};
