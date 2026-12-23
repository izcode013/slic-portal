import {
    ArrowDown,
    ArrowUp,
    ChevronLeft,
    ChevronRight,
    Download,
    LineChart,
    Pencil,
    Table2,
    X,
} from 'lucide-react';
import {
    Fragment,
    type ReactNode,
    useDeferredValue,
    useEffect,
    useId,
    useMemo,
    useRef,
    useState,
} from 'react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import {
    Select,
    SelectContent,
    SelectItem,
    SelectTrigger,
    SelectValue,
} from '@/components/ui/select';
import { Spinner } from '@/components/ui/spinner';
import { rigParam, sendJson } from '@/lib/http';
import {
    matchesTagFilters,
    programTagCounts,
    type ShowFilter,
} from '@/lib/program-tag-filters';
import {
    HISTORY_MAX_TAGS,
    type HistoryTag,
    type HistoryView,
} from '@/lib/tag-history';
import { staleSelectionNotice } from '@/lib/tag-selection';
import { cn } from '@/lib/utils';

const LIVE_POLL_MS = 5000;
const LIVE_TIMEOUT_MS = 15000;
const PAGE_SIZE = 200;
export const NOTE_MAX = 300;
export const UNITS_MAX = 16;
/** Roles that may change tag notes (matches User::TAG_NOTE_ROLES). */
export const TAG_NOTE_ROLES: readonly string[] = ['Admin'];

type LiveValue = number | boolean | string | null;

type UsedInBlock = {
    block: string;
    block_name?: string;
    networks: (number | null)[];
    /** Further networks in this block that were left out. */
    more?: number;
};

type UsedIn = {
    count: number;
    /** Further blocks that were left out. */
    more_blocks?: number;
    blocks: UsedInBlock[];
};

type ProgramTag = {
    name: string;
    address?: string;
    datatype?: string;
    table?: string;
    comment?: string;
    /** Portal note and units people added (plain text; "" when none). */
    note?: string;
    units?: string;
    plc?: string;
    live?: boolean;
    value?: LiveValue;
    extra?: boolean;
    /** Battleship logs this address, so it has history. */
    logged?: boolean;
    used_in?: UsedIn | null;
};

type LiveStatus = 'live' | 'stale' | 'no_data' | 'off' | 'error';

type LiveSummary = {
    status: LiveStatus;
    age_s?: number | null;
    logged?: number;
    live?: number;
    total?: number;
    extra?: number;
    error?: string | null;
};

type TagList = {
    has_program?: boolean;
    vendor?: string;
    plc?: string;
    count?: number;
    tags?: ProgramTag[];
    live?: LiveSummary;
    error?: string | null;
    message?: string;
};

type LiveValuesPayload = {
    configured?: boolean;
    ok?: boolean;
    no_data?: boolean;
    stale?: boolean;
    age_s?: number | null;
    values?: Record<string, LiveValue>;
    error?: string | null;
};

type LivePoll = {
    status: LiveStatus;
    age_s: number | null;
    error: string | null;
    /** Normalised address → value; only filled while status is "live". */
    values: Map<string, LiveValue>;
};

type SortKey =
    | 'name'
    | 'address'
    | 'used'
    | 'datatype'
    | 'table'
    | 'comment'
    | 'units'
    | 'live';

const SORT_OPTIONS: { key: SortKey; label: string }[] = [
    { key: 'name', label: 'Name' },
    { key: 'address', label: 'Address' },
    { key: 'used', label: 'Used in' },
    { key: 'datatype', label: 'Type' },
    { key: 'table', label: 'Table' },
    { key: 'comment', label: 'Comment' },
    { key: 'units', label: 'Units' },
    { key: 'live', label: 'Live' },
];

type TagNote = { note: string; units: string };

function tagNotesUrl(rigId: string, plcId: string): string {
    return `/rigs/${rigParam(rigId)}/plcs/${encodeURIComponent(plcId)}/tag-notes`;
}

function usedCount(tag: ProgramTag): number {
    return tag.used_in?.count ?? 0;
}

/** "FB30 NW25 · FB192 NW6,7" plus how many blocks/networks were left out. */
function usedInText(used: UsedIn): { text: string; more: number } {
    const text = used.blocks
        .map((b) => {
            const nets = b.networks.filter((n): n is number => n != null);

            return nets.length > 0 ? `${b.block} NW${nets.join(',')}` : b.block;
        })
        .join(' · ');
    const more =
        (used.more_blocks ?? 0) +
        used.blocks.reduce((n, b) => n + (b.more ?? 0), 0);

    return { text, more };
}

const collator = new Intl.Collator(undefined, {
    numeric: true,
    sensitivity: 'base',
});

function tagsUrl(rigId: string, plcId: string): string {
    return `/rigs/${rigParam(rigId)}/plcs/${encodeURIComponent(plcId)}/program-tags?live=1`;
}

function liveValuesUrl(rigId: string, plcId: string): string {
    return `/rigs/${rigParam(rigId)}/plcs/${encodeURIComponent(plcId)}/live-values?items=0`;
}

const AREA_ALIASES: Record<string, string> = {
    E: 'I',
    A: 'Q',
    PE: 'PI',
    PA: 'PQ',
};

