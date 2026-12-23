import { localDateTime, responseError } from '@/lib/download';
import { rigParam } from '@/lib/http';

export const HISTORY_MAX_TAGS = 12;
export const HISTORY_MAX_DAYS = 31;
export const HISTORY_MAX_PINS = 10;
/** Wait this long after the last control change before auto-loading. */
export const HISTORY_DEBOUNCE_MS = 600;
/** Pinned times look this far back for the last logged value. */
export const PIN_LOOKBACK_MS = 5 * 60_000;

/** A tag picked for history: the address goes to the API, the name is for people. */
export type HistoryTag = { address: string; name: string };

/** A logged tag with the portal note and units people added to it (plain text). */
export type LoggedTag = HistoryTag & { note: string; units: string };

/** Tooltip text for a tag's note: "Note (units)", or "" when it has neither. */
export function noteText(note?: string, units?: string): string {
    const n = (note ?? '').trim();
    const u = (units ?? '').trim();
    if (!n) {
        return u ? `Units: ${u}` : '';
    }

    return u ? `${n} (${u})` : n;
}

export type HistoryStep =
    | 'auto'
    | 'raw'
    | '1'
    | '5'
    | '10'
    | '30'
    | '60'
    | '300'
    | '600'
    | '1800'
    | '3600';

export const STEP_OPTIONS: { value: HistoryStep; label: string }[] = [
    { value: 'auto', label: 'Auto' },
    { value: 'raw', label: 'Raw' },
    { value: '1', label: '1 s' },
    { value: '5', label: '5 s' },
    { value: '10', label: '10 s' },
    { value: '30', label: '30 s' },
    { value: '60', label: '1 min' },
    { value: '300', label: '5 min' },
    { value: '600', label: '10 min' },
    { value: '1800', label: '30 min' },
    { value: '3600', label: '1 h' },
];

export type HistoryPreset = '15m' | '1h' | '6h' | '24h' | '7d';

export const PRESETS: { value: HistoryPreset; label: string; ms: number }[] = [
    { value: '15m', label: 'Last 15 min', ms: 15 * 60_000 },
    { value: '1h', label: 'Last 1 hour', ms: 3_600_000 },
    { value: '6h', label: 'Last 6 hours', ms: 6 * 3_600_000 },
    { value: '24h', label: 'Last 24 hours', ms: 24 * 3_600_000 },
    { value: '7d', label: 'Last 7 days', ms: 7 * 86_400_000 },
];

export type HistoryView = 'table' | 'graph';
export type TimeSort = 'asc' | 'desc';

/** Row indices ordered by timestamp (oldest first or newest first). */
export function sortedRowIndices(
    times: readonly number[],
    sort: TimeSort,
): number[] {
    const idxs = Array.from({ length: times.length }, (_, i) => i);
    idxs.sort((a, b) => {
        const diff = times[a] - times[b];

        return sort === 'asc' ? diff || a - b : -diff || b - a;
    });

    return idxs;
}

/** One selection and range; the table, the graph and the CSV all come from its result. */
export type HistoryRequest = {
    rigId: string;
    plcId: string;
    tags: HistoryTag[];
    fromMs: number;
    toMs: number;
    step: HistoryStep;
};

export type HistorySeries = { address: string; name: string; agg: string };

export type HistoryResult = {
    ok: boolean;
    from_ms: number;
    to_ms: number;
    step_s: number | null;
    points: number;
    truncated: boolean;
    series: HistorySeries[];
    times: number[];
    /** One array per series; null is a gap. */
    values: (number | null)[][];
    /** Same shape as values; truthy where the logged value really changed. */
    changed?: (boolean | number | null)[][];
    /**
     * Lowest and highest logged value in each bucket, same shape as values.
     * Null for the whole result at Raw, and per series for bits.
     */
    mins?: ((number | null)[] | null)[] | null;
    maxs?: ((number | null)[] | null)[] | null;
};