/** Same rules as slicbot xref.norm_address, so polled values land on the rows the API matched. */
function normAddress(text: string): string {
    let t = String(text || '')
        .replace(/\s+/g, '')
        .toUpperCase();
    if (!t) {
        return '';
    }
    if (
        t.startsWith('DI') &&
        t.includes('.') &&
        /\d/.test(t.charAt(2)) &&
        t.slice(2).includes('DB')
    ) {
        t = `DB${t.slice(2)}`;
    }
    if (t.startsWith('DB') && t.includes('.') && t.slice(2).includes('DB')) {
        return t;
    }
    const m = /^([A-Z]+?)(\d.*)$/.exec(t);
    if (!m) {
        return t;
    }

    return (AREA_ALIASES[m[1]] ?? m[1]) + m[2];
}

/** Same status rules as slicbot live_values.merge_tags: stale or missing data marks nothing live. */
function pollFromPayload(body: LiveValuesPayload): LivePoll {
    const values = new Map<string, LiveValue>();
    const age = body.age_s ?? null;
    if (body.configured === false) {
        return { status: 'off', age_s: age, error: null, values };
    }
    if (!body.ok) {
        return {
            status: 'error',
            age_s: age,
            error: body.error || null,
            values,
        };
    }
    const raw = body.values ?? {};
    if (body.no_data || Object.keys(raw).length === 0) {
        return { status: 'no_data', age_s: age, error: null, values };
    }
    if (body.stale) {
        return { status: 'stale', age_s: age, error: null, values };
    }
    for (const [addr, val] of Object.entries(raw)) {
        if (val !== null && val !== undefined) {
            values.set(normAddress(addr), val);
        }
    }

    return { status: 'live', age_s: age, error: null, values };
}

function liveReason(
    status: LiveStatus,
    age: number | null,
    error: string | null,
): string {
    switch (status) {
        case 'stale':
            return `data is ${Math.round(age ?? 0)} s old`;
        case 'no_data':
            return 'no live data in the last 2 minutes';
        case 'off':
            return 'not linked to live data';
        case 'error':
            return `live data unavailable${error ? `: ${error}` : ''}`;
        default:
            return '';
    }
}

function isBoolType(datatype: string | undefined): boolean {
    return (datatype || '').toUpperCase().includes('BOOL');
}

function isWholeNumberType(datatype: string | undefined): boolean {
    const t = (datatype || '').toUpperCase();

    return (
        t.includes('BYTE') ||
        t.includes('WORD') ||
        t.includes('INT') ||
        t.includes('DINT') ||
        t.includes('DWORD')
    );
}

function isRealType(datatype: string | undefined): boolean {
    const t = (datatype || '').toUpperCase();

    return t.includes('REAL') || t.includes('FLOAT');
}

function formatLiveNumber(value: LiveValue, datatype: string | undefined) {
    if (value === null) {
        return '';
    }
    const n = typeof value === 'number' ? value : Number(value);
    if (!Number.isFinite(n)) {
        return String(value);
    }
    if (isWholeNumberType(datatype) || isBoolType(datatype)) {
        return String(Math.round(n));
    }
    if (isRealType(datatype) || !Number.isInteger(n)) {
        return String(Math.round(n * 1000) / 1000);
    }

    return String(n);
}

function sortText(tag: ProgramTag, key: SortKey): string {
    if (key === 'live' || key === 'used') {
        return tag.name || '';
    }
    if (key === 'comment') {
        return [tag.note, tag.comment].filter(Boolean).join(' ');
    }

    return String(tag[key] || '');
}

/**
 * Tags from the PLC's active uploaded program with their live values (read-only).
 * The full list loads once with ?live=1; after that only the small live-values
 * payload is polled and matched onto the rows, so the big list is never refetched.
 */