/** A series' min/max band, or null when the API sent none for it. */
export function seriesBand(
    data: HistoryResult,
    i: number,
): { mins: (number | null)[]; maxs: (number | null)[] } | null {
    const mins = data.mins?.[i];
    const maxs = data.maxs?.[i];

    return mins && maxs ? { mins, maxs } : null;
}

const MAX_TICK_DECIMALS = 15;
/** Below this tick range, labels switch to "base + offset" notation. */
const OFFSET_RANGE = 1e-6;

/** Decimal places needed so values spaced by `step` format as distinct labels. */
export function decimalsForStep(step: number): number {
    if (!Number.isFinite(step) || step <= 0 || step >= 1) {
        return 0;
    }
    let d = Math.max(0, Math.ceil(-Math.log10(step) - 1e-9));
    // Steps like 0.25 or 0.0025 need one extra place so every tick is exact.
    const scaled = step * 10 ** d;
    if (Math.abs(scaled - Math.round(scaled)) > 1e-6) {
        d += 1;
    }

    return Math.min(MAX_TICK_DECIMALS, d);
}

function allDistinct(labels: string[]): boolean {
    const shown = labels.filter((l) => l !== '');

    return new Set(shown).size === shown.length;
}

export type YTicks = {
    labels: string[];
    /** Fixed decimals used, or for "offset" the base's decimals. */
    decimals: number;
    mode: 'fixed' | 'offset';
};

/**
 * Y-axis tick labels where no two are the same: fixed decimals (up to 15), or
 * "base + offset" (for example "1.897 + 2e-7") when the ticks span less than 1e-6.
 */
export function yTickLabels(splits: number[], foundIncr?: number): YTicks {
    const finite = splits.filter((v) => v != null && Number.isFinite(v));
    const lo = Math.min(...finite);
    const hi = Math.max(...finite);
    const span = hi - lo;

    if (finite.length > 1 && span > 0 && span < OFFSET_RANGE) {
        const unit = 10 ** (Math.ceil(Math.log10(span)) + 1);
        const decimals = Math.min(20, Math.max(0, -Math.log10(unit)));
        const base = Math.floor(lo / unit) * unit;
        const baseText = String(Number(base.toFixed(decimals)));
        let labels: string[] = [];
        for (let p = 0; p <= 6; p++) {
            labels = splits.map((v) => {
                if (v == null || !Number.isFinite(v)) {
                    return '';
                }
                const off = v - base;

                return Math.abs(off) < span * 1e-9
                    ? baseText
                    : `${baseText} + ${off.toExponential(p)}`;
            });
            if (allDistinct(labels)) {
                break;
            }
        }

        return { labels, decimals, mode: 'offset' };
    }

    let step = Infinity;
    for (let i = 1; i < splits.length; i++) {
        const diff = Math.abs(splits[i] - splits[i - 1]);
        if (diff > 0 && diff < step) {
            step = diff;
        }
    }
    if (!Number.isFinite(step) && foundIncr && foundIncr > 0) {
        step = foundIncr;
    }
    const format = (d: number) =>
        splits.map((v) => {
            if (v == null || !Number.isFinite(v)) {
                return '';
            }
            const clean = Math.abs(v) < 1e-12 ? 0 : v;

            return clean.toLocaleString(undefined, {
                minimumFractionDigits: d,
                maximumFractionDigits: d,
            });
        });
    let decimals = Number.isFinite(step) ? decimalsForStep(step) : 0;
    let labels = format(decimals);
    while (!allDistinct(labels) && decimals < MAX_TICK_DECIMALS) {
        decimals += 1;
        labels = format(decimals);
    }

    return { labels, decimals, mode: 'fixed' };
}

/** uPlot axis `values` formatter built on yTickLabels. */
export function formatYAxisTicks(
    _u: unknown,
    splits: number[],
    _axisIdx?: number,
    _foundSpace?: number,
    foundIncr?: number,
): string[] {
    return yTickLabels(splits, foundIncr).labels;
}