export function PlcProgramTags({
    rigId,
    plcId,
    plcName,
    onOpenAddress,
    selected,
    onToggleTag,
    onClearSelection,
    onPruneSelection,
    onOpenHistory,
    onDownloadTagList,
    canEditNotes = false,
}: {
    rigId: string;
    plcId: string;
    plcName: string;
    /** Admin: a pencil on each row edits the tag's note and units. */
    canEditNotes?: boolean;
    onOpenAddress?: (address: string) => void;
    /** Normalized addresses picked for Tag history; shared via the tag-selection store. */
    selected: ReadonlySet<string>;
    onToggleTag: (tag: HistoryTag, on: boolean) => void;
    onClearSelection: () => void;
    onPruneSelection?: (validAddresses: Iterable<string>) => number;
    onOpenHistory: (view: HistoryView) => void;
    /** Every tag of the active program as a CSV (asks first). */
    onDownloadTagList: () => void;
}) {
    const [list, setList] = useState<TagList | null>(null);
    const [staleNotice, setStaleNotice] = useState<string | null>(null);
    const prunedPlc = useRef<string | null>(null);
    const [poll, setPoll] = useState<LivePoll | null>(null);
    const [extraTags, setExtraTags] = useState<ProgramTag[]>([]);
    const [query, setQuery] = useState('');
    const [show, setShow] = useState<ShowFilter>('all');
    const liveOnly = show === 'live';
    const [usedOnly, setUsedOnly] = useState(false);
    const [noteOnly, setNoteOnly] = useState(false);
    const [inProgramOnly, setInProgramOnly] = useState(false);
    /** Notes saved in this panel since the list loaded, by normalized address. */
    const [noteEdits, setNoteEdits] = useState<Map<string, TagNote>>(
        () => new Map(),
    );
    const [editing, setEditing] = useState<string | null>(null);
    const [error, setError] = useState<string | null>(null);
    const [sortKey, setSortKey] = useState<SortKey>('name');
    const [sortDir, setSortDir] = useState<'asc' | 'desc'>('asc');
    const [pageState, setPageState] = useState({ key: '', page: 0 });
    const deferredQuery = useDeferredValue(query.trim().toLowerCase());

    useEffect(() => {
        const controller = new AbortController();
        setList(null);
        setPoll(null);
        setExtraTags([]);
        setNoteEdits(new Map());
        setEditing(null);
        setError(null);

        fetch(tagsUrl(rigId, plcId), {
            headers: { Accept: 'application/json' },
            signal: controller.signal,
        })
            .then(async (res) => {
                const body = (await res.json()) as TagList;
                if (!res.ok) {
                    throw new Error(
                        body.message || body.error || `HTTP ${res.status}`,
                    );
                }
                setList(body);
            })
            .catch((e: unknown) => {
                if (!controller.signal.aborted) {
                    setError(e instanceof Error ? e.message : String(e));
                }
            });

        return () => controller.abort();
    }, [rigId, plcId]);

    const baseTags = list?.tags;
    const sourcePlc = list?.plc || plcName;
    const allTags = useMemo(() => {
        const tags = [...(baseTags ?? []), ...extraTags];
        if (noteEdits.size === 0) {
            return tags;
        }

        return tags.map((tag) => {
            const edit = tag.address
                ? noteEdits.get(normAddress(tag.address))
                : undefined;

            return edit ? { ...tag, ...edit } : tag;
        });
    }, [baseTags, extraTags, noteEdits]);
    const meta = useMemo(
        () =>
            allTags.map((tag) => ({
                key: normAddress(tag.address || ''),
                hay: [
                    tag.name,
                    tag.address,
                    tag.datatype,
                    tag.table,
                    tag.note,
                    tag.comment,
                    tag.units,
                ]
                    .filter(Boolean)
                    .join('\n')
                    .toLowerCase(),
            })),
        [allTags],
    );
    const knownKeys = useRef(new Set<string>());

    useEffect(() => {
        knownKeys.current = new Set(
            (baseTags ?? []).map((tag) => normAddress(tag.address || '')),
        );
    }, [baseTags]);

    const listReady = Boolean(list?.has_program);

    useEffect(() => {
        setStaleNotice(null);
        prunedPlc.current = null;
    }, [plcId]);

    useEffect(() => {
        if (!listReady || !onPruneSelection || prunedPlc.current === plcId) {
            return;
        }
        prunedPlc.current = plcId;
        const valid = (list?.tags ?? [])
            .filter((t) => t.logged && t.address)
            .map((t) => t.address as string);
        const removed = onPruneSelection(valid);
        if (removed > 0) {
            setStaleNotice(staleSelectionNotice(removed));
        }
    }, [listReady, list, onPruneSelection, plcId]);

    // Values only, every 5 s while the panel is open and the tab is visible; never two at once.
    useEffect(() => {
        if (!listReady) {
            return;
        }
        let cancelled = false;
        let busy = false;
        let stopped = false;
        let controller: AbortController | null = null;

        const tick = async () => {
            if (
                cancelled ||
                stopped ||
                busy ||
                document.visibilityState === 'hidden'
            ) {
                return;
            }
            busy = true;
            const ctrl = new AbortController();
            controller = ctrl;
            const timeout = setTimeout(() => ctrl.abort(), LIVE_TIMEOUT_MS);
            try {
                const res = await fetch(liveValuesUrl(rigId, plcId), {
                    headers: { Accept: 'application/json' },
                    signal: ctrl.signal,
                });
                const body = (await res
                    .json()
                    .catch(() => ({}))) as LiveValuesPayload & {
                    message?: string;
                };
                if (cancelled) {
                    return;
                }
                if (!res.ok) {
                    setPoll({
                        status: 'error',
                        age_s: null,
                        error: body.message || `HTTP ${res.status}`,
                        values: new Map(),
                    });

                    return;
                }
                if (body.configured === false) {
                    stopped = true;
                }
                const next = pollFromPayload(body);
                setPoll(next);
                // Logged addresses the tag list does not have get a row of their own.
                const extras: ProgramTag[] = [];
                if (next.status === 'live') {
                    for (const [addr, val] of Object.entries(
                        body.values ?? {},
                    )) {
                        if (
                            val !== null &&
                            !knownKeys.current.has(normAddress(addr))
                        ) {
                            extras.push({
                                name: addr,
                                address: addr,
                                plc: sourcePlc,
                                extra: true,
                                logged: true,
                            });
                        }
                    }
                }
                const sig = extras.map((t) => t.address).join('|');
                setExtraTags((cur) =>
                    cur.map((t) => t.address).join('|') === sig ? cur : extras,
                );
            } catch {
                if (!cancelled) {
                    setPoll({
                        status: 'error',
                        age_s: null,
                        error: 'no answer',
                        values: new Map(),
                    });
                }
            } finally {
                clearTimeout(timeout);
                busy = false;
            }
        };

        const timer = setInterval(() => void tick(), LIVE_POLL_MS);
        const onVisibility = () => {
            if (document.visibilityState === 'visible') {
                void tick();
            }
        };
        document.addEventListener('visibilitychange', onVisibility);

        return () => {
            cancelled = true;
            clearInterval(timer);
            controller?.abort();
            document.removeEventListener('visibilitychange', onVisibility);
        };
    }, [listReady, rigId, plcId, sourcePlc]);

    /** Live value per row (null = no live value right now). */
    const values = useMemo<LiveValue[]>(
        () =>
            allTags.map((tag, i) => {
                if (poll) {
                    return poll.status === 'live'
                        ? (poll.values.get(meta[i].key) ?? null)
                        : null;
                }

                return tag.live ? (tag.value ?? null) : null;
            }),
        [allTags, meta, poll],
    );

    // Sort order only depends on the text columns, so it is not redone on every poll.
    const order = useMemo(() => {
        const direction = sortDir === 'desc' && sortKey !== 'live' ? -1 : 1;
        const idx = allTags.map((_, i) => i);
        idx.sort((a, b) => {
            if (sortKey === 'used') {
                // Ascending here means most used first.
                const byCount = usedCount(allTags[b]) - usedCount(allTags[a]);
                if (byCount !== 0) {
                    return byCount * direction;
                }
            }
            const primary = collator.compare(
                sortText(allTags[a], sortKey),
                sortText(allTags[b], sortKey),
            );
            if (primary !== 0) {
                return primary * direction;
            }

            return collator.compare(allTags[a].name, allTags[b].name);
        });

        return idx;
    }, [allTags, sortKey, sortDir]);

    const textMatches = useMemo(
        () =>
            deferredQuery
                ? order.filter((i) => meta[i].hay.includes(deferredQuery))
                : order,
        [order, meta, deferredQuery],
    );
    const visible = useMemo(() => {
        const filters = { show, inProgramOnly, usedOnly, noteOnly };
        const isLive = (i: number) => values[i] !== null;
        const rows = textMatches.filter((i) =>
            matchesTagFilters(allTags[i], isLive(i), filters),
        );
        if (sortKey !== 'live') {
            return rows;
        }
        const live = rows.filter(isLive);
        const rest = rows.filter((i) => !isLive(i));

        return sortDir === 'asc' ? [...live, ...rest] : [...rest, ...live];
    }, [
        textMatches,
        values,
        show,
        inProgramOnly,
        usedOnly,
        noteOnly,
        allTags,
        sortKey,
        sortDir,
    ]);

    const liveCount = useMemo(
        () => values.reduce<number>((n, v) => (v !== null ? n + 1 : n), 0),
        [values],
    );
    const counts = useMemo(
        () => programTagCounts(allTags, values),
        [allTags, values],
    );
    const total =
        list?.live?.total ??
        (baseTags ?? []).filter((tag) => !tag.extra).length;
    const status: LiveStatus | null =
        poll?.status ?? list?.live?.status ?? null;
    const age = poll ? poll.age_s : (list?.live?.age_s ?? null);
    const reason = status
        ? liveReason(
              status,
              age,
              poll ? poll.error : (list?.live?.error ?? null),
          )
        : '';

    const selectionFull = selected.size >= HISTORY_MAX_TAGS;
    const pageKey = `${deferredQuery}|${show}|${inProgramOnly}|${usedOnly}|${noteOnly}|${sortKey}|${sortDir}`;
    const pageCount = Math.max(1, Math.ceil(visible.length / PAGE_SIZE));
    const page = Math.min(
        pageState.key === pageKey ? pageState.page : 0,
        pageCount - 1,
    );
    const pageRows = visible.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE);
    const goPage = (next: number) =>
        setPageState({
            key: pageKey,
            page: Math.max(0, Math.min(pageCount - 1, next)),
        });

    const chooseSort = (key: SortKey) => {
        if (sortKey === key) {
            setSortDir((dir) => (dir === 'asc' ? 'desc' : 'asc'));

            return;
        }
        setSortKey(key);
        setSortDir('asc');
    };

    const header = (key: SortKey, label: string) => {
        const active = sortKey === key;

        return (
            <th
                className="px-2 py-1.5 font-medium"
                aria-sort={
                    active
                        ? sortDir === 'asc'
                            ? 'ascending'
                            : 'descending'
                        : 'none'
                }
            >
                <button
                    type="button"
                    className="inline-flex items-center gap-1 hover:underline"
                    onClick={() => chooseSort(key)}
                >
                    {label}
                    {active ? (
                        sortDir === 'asc' ? (
                            <ArrowUp className="size-3" />
                        ) : (
                            <ArrowDown className="size-3" />
                        )
                    ) : null}
                </button>
            </th>
        );
    };

    const openLink = (address: string, label: string) =>
        onOpenAddress ? (
            <button
                type="button"
                title={`Open the blocks that use ${address}`}
                className="cursor-pointer text-left font-mono text-link underline-offset-2 hover:underline focus-visible:rounded-sm focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
                onClick={() => onOpenAddress(address)}
            >
                {label}
            </button>
        ) : (
            label
        );

    const emptyText =
        liveOnly && status !== null && status !== 'live'
            ? `No live values: ${reason}.`
            : liveOnly && deferredQuery
              ? 'No live tags match this filter.'
              : liveOnly
                ? 'No tags have a live value right now.'
                : show === 'offline'
                  ? 'All matching program tags have a live value right now.'
                  : show === 'logged'
                    ? 'No tags match that are logged by battleship.'
                    : noteOnly && !deferredQuery && !usedOnly
                      ? 'No tags have a note yet.'
                      : usedOnly && !deferredQuery
                        ? 'No tags are used in the logic.'
                        : 'No tags match this filter.';

    return (
        <div className="space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="text-xs text-muted-foreground">
                    {list
                        ? `${(list.count ?? total).toLocaleString()} tags from the active uploaded program${list.vendor ? ` (${list.vendor})` : ''}${plcName ? ` on ${plcName}` : ''}.`
                        : 'Reading the uploaded program tag list…'}
                </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
                <div
                    role="group"
                    aria-label="Show tags"
                    className="inline-flex h-8 overflow-hidden rounded-md border text-xs"
                >
                    {(
                        [
                            ['all', 'All', undefined],
                            ['live', 'Live only', undefined],
                            [
                                'offline',
                                'Offline',
                                'Program tags with no live value right now',
                            ],
                            [
                                'logged',
                                'Logged',
                                'Only tags battleship logs, so they have history',
                            ],
                        ] as const
                    ).map(([value, label, title]) => (
                        <button
                            key={value}
                            type="button"
                            title={title}
                            aria-pressed={show === value}
                            onClick={() => setShow(value)}
                            className={cn(
                                'px-2.5 font-medium transition-colors',
                                show === value
                                    ? 'bg-primary text-primary-foreground'
                                    : 'hover:bg-muted',
                            )}
                        >
                            {label}
                        </button>
                    ))}
                </div>
                <button
                    type="button"
                    aria-pressed={inProgramOnly}
                    title="Hide rows marked not in tag list; show only the program's own tags"
                    onClick={() => setInProgramOnly((on) => !on)}
                    className={cn(
                        'h-8 rounded-md border px-2.5 text-xs font-medium transition-colors',
                        inProgramOnly
                            ? 'bg-primary text-primary-foreground'
                            : 'hover:bg-muted',
                    )}
                >
                    In program
                </button>
                <button
                    type="button"
                    aria-pressed={noteOnly}
                    title="Only tags that have a portal note or units"
                    onClick={() => setNoteOnly((on) => !on)}
                    className={cn(
                        'h-8 rounded-md border px-2.5 text-xs font-medium transition-colors',
                        noteOnly
                            ? 'bg-primary text-primary-foreground'
                            : 'hover:bg-muted',
                    )}
                >
                    Has note
                </button>
                <button
                    type="button"
                    aria-pressed={usedOnly}
                    title="Only tags that appear in the logic"
                    onClick={() => setUsedOnly((on) => !on)}
                    className={cn(
                        'h-8 rounded-md border px-2.5 text-xs font-medium transition-colors',
                        usedOnly
                            ? 'bg-primary text-primary-foreground'
                            : 'hover:bg-muted',
                    )}
                >
                    Used only
                </button>
                {list?.has_program && (
                    <>
                        <span
                            className={cn(
                                'text-xs tabular-nums',
                                status === 'live'
                                    ? 'font-medium'
                                    : 'text-muted-foreground',
                            )}
                        >
                            {status === 'live' && (
                                <span className="mr-1 inline-block size-1.5 rounded-full bg-emerald-500 align-middle dark:bg-success" />
                            )}
                            {liveCount.toLocaleString()} /{' '}
                            {total.toLocaleString()} live
                            {status === null
                                ? ' · checking live data…'
                                : status !== 'live'
                                  ? ` · ${reason}`
                                  : ''}
                        </span>
                        <span className="text-xs text-muted-foreground tabular-nums">
                            {counts.liveInProgram.toLocaleString()} live in
                            program · {counts.offlineInProgram.toLocaleString()}{' '}
                            offline in program ·{' '}
                            {counts.notInTagList.toLocaleString()} not in tag
                            list
                        </span>
                    </>
                )}
                {status === 'live' && age !== null && (
                    <span className="text-xs text-muted-foreground">
                        updated {Math.max(0, Math.round(age))}s ago
                    </span>
                )}
                <div className="ml-auto flex flex-wrap items-center gap-2">
                    {(
                        [
                            ['table', 'Table view', Table2],
                            ['graph', 'Graph view', LineChart],
                        ] as const
                    ).map(([view, label, Icon]) => (
                        // The wrapper keeps the tooltip on a disabled button.
                        <span
                            key={view}
                            className="inline-flex"
                            title={
                                selected.size
                                    ? `Open the history of the ticked tags as a ${view}`
                                    : 'Tick one or more logged tags first'
                            }
                        >
                            <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                disabled={selected.size === 0}
                                onClick={() => onOpenHistory(view)}
                            >
                                <Icon />
                                {label}
                            </Button>
                        </span>
                    ))}
                    <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        disabled={!list?.has_program}
                        title="Every tag of the active program as a CSV file"
                        onClick={onDownloadTagList}
                    >
                        <Download />
                        Tag list (CSV)
                    </Button>
                </div>
            </div>
            <div className="flex flex-wrap items-center gap-2">
                <input
                    type="search"
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    placeholder="Filter tags"
                    aria-label="Filter program tags"
                    className="h-8 min-w-40 flex-1 rounded-md border bg-background px-2 text-sm"
                />
                <label className="flex items-center gap-1 text-xs text-muted-foreground">
                    Sort
                    <Select
                        value={sortKey}
                        onValueChange={(value) => {
                            setSortKey(value as SortKey);
                            setSortDir('asc');
                        }}
                    >
                        <SelectTrigger
                            size="sm"
                            aria-label="Sort program tags"
                            className="min-w-28"
                        >
                            <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                            {SORT_OPTIONS.map((option) => (
                                <SelectItem key={option.key} value={option.key}>
                                    {option.label}
                                </SelectItem>
                            ))}
                        </SelectContent>
                    </Select>
                </label>
                <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    aria-label={
                        sortDir === 'asc' ? 'Sort ascending' : 'Sort descending'
                    }
                    onClick={() =>
                        setSortDir((dir) => (dir === 'asc' ? 'desc' : 'asc'))
                    }
                >
                    {sortDir === 'asc' ? <ArrowUp /> : <ArrowDown />}
                    {sortKey === 'live'
                        ? sortDir === 'asc'
                            ? 'Live first'
                            : 'Live last'
                        : sortKey === 'used'
                          ? sortDir === 'asc'
                              ? 'Most used first'
                              : 'Least used first'
                          : sortDir === 'asc'
                            ? 'A to Z'
                            : 'Z to A'}
                </Button>
            </div>
            {error && <p className="text-sm text-destructive-text">{error}</p>}
            {list?.error && (
                <p className="text-sm text-muted-foreground">{list.error}</p>
            )}
            {!list && !error ? (
                <p className="flex items-center gap-2 py-2 text-sm text-muted-foreground">
                    <Spinner /> Reading program tags…
                </p>
            ) : (
                <>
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
                    {selected.size > 0 && (
                        <div className="flex flex-wrap items-center gap-2 rounded-md border bg-muted/50 px-2 py-1.5 text-xs">
                            <span className="font-medium tabular-nums">
                                {selected.size} selected
                            </span>
                            {selectionFull && (
                                <span className="text-muted-foreground">
                                    ({HISTORY_MAX_TAGS} is the most)
                                </span>
                            )}
                            <Button
                                type="button"
                                size="sm"
                                variant="ghost"
                                className="h-7"
                                onClick={onClearSelection}
                            >
                                <X />
                                Clear
                            </Button>
                        </div>
                    )}
                    <div className="max-h-[60vh] overflow-auto rounded-md border">
                        <table className="w-full text-left text-xs">
                            <thead className="sticky top-0 bg-muted">
                                <tr>
                                    <th className="w-8 px-2 py-1.5">
                                        <span className="sr-only">
                                            Select for history
                                        </span>
                                    </th>
                                    {header('name', 'Name')}
                                    {header('address', 'Address')}
                                    {header('used', 'Used in')}
                                    {header('datatype', 'Type')}
                                    {header('table', 'Table')}
                                    {header('comment', 'Comment')}
                                    {header('units', 'Units')}
                                    {header('live', 'Value')}
                                </tr>
                            </thead>
                            <tbody>
                                {pageRows.map((i) => {
                                    const tag = allTags[i];
                                    const checked = Boolean(
                                        tag.address &&
                                        selected.has(normAddress(tag.address)),
                                    );

                                    const isEditing = Boolean(
                                        tag.address && editing === tag.address,
                                    );

                                    return (
                                        <Fragment key={i}>
                                            <TagRow
                                                tag={tag}
                                                value={values[i]}
                                                checked={checked}
                                                selectionFull={selectionFull}
                                                onToggle={onToggleTag}
                                                openLink={openLink}
                                                onOpenAddress={onOpenAddress}
                                                onEditNote={
                                                    canEditNotes && tag.address
                                                        ? () =>
                                                              setEditing(
                                                                  isEditing
                                                                      ? null
                                                                      : tag.address!,
                                                              )
                                                        : undefined
                                                }
                                                editing={isEditing}
                                            />
                                            {isEditing && (
                                                <tr className="border-t bg-muted/30">
                                                    <td colSpan={9}>
                                                        <TagNoteEditor
                                                            url={tagNotesUrl(
                                                                rigId,
                                                                plcId,
                                                            )}
                                                            tag={tag}
                                                            onCancel={() =>
                                                                setEditing(null)
                                                            }
                                                            onSaved={(
                                                                saved,
                                                            ) => {
                                                                setNoteEdits(
                                                                    (cur) =>
                                                                        new Map(
                                                                            cur,
                                                                        ).set(
                                                                            normAddress(
                                                                                tag.address!,
                                                                            ),
                                                                            saved,
                                                                        ),
                                                                );
                                                                setEditing(
                                                                    null,
                                                                );
                                                            }}
                                                        />
                                                    </td>
                                                </tr>
                                            )}
                                        </Fragment>
                                    );
                                })}
                                {list && visible.length === 0 && (
                                    <tr>
                                        <td
                                            colSpan={9}
                                            className="px-2 py-3 text-muted-foreground"
                                        >
                                            {emptyText}
                                        </td>
                                    </tr>
                                )}
                            </tbody>
                        </table>
                    </div>
                    {visible.length > PAGE_SIZE && (
                        <div className="flex items-center justify-end gap-2 text-xs text-muted-foreground">
                            <span className="tabular-nums">
                                Rows {(page * PAGE_SIZE + 1).toLocaleString()}–
                                {Math.min(
                                    (page + 1) * PAGE_SIZE,
                                    visible.length,
                                ).toLocaleString()}{' '}
                                of {visible.length.toLocaleString()}
                            </span>
                            <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                aria-label="Previous page"
                                disabled={page === 0}
                                onClick={() => goPage(page - 1)}
                            >
                                <ChevronLeft />
                            </Button>
                            <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                aria-label="Next page"
                                disabled={page >= pageCount - 1}
                                onClick={() => goPage(page + 1)}
                            >
                                <ChevronRight />
                            </Button>
                        </div>
                    )}
                </>
            )}
        </div>
    );
}