/** Extra decimals needed for a series whose range is very small (0 for normal ranges). */
export function seriesRangeDecimals(cols: (number | null)[][]): number {
    let min = Infinity;
    let max = -Infinity;
    for (const vals of cols) {
        for (const v of vals) {
            if (v !== null && Number.isFinite(v)) {
                min = Math.min(min, v);
                max = Math.max(max, v);
            }
        }
    }
    if (min === Infinity || max <= min) {
        return 0;
    }

    return decimalsForStep((max - min) / 5);
}

function plcBase(rigId: string, plcId: string): string {
    return `/rigs/${rigParam(rigId)}/plcs/${encodeURIComponent(plcId)}`;
}

function apiParams(req: HistoryRequest): Record<string, string> {
    return {
        tags: req.tags.map((t) => t.address).join(','),
        from_ms: String(Math.round(req.fromMs)),
        to_ms: String(Math.round(req.toMs)),
        step: req.step,
    };
}

export function historyUrl(req: HistoryRequest): string {
    return `${plcBase(req.rigId, req.plcId)}/history?${new URLSearchParams(apiParams(req))}`;
}

/** Stable key for a HistoryRequest so auto-load skips fetching when nothing changed. */
export function historyRequestKey(req: HistoryRequest): string {
    return JSON.stringify([
        req.rigId,
        req.plcId,
        req.tags.map((t) => t.address.trim().toLowerCase()),
        Math.round(req.fromMs),
        Math.round(req.toMs),
        req.step,
    ]);
}

/** Where the page reports a CSV it built (tag count and range only). */
export function historyExportedUrl(req: HistoryRequest): string {
    return `${plcBase(req.rigId, req.plcId)}/history/exported`;
}

/** Where the page reports a printed graph (tag count and range only). */
export function historyPrintedUrl(req: HistoryRequest): string {
    return `${plcBase(req.rigId, req.plcId)}/history/printed`;
}

export function historyExportedBody(req: HistoryRequest) {
    const p = apiParams(req);

    return {
        tags: p.tags,
        from_ms: Number(p.from_ms),
        to_ms: Number(p.to_ms),
        step: p.step,
    };
}

export async function fetchHistory(
    req: HistoryRequest,
    signal?: AbortSignal,
): Promise<HistoryResult> {
    const res = await fetch(historyUrl(req), {
        headers: { Accept: 'application/json' },
        signal,
    });
    if (!res.ok) {
        throw new Error(await responseError(res));
    }

    return (await res.json()) as HistoryResult;
}

/** Set by the PLC page when it opens History, so "Back" can return to it as it was. */
export const HISTORY_FROM_KEY = 'slic.history.from';

/** Opens the History page from a PLC page; Back on that page returns here with the ticks kept. */
export function openHistoryPage(
    rigId: string,
    plcId: string,
    tags: HistoryTag[],
    view: HistoryView,
    visit: (url: string) => void,
): void {
    try {
        window.sessionStorage.setItem(HISTORY_FROM_KEY, `${rigId}|${plcId}`);
    } catch {
        // Back then opens the PLC page fresh instead.
    }
    // Default range and interval; the page loads it straight away.
    visit(
        tagHistoryPageUrl(rigId, plcId, {
            tags: tags.map((t) => t.address).join(','),
            view,
        }),
    );
}

/** Last logged value per address in a result (null when none). */
export function lastValues(data: HistoryResult): Map<string, number | null> {
    const out = new Map<string, number | null>();
    data.series.forEach((s, i) => {
        const col = data.values[i] ?? [];
        let v: number | null = null;
        for (let k = col.length - 1; k >= 0; k--) {
            if (col[k] !== null && col[k] !== undefined) {
                v = col[k];
                break;
            }
        }
        out.set(s.address, v);
    });

    return out;
}