/** Inline editor for one tag's portal note and units. Plain text only. */
function TagNoteEditor({
    url,
    tag,
    onSaved,
    onCancel,
}: {
    url: string;
    tag: ProgramTag;
    onSaved: (saved: TagNote) => void;
    onCancel: () => void;
}) {
    const [note, setNote] = useState(tag.note ?? '');
    const [units, setUnits] = useState(tag.units ?? '');
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const hasNote = Boolean(tag.note || tag.units);
    const id = useId();
    const noteId = `${id}-note`;
    const unitsId = `${id}-units`;

    const save = async (next: TagNote) => {
        setBusy(true);
        setError(null);
        try {
            await sendJson('PUT', url, { address: tag.address, ...next });
            onSaved(next);
        } catch (e) {
            setError(e instanceof Error ? e.message : String(e));
        } finally {
            setBusy(false);
        }
    };

    return (
        <form
            className="space-y-2 px-3 py-2"
            onSubmit={(e) => {
                e.preventDefault();
                void save({ note: note.trim(), units: units.trim() });
            }}
            onKeyDown={(e) => {
                if (e.key === 'Escape') {
                    onCancel();
                }
            }}
        >
            <p className="text-xs text-muted-foreground">
                Notes are saved in the portal and are read by SlicBot. They are
                never sent to the PLC.
            </p>
            <div className="flex flex-wrap items-start gap-3">
                <div className="min-w-60 flex-1 space-y-1">
                    <label htmlFor={noteId} className="text-xs font-medium">
                        Note
                    </label>
                    <textarea
                        id={noteId}
                        autoFocus
                        rows={2}
                        maxLength={NOTE_MAX}
                        value={note}
                        onChange={(e) => setNote(e.target.value)}
                        className="block w-full resize-y rounded-md border bg-background px-2 py-1 text-xs"
                    />
                    <p
                        className="text-right text-[10px] text-muted-foreground tabular-nums"
                        aria-live="polite"
                    >
                        {note.length} / {NOTE_MAX}
                    </p>
                </div>
                <div className="w-28 space-y-1">
                    <label htmlFor={unitsId} className="text-xs font-medium">
                        Units
                    </label>
                    <input
                        id={unitsId}
                        maxLength={UNITS_MAX}
                        value={units}
                        onChange={(e) => setUnits(e.target.value)}
                        placeholder="bar, rpm…"
                        className="block h-7 w-full rounded-md border bg-background px-2 text-xs"
                    />
                </div>
            </div>
            {error && (
                <p className="text-xs text-destructive-text" role="alert">
                    {error}
                </p>
            )}
            <div className="flex flex-wrap items-center gap-2">
                <Button type="submit" size="sm" disabled={busy}>
                    {busy && <Spinner />}
                    Save
                </Button>
                <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={busy}
                    onClick={onCancel}
                >
                    Cancel
                </Button>
                {hasNote && (
                    <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        className="ml-auto text-destructive-text"
                        disabled={busy}
                        onClick={() => void save({ note: '', units: '' })}
                    >
                        Delete note
                    </Button>
                )}
            </div>
        </form>
    );
}

function UsedInCell({
    tag,
    onOpenAddress,
}: {
    tag: ProgramTag;
    onOpenAddress?: (address: string) => void;
}) {
    const used = tag.used_in;
    if (!used || used.count < 1) {
        return <span className="text-muted-foreground">—</span>;
    }
    const { text, more } = usedInText(used);
    const label = (
        <>
            <span className="truncate">{text}</span>
            {more > 0 && (
                <span className="shrink-0 text-muted-foreground">
                    +{more} more
                </span>
            )}
        </>
    );
    const title = `${text}${more > 0 ? ` +${more} more` : ''} (${used.count} ${used.count === 1 ? 'use' : 'uses'})`;

    return tag.address && onOpenAddress ? (
        <button
            type="button"
            title={`${title}. Open the blocks that use ${tag.address}`}
            className="flex max-w-[18rem] cursor-pointer items-center gap-1 text-left font-mono text-link underline-offset-2 hover:underline focus-visible:rounded-sm focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
            onClick={() => onOpenAddress(tag.address!)}
        >
            {label}
        </button>
    ) : (
        <span
            title={title}
            className="flex max-w-[18rem] items-center gap-1 font-mono"
        >
            {label}
        </span>
    );
}

function TagRow({
    tag,
    value,
    checked,
    selectionFull,
    onToggle,
    openLink,
    onOpenAddress,
    onEditNote,
    editing = false,
}: {
    tag: ProgramTag;
    value: LiveValue;
    checked: boolean;
    selectionFull: boolean;
    onToggle: (tag: HistoryTag, on: boolean) => void;
    openLink: (address: string, label: string) => ReactNode;
    onOpenAddress?: (address: string) => void;
    /** Set only for people who may change notes. */
    onEditNote?: () => void;
    editing?: boolean;
}) {
    const live = value !== null;
    const bool = isBoolType(tag.datatype) || typeof value === 'boolean';
    const on = live && Number(value) !== 0;
    const selectable = Boolean(tag.logged && tag.address);
    const blocked = !checked && (!selectable || selectionFull);
    const checkTitle = !selectable
        ? 'Not logged by battleship, so there is no history'
        : blocked
          ? `At most ${HISTORY_MAX_TAGS} tags`
          : checked
            ? 'Remove from history export'
            : 'Add to history export';

    return (
        <tr
            className={cn(
                'border-t',
                checked &&
                    'bg-selected dark:shadow-[inset_2px_0_0_var(--color-primary)]',
            )}
        >
            <td className="px-2 py-1">
                {/* The wrapper keeps the tooltip on a disabled box. */}
                <span className="inline-flex" title={checkTitle}>
                    <Checkbox
                        checked={checked}
                        disabled={blocked}
                        aria-label={`${checkTitle}: ${tag.name}`}
                        onCheckedChange={(state) =>
                            tag.address &&
                            onToggle(
                                { address: tag.address, name: tag.name },
                                state === true,
                            )
                        }
                    />
                </span>
            </td>
            <td className="px-2 py-1 font-mono">
                <span className="inline-flex items-center gap-1.5">
                    <span
                        title={live ? 'Live' : undefined}
                        className={cn(
                            'size-1.5 shrink-0 rounded-full',
                            live && 'bg-emerald-500 dark:bg-success',
                        )}
                    />
                    {tag.address ? openLink(tag.address, tag.name) : tag.name}
                    {tag.extra && (
                        <span
                            className="rounded border border-dashed px-1 font-sans text-[10px] text-muted-foreground"
                            title="Logged to battleship but not in the program's tag list"
                        >
                            not in tag list
                        </span>
                    )}
                </span>
            </td>
            <td className="px-2 py-1 font-mono whitespace-nowrap">
                {tag.address ? openLink(tag.address, tag.address) : '—'}
            </td>
            <td className="px-2 py-1 whitespace-nowrap">
                <UsedInCell tag={tag} onOpenAddress={onOpenAddress} />
            </td>
            <td className="px-2 py-1">{tag.datatype || '—'}</td>
            <td className="px-2 py-1">{tag.table || '—'}</td>
            <td className="px-2 py-1">
                <div className="flex items-start gap-1">
                    <div className="min-w-0 flex-1">
                        {tag.note && (
                            <p
                                className="whitespace-pre-line"
                                title="Portal note"
                            >
                                {tag.note}
                            </p>
                        )}
                        {tag.comment && (
                            <p
                                className="text-muted-foreground"
                                title="Comment from the PLC program"
                            >
                                {tag.comment}
                            </p>
                        )}
                        {!tag.note && !tag.comment && (
                            <span className="text-muted-foreground">—</span>
                        )}
                    </div>
                    {onEditNote && (
                        <button
                            type="button"
                            aria-label={`Edit note for ${tag.name}`}
                            aria-expanded={editing}
                            title="Edit note"
                            onClick={onEditNote}
                            className={cn(
                                'shrink-0 rounded p-0.5 text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none',
                                editing && 'bg-muted text-foreground',
                            )}
                        >
                            <Pencil className="size-3" />
                        </button>
                    )}
                </div>
            </td>
            <td className="px-2 py-1 whitespace-nowrap">
                {tag.units || <span className="text-muted-foreground">—</span>}
            </td>
            <td className="px-2 py-1 whitespace-nowrap">
                {!live ? null : bool ? (
                    <Badge
                        variant="secondary"
                        className={cn(
                            'h-5 px-1.5 font-mono text-[10px]',
                            on
                                ? 'bg-emerald-500/20 text-emerald-800 dark:bg-success/20 dark:text-success'
                                : 'bg-red-500/15 text-red-800 dark:bg-muted dark:text-muted-foreground',
                        )}
                    >
                        {on ? 'ON' : 'OFF'}
                    </Badge>
                ) : (
                    <span className="font-mono tabular-nums">
                        {formatLiveNumber(value, tag.datatype)}
                    </span>
                )}
            </td>
        </tr>
    );
}