export function historyRangeText(
    fromMs: number,
    toMs: number,
    withMs = false,
): string {
    return withMs
        ? `${formatTime(fromMs, false, true)} to ${formatTime(toMs, false, true)}`
        : `${localDateTime(fromMs)} to ${localDateTime(toMs)}`;
}

/** "raw", "10 s", "5 min", "1 h". */
export function stepLabel(stepS: number | null | undefined): string {
    if (!stepS) {
        return 'raw';
    }
    if (stepS < 60) {
        return `${stepS} s`;
    }
    if (stepS < 3600) {
        return `${Math.round((stepS / 60) * 10) / 10} min`;
    }

    return `${Math.round((stepS / 3600) * 10) / 10} h`;
}

/** Bits come back as the max per bucket and only ever hold 0 or 1. */
export function isBitSeries(agg: string, values: (number | null)[]): boolean {
    if (agg !== 'max') {
        return false;
    }
    let any = false;
    for (const v of values) {
        if (v === null) {
            continue;
        }
        if (v !== 0 && v !== 1) {
            return false;
        }
        any = true;
    }

    return any;
}

/* ---------- Page address (bookmarkable state) ---------- */

export type HistoryPageQuery = {
    tags: string[];
    preset: HistoryPreset | null;
    fromMs: number | null;
    toMs: number | null;
    step: HistoryStep;
    view: HistoryView;
};

export function tagHistoryPageUrl(
    rigId: string,
    plcId: string,
    query: Record<string, string> = {},
): string {
    const q = new URLSearchParams(query).toString();

    return `${plcBase(rigId, plcId)}/tag-history${q ? `?${q}` : ''}`;
}

export function parseHistoryQuery(search: string): HistoryPageQuery {
    const q = new URLSearchParams(search);
    const tags = (q.get('tags') || '')
        .split(',')
        .map((t) => t.trim())
        .filter(Boolean)
        .slice(0, HISTORY_MAX_TAGS);
    const from = Number(q.get('from'));
    const to = Number(q.get('to'));
    const custom =
        q.has('from') &&
        q.has('to') &&
        Number.isFinite(from) &&
        Number.isFinite(to) &&
        to > from;
    const range = q.get('range');
    const step = q.get('step');

    return {
        tags,
        preset: custom
            ? null
            : (PRESETS.find((p) => p.value === range)?.value ?? '1h'),
        fromMs: custom ? from : null,
        toMs: custom ? to : null,
        step: STEP_OPTIONS.some((o) => o.value === step)
            ? (step as HistoryStep)
            : 'auto',
        view: q.get('view') === 'graph' ? 'graph' : 'table',
    };
}

export function historyQuery(state: HistoryPageQuery): Record<string, string> {
    const out: Record<string, string> = {};
    if (state.tags.length) {
        out.tags = state.tags.join(',');
    }
    if (state.preset) {
        if (state.preset !== '1h') {
            out.range = state.preset;
        }
    } else if (state.fromMs !== null && state.toMs !== null) {
        out.from = String(Math.round(state.fromMs));
        out.to = String(Math.round(state.toMs));
    }
    if (state.step !== 'auto') {
        out.step = state.step;
    }
    if (state.view !== 'table') {
        out.view = state.view;
    }

    return out;
}

/* ---------- Logged tags for "Add a logged tag" ---------- */

const loggedCache = new Map<string, Promise<LoggedTag[]>>();

/** Logged tags of a PLC, fetched once per page visit. */
export function loadLoggedTags(
    rigId: string,
    plcId: string,
): Promise<LoggedTag[]> {
    const url = `${plcBase(rigId, plcId)}/program-tags?live=1`;
    let pending = loggedCache.get(url);
    if (!pending) {
        pending = fetch(url, { headers: { Accept: 'application/json' } })
            .then(async (res) => {
                if (!res.ok) {
                    throw new Error(await responseError(res));
                }
                const body = (await res.json()) as {
                    tags?: {
                        name?: string;
                        address?: string;
                        logged?: boolean;
                        note?: string;
                        units?: string;
                    }[];
                };

                return (body.tags ?? [])
                    .filter((t) => t.logged && t.address)
                    .map((t) => ({
                        address: t.address!,
                        name: t.name || t.address!,
                        note: typeof t.note === 'string' ? t.note : '',
                        units: typeof t.units === 'string' ? t.units : '',
                    }));
            })
            .catch((e: unknown) => {
                loggedCache.delete(url);
                throw e;
            });
        loggedCache.set(url, pending);
    }

    return pending;
}

/* ---------- Table layout (the only thing a user can edit) ---------- */

export type ColumnFormat = {
    /** Decimals shown for numbers; undefined = as logged. */
    decimals?: number;
    /** How bit columns read. */
    bits?: '01' | 'onoff';
};

export type HistoryLayout = {
    order: string[];
    hidden: string[];
    formats: Record<string, ColumnFormat>;
};

export const EMPTY_LAYOUT: HistoryLayout = {
    order: [],
    hidden: [],
    formats: {},
};

function layoutKey(plcId: string): string {
    return `slic.history.layout.${plcId}`;
}

export function loadLayout(plcId: string): HistoryLayout {
    try {
        const raw = window.localStorage.getItem(layoutKey(plcId));
        if (!raw) {
            return EMPTY_LAYOUT;
        }
        const parsed = JSON.parse(raw) as Partial<HistoryLayout>;

        return {
            order: Array.isArray(parsed.order)
                ? parsed.order.filter((a) => typeof a === 'string')
                : [],
            hidden: Array.isArray(parsed.hidden)
                ? parsed.hidden.filter((a) => typeof a === 'string')
                : [],
            formats:
                parsed.formats && typeof parsed.formats === 'object'
                    ? parsed.formats
                    : {},
        };
    } catch {
        return EMPTY_LAYOUT;
    }
}

export function saveLayout(plcId: string, layout: HistoryLayout): void {
    try {
        if (
            !layout.order.length &&
            !layout.hidden.length &&
            !Object.keys(layout.formats).length
        ) {
            window.localStorage.removeItem(layoutKey(plcId));
        } else {
            window.localStorage.setItem(
                layoutKey(plcId),
                JSON.stringify(layout),
            );
        }
    } catch {
        // Private mode or storage full: the layout just is not remembered.
    }
}

/** A column of the loaded result, placed and formatted by the layout. */
export type HistoryColumn = {
    /** Index into result.series / result.values. */
    index: number;
    address: string;
    name: string;
    bit: boolean;
    hidden: boolean;
    format: ColumnFormat;
};

/** Columns for the tags still picked, in layout order (unknown ones at the end). */
export function layoutColumns(
    data: HistoryResult,
    tags: ReadonlySet<string>,
    layout: HistoryLayout,
): HistoryColumn[] {
    const rank = new Map(layout.order.map((a, i) => [a, i]));
    const hidden = new Set(layout.hidden);
    const cols = data.series
        .map((s, index) => ({
            index,
            address: s.address,
            name: s.name,
            bit: isBitSeries(s.agg, data.values[index] ?? []),
            hidden: hidden.has(s.address),
            format: layout.formats[s.address] ?? {},
        }))
        .filter((c) => tags.has(c.address));
    const at = (c: HistoryColumn) =>
        rank.get(c.address) ?? layout.order.length + c.index;

    return cols.sort((a, b) => at(a) - at(b));
}

/** True when the API sent logged values as they are (the Raw interval). */
export function isRawResult(data: HistoryResult): boolean {
    return !data.step_s;
}

/** A table cell; `exact` (Raw) shows numbers exactly as the API sent them. */
export function formatCell(
    value: number | null | undefined,
    col: HistoryColumn,
    exact = false,
): string {
    if (value === null || value === undefined) {
        return '';
    }
    if (col.bit) {
        return col.format.bits === 'onoff'
            ? value
                ? 'ON'
                : 'OFF'
            : String(value);
    }
    if (exact) {
        return String(value);
    }
    if (col.format.decimals !== undefined) {
        return value.toFixed(col.format.decimals);
    }

    return String(Math.round(value * 1e6) / 1e6);
}

/* ---------- Times ---------- */

const p2 = (n: number) => String(n).padStart(2, '0');
const p3 = (n: number) => String(n).padStart(3, '0');

/** "2026-12-18 14:05:09" (or with ".SSS" when `withMs` is true) in local time or UTC. */
export function formatTime(ms: number, utc: boolean, withMs = false): string {
    const d = new Date(ms);
    const base = utc
        ? `${d.getUTCFullYear()}-${p2(d.getUTCMonth() + 1)}-${p2(d.getUTCDate())} ${p2(d.getUTCHours())}:${p2(d.getUTCMinutes())}:${p2(d.getUTCSeconds())}`
        : `${d.getFullYear()}-${p2(d.getMonth() + 1)}-${p2(d.getDate())} ${p2(d.getHours())}:${p2(d.getMinutes())}:${p2(d.getSeconds())}`;

    return withMs
        ? `${base}.${p3(utc ? d.getUTCMilliseconds() : d.getMilliseconds())}`
        : base;
}

/** "2026-12-18T14:05:09-06:00", as the API's CSV writes local time. */
export function isoLocal(ms: number): string {
    const d = new Date(ms);
    const off = -d.getTimezoneOffset();
    const sign = off >= 0 ? '+' : '-';
    const abs = Math.abs(off);

    return `${formatTime(ms, false).replace(' ', 'T')}${sign}${p2(Math.floor(abs / 60))}:${p2(abs % 60)}`;
}

/** "2026-12-18T20:05:09+00:00", as the API's CSV writes UTC. */
export function isoUtc(ms: number): string {
    return `${formatTime(ms, true).replace(' ', 'T')}+00:00`;
}

/* ---------- CSV (built from what the table shows) ---------- */

/** Quotes when needed; text that a spreadsheet would run as a formula gets a leading '. */
export function csvField(value: string, text: boolean): string {
    let v = value;
    if (text && /^[=+\-@]/.test(v)) {
        v = `'${v}`;
    }

    return /[",\r\n]/.test(v) || /^\s|\s$/.test(v)
        ? `"${v.replace(/"/g, '""')}"`
        : v;
}

export type PinnedRow = {
    ms: number;
    /** Value per address at or before the time; null = none in the look-back window. */
    values: Map<string, number | null> | null;
};

function plainNumber(v: number | null | undefined): string {
    return v === null || v === undefined || !Number.isFinite(v)
        ? ''
        : String(v);
}

/**
 * The visible columns in their order, with plain numbers (bits as 0/1). Pinned rows,
 * when there are any, come first and a "row" column labels each line.
 */
export function buildHistoryCsv(
    data: HistoryResult,
    columns: HistoryColumn[],
    pins: PinnedRow[],
    sort: TimeSort = 'asc',
): string {
    const visible = columns.filter((c) => !c.hidden);
    const withPins = pins.length > 0;
    const lines: string[] = [];
    lines.push(
        [
            ...(withPins ? ['row'] : []),
            'time',
            'time_utc',
            ...visible.map((c) =>
                csvField(c.name ? `${c.address} (${c.name})` : c.address, true),
            ),
        ].join(','),
    );
    for (const pin of pins) {
        lines.push(
            [
                'pinned',
                isoLocal(pin.ms),
                isoUtc(pin.ms),
                ...visible.map((c) => plainNumber(pin.values?.get(c.address))),
            ].join(','),
        );
    }
    for (const i of sortedRowIndices(data.times, sort)) {
        const t = data.times[i];
        lines.push(
            [
                ...(withPins ? ['range'] : []),
                isoLocal(t),
                isoUtc(t),
                ...visible.map((c) => plainNumber(data.values[c.index]?.[i])),
            ].join(','),
        );
    }

    return `${lines.join('\r\n')}\r\n`;
}
