import {
    ArrowDown,
    ArrowUp,
    ChevronLeft,
    ChevronRight,
    Clock,
    Columns3,
    GripVertical,
    MoreHorizontal,
    Plus,
    RotateCcw,
    X,
} from 'lucide-react';
import { type DragEvent, useEffect, useMemo, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import {
    DropdownMenu,
    DropdownMenuCheckboxItem,
    DropdownMenuContent,
    DropdownMenuItem,
    DropdownMenuLabel,
    DropdownMenuRadioGroup,
    DropdownMenuRadioItem,
    DropdownMenuSeparator,
    DropdownMenuSub,
    DropdownMenuSubContent,
    DropdownMenuSubTrigger,
    DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { Spinner } from '@/components/ui/spinner';
import {
    type ColumnFormat,
    formatCell,
    formatTime,
    isRawResult,
    HISTORY_MAX_PINS,
    type HistoryColumn,
    type HistoryResult,
    sortedRowIndices,
    type TimeSort,
} from '@/lib/tag-history';
import { cn } from '@/lib/utils';

const ROW_H = 26;
const OVERSCAN = 12;
const TIME_W = 168;
/** Raw shows milliseconds: YYYY-MM-DD HH:mm:ss.SSS. */
const RAW_TIME_W = 196;
const COL_W = 156;
/** Raw shows every digit, e.g. -1.8970000743865967e-10. */
const RAW_COL_W = 196;

export type PinState = {
    id: number;
    ms: number;
    gen: number;
    status: 'queued' | 'loading' | 'done' | 'error';
    values: Map<string, number | null> | null;
    error?: string;
};

/** "2026-12-18T14:05:09" for a datetime-local input with seconds. */
function toInputSeconds(ms: number): string {
    return formatTime(ms, false).replace(' ', 'T');
}

function headerTitle(c: HistoryColumn, note: string): string {
    const head = `${c.name || c.address} (${c.address})`;

    return note ? `${head}\n${note}` : head;
}

/**
 * Spreadsheet-style, read-only grid of logged values. Only the layout can be
 * changed: column order, hidden columns, number formats and pinned times.
 * Rows are virtualised, so only the ones on screen are in the page.
 */
export function HistoryTable({
    data,
    columns,
    noteFor,
    pins,
    utc,
    timeSort,
    onUtcChange,
    onTimeSortChange,
    onMove,
    onDropOn,
    onRemove,
    onToggleHidden,
    onFormat,
    onResetLayout,
    onAddTag,
    onAddPin,
    onRemovePin,
}: {
    data: HistoryResult;
    /** Every column of the loaded tags, hidden ones included, in layout order. */
    columns: HistoryColumn[];
    /** The tag's portal note (plain text, shown as the header tooltip), or "". */
    noteFor?: (address: string) => string;
    pins: PinState[];
    utc: boolean;
    timeSort: TimeSort;
    onUtcChange: (utc: boolean) => void;
    onTimeSortChange: () => void;
    onMove: (address: string, dir: -1 | 1) => void;
    onDropOn: (address: string, target: string) => void;
    onRemove: (address: string) => void;
    onToggleHidden: (address: string) => void;
    onFormat: (address: string, format: ColumnFormat) => void;
    onResetLayout: () => void;
    onAddTag: () => void;
    onAddPin: (ms: number) => void;
    onRemovePin: (id: number) => void;
}) {
    const exact = isRawResult(data);
    const timeW = exact ? RAW_TIME_W : TIME_W;
    const colW = exact ? RAW_COL_W : COL_W;
    const scrollRef = useRef<HTMLDivElement>(null);
    const frame = useRef<number | null>(null);
    const [scrollTop, setScrollTop] = useState(0);
    const [viewH, setViewH] = useState(600);
    const [dragging, setDragging] = useState<string | null>(null);
    const [pinOpen, setPinOpen] = useState(false);
    const [pinText, setPinText] = useState('');

    useEffect(() => {
        const el = scrollRef.current;
        if (!el) {
            return;
        }
        const observer = new ResizeObserver(() => setViewH(el.clientHeight));
        observer.observe(el);

        return () => {
            observer.disconnect();
            if (frame.current !== null) {
                cancelAnimationFrame(frame.current);
            }
        };
    }, []);

    const visible = columns.filter((c) => !c.hidden);
    const order = useMemo(
        () => sortedRowIndices(data.times, timeSort),
        [data.times, timeSort],
    );
    const n = order.length;
    const start = Math.max(0, Math.floor(scrollTop / ROW_H) - OVERSCAN);
    const end = Math.min(n, Math.ceil((scrollTop + viewH) / ROW_H) + OVERSCAN);
    const rows: number[] = [];
    for (let i = start; i < end; i++) {
        rows.push(order[i]);
    }
    const pinMs = pinText ? new Date(pinText).getTime() : NaN;
    const pinsFull = pins.length >= HISTORY_MAX_PINS;

    const onScroll = () => {
        if (frame.current !== null) {
            return;
        }
        frame.current = requestAnimationFrame(() => {
            frame.current = null;
            setScrollTop(scrollRef.current?.scrollTop ?? 0);
        });
    };

    const drop = (e: DragEvent, target: string) => {
        e.preventDefault();
        const from = e.dataTransfer.getData('text/plain') || dragging;
        setDragging(null);
        if (from && from !== target) {
            onDropOn(from, target);
        }
    };

    const addPin = () => {
        if (Number.isFinite(pinMs)) {
            onAddPin(pinMs);
            setPinOpen(false);
        }
    };

    return (
        <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
                <p className="mr-auto text-xs text-muted-foreground">
                    Values are read-only history from battleship.
                </p>
                <div
                    role="group"
                    aria-label="Time column"
                    className="inline-flex h-8 overflow-hidden rounded-md border text-xs"
                >
                    {(
                        [
                            [false, 'Local'],
                            [true, 'UTC'],
                        ] as const
                    ).map(([value, label]) => (
                        <button
                            key={label}
                            type="button"
                            aria-pressed={utc === value}
                            onClick={() => onUtcChange(value)}
                            className={cn(
                                'px-2.5 font-medium transition-colors',
                                utc === value
                                    ? 'bg-primary text-primary-foreground'
                                    : 'hover:bg-muted',
                            )}
                        >
                            {label}
                        </button>
                    ))}
                </div>
                <DropdownMenu modal={false}>
                    <DropdownMenuTrigger asChild>
                        <Button type="button" size="sm" variant="outline">
                            <Columns3 />
                            Columns
                        </Button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end" className="max-w-72">
                        <DropdownMenuLabel>Show columns</DropdownMenuLabel>
                        {columns.map((c) => (
                            <DropdownMenuCheckboxItem
                                key={c.address}
                                checked={!c.hidden}
                                onSelect={(e) => e.preventDefault()}
                                onCheckedChange={() =>
                                    onToggleHidden(c.address)
                                }
                            >
                                <span className="truncate">
                                    {c.name || c.address}
                                </span>
                                <span className="ml-auto pl-2 font-mono text-xs text-muted-foreground">
                                    {c.address}
                                </span>
                            </DropdownMenuCheckboxItem>
                        ))}
                    </DropdownMenuContent>
                </DropdownMenu>
                <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    onClick={onAddTag}
                >
                    <Plus />
                    Add tag
                </Button>
                <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={pinsFull}
                    title={
                        pinsFull
                            ? `At most ${HISTORY_MAX_PINS} pinned times`
                            : 'Pin the values at an exact date and time'
                    }
                    onClick={() => {
                        setPinText(
                            toInputSeconds(
                                data.times[data.times.length - 1] ?? data.to_ms,
                            ),
                        );
                        setPinOpen((o) => !o);
                    }}
                >
                    <Clock />
                    Add time…
                </Button>
                <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    onClick={onResetLayout}
                >
                    <RotateCcw />
                    Reset layout
                </Button>
            </div>
            {pinOpen && (
                <div className="flex flex-wrap items-center gap-2 rounded-md border bg-muted/40 px-2 py-1.5 text-xs">
                    <label className="flex items-center gap-2">
                        Pinned time (local)
                        <input
                            type="datetime-local"
                            step={1}
                            value={pinText}
                            onChange={(e) => setPinText(e.target.value)}
                            onKeyDown={(e) => e.key === 'Enter' && addPin()}
                            className="h-7 rounded-md border bg-background px-2 text-sm"
                        />
                    </label>
                    <Button
                        type="button"
                        size="sm"
                        className="h-7"
                        disabled={!Number.isFinite(pinMs)}
                        onClick={addPin}
                    >
                        Add
                    </Button>
                    <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        className="h-7"
                        onClick={() => setPinOpen(false)}
                    >
                        Cancel
                    </Button>
                    <span className="text-muted-foreground">
                        Shows each tag's last logged value in the 5 minutes up
                        to that time.
                    </span>
                </div>
            )}

            <div
                ref={scrollRef}
                onScroll={onScroll}
                // A fixed height is what keeps the rows virtual; without it every row renders.
                style={{ height: 'max(20rem, calc(100dvh - 21rem))' }}
                className="overflow-auto rounded-md border"
            >
                <table
                    className="border-separate border-spacing-0 text-xs"
                    style={{
                        tableLayout: 'fixed',
                        width: timeW + visible.length * colW,
                    }}
                >
                    <colgroup>
                        <col style={{ width: timeW }} />
                        {visible.map((c) => (
                            <col key={c.address} style={{ width: colW }} />
                        ))}
                    </colgroup>
                    <thead className="sticky top-0 z-20">
                        <tr>
                            <th
                                aria-sort={
                                    timeSort === 'asc'
                                        ? 'ascending'
                                        : 'descending'
                                }
                                className="sticky left-0 z-30 border-r border-b bg-muted px-2 py-1.5 text-left align-bottom font-medium"
                            >
                                <button
                                    type="button"
                                    onClick={onTimeSortChange}
                                    title={
                                        timeSort === 'asc'
                                            ? 'Oldest first — click to show newest first'
                                            : 'Newest first — click to show oldest first'
                                    }
                                    className="inline-flex items-center gap-1 rounded hover:text-foreground focus-visible:outline-2 focus-visible:outline-ring"
                                >
                                    <span>Time ({utc ? 'UTC' : 'local'})</span>
                                    {timeSort === 'asc' ? (
                                        <ArrowUp
                                            className="size-3.5 shrink-0"
                                            aria-hidden="true"
                                        />
                                    ) : (
                                        <ArrowDown
                                            className="size-3.5 shrink-0"
                                            aria-hidden="true"
                                        />
                                    )}
                                </button>
                            </th>
                            {visible.map((c, vi) => (
                                <th
                                    key={c.address}
                                    draggable
                                    onDragStart={(e) => {
                                        e.dataTransfer.setData(
                                            'text/plain',
                                            c.address,
                                        );
                                        e.dataTransfer.effectAllowed = 'move';
                                        setDragging(c.address);
                                    }}
                                    onDragEnd={() => setDragging(null)}
                                    onDragOver={(e) => {
                                        e.preventDefault();
                                        e.dataTransfer.dropEffect = 'move';
                                    }}
                                    onDrop={(e) => drop(e, c.address)}
                                    title={headerTitle(
                                        c,
                                        noteFor?.(c.address) ?? '',
                                    )}
                                    className={cn(
                                        'border-r border-b bg-muted px-1.5 py-1 text-left align-bottom font-normal',
                                        dragging === c.address && 'opacity-50',
                                    )}
                                >
                                    <div className="flex items-start gap-1">
                                        <GripVertical className="mt-0.5 size-3 shrink-0 cursor-grab text-muted-foreground" />
                                        <span className="min-w-0 flex-1 truncate font-medium">
                                            {c.name || c.address}
                                        </span>
                                    </div>
                                    <div className="mt-0.5 flex items-center gap-0.5">
                                        <span className="min-w-0 flex-1 truncate font-mono text-[10px] text-muted-foreground">
                                            {c.address}
                                        </span>
                                        <button
                                            type="button"
                                            aria-label={`Move ${c.address} left`}
                                            title="Move left"
                                            disabled={vi === 0}
                                            onClick={() =>
                                                onMove(c.address, -1)
                                            }
                                            className="rounded p-0.5 hover:bg-background disabled:opacity-30"
                                        >
                                            <ChevronLeft className="size-3" />
                                        </button>
                                        <button
                                            type="button"
                                            aria-label={`Move ${c.address} right`}
                                            title="Move right"
                                            disabled={vi === visible.length - 1}
                                            onClick={() => onMove(c.address, 1)}
                                            className="rounded p-0.5 hover:bg-background disabled:opacity-30"
                                        >
                                            <ChevronRight className="size-3" />
                                        </button>
                                        <ColumnMenu
                                            column={c}
                                            onFormat={onFormat}
                                            onHide={() =>
                                                onToggleHidden(c.address)
                                            }
                                        />
                                        <button
                                            type="button"
                                            aria-label={`Remove ${c.address}`}
                                            title="Remove column"
                                            onClick={() => onRemove(c.address)}
                                            className="rounded p-0.5 hover:bg-background"
                                        >
                                            <X className="size-3" />
                                        </button>
                                    </div>
                                </th>
                            ))}
                        </tr>
                        {pins.map((pin) => {
                            const when = formatTime(pin.ms, utc, exact);

                            return (
                                <tr
                                    key={pin.id}
                                    className="bg-amber-50 dark:bg-amber-950"
                                >
                                    <th
                                        className="sticky left-0 z-30 border-r border-b bg-amber-50 px-2 py-1 text-left align-top font-normal dark:bg-amber-950"
                                        title={`value at or before ${when}`}
                                    >
                                        <div className="flex items-center gap-1">
                                            <span className="font-semibold">
                                                Pinned
                                            </span>
                                            {pin.status === 'loading' ||
                                            pin.status === 'queued' ? (
                                                <Spinner className="size-3" />
                                            ) : null}
                                            <button
                                                type="button"
                                                aria-label={`Remove pinned time ${when}`}
                                                title="Remove pinned time"
                                                onClick={() =>
                                                    onRemovePin(pin.id)
                                                }
                                                className="ml-auto rounded p-0.5 hover:bg-background"
                                            >
                                                <X className="size-3" />
                                            </button>
                                        </div>
                                        <div className="font-mono tabular-nums">
                                            {when}
                                        </div>
                                        <div className="text-[10px] text-muted-foreground">
                                            {pin.status === 'error'
                                                ? pin.error
                                                : `value at or before ${when}`}
                                        </div>
                                    </th>
                                    {visible.map((c) => (
                                        <td
                                            key={c.address}
                                            className="border-r border-b px-2 py-1 text-right align-top font-mono tabular-nums"
                                        >
                                            {formatCell(
                                                pin.values?.get(c.address),
                                                c,
                                                exact,
                                            )}
                                        </td>
                                    ))}
                                </tr>
                            );
                        })}
                    </thead>
                    <tbody>
                        {start > 0 && (
                            <tr aria-hidden style={{ height: start * ROW_H }}>
                                <td colSpan={visible.length + 1} />
                            </tr>
                        )}
                        {rows.map((i) => (
                            <tr key={i} style={{ height: ROW_H }}>
                                <td className="sticky left-0 z-10 border-r border-b bg-background px-2 font-mono whitespace-nowrap tabular-nums">
                                    {formatTime(data.times[i], utc, exact)}
                                </td>
                                {visible.map((c) => (
                                    <td
                                        key={c.address}
                                        className="truncate border-r border-b px-2 text-right font-mono tabular-nums"
                                    >
                                        {formatCell(
                                            data.values[c.index]?.[i],
                                            c,
                                            exact,
                                        )}
                                    </td>
                                ))}
                            </tr>
                        ))}
                        {end < n && (
                            <tr
                                aria-hidden
                                style={{ height: (n - end) * ROW_H }}
                            >
                                <td colSpan={visible.length + 1} />
                            </tr>
                        )}
                    </tbody>
                </table>
            </div>
            <p className="text-right text-xs text-muted-foreground tabular-nums">
                {n.toLocaleString()} rows · {visible.length} of {columns.length}{' '}
                columns shown
            </p>
        </div>
    );
}

function ColumnMenu({
    column,
    onFormat,
    onHide,
}: {
    column: HistoryColumn;
    onFormat: (address: string, format: ColumnFormat) => void;
    onHide: () => void;
}) {
    const decimals =
        column.format.decimals === undefined
            ? 'auto'
            : String(column.format.decimals);

    return (
        <DropdownMenu modal={false}>
            <DropdownMenuTrigger asChild>
                <button
                    type="button"
                    aria-label={`Format ${column.address}`}
                    title="Format and more"
                    className="rounded p-0.5 hover:bg-background"
                >
                    <MoreHorizontal className="size-3" />
                </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
                <DropdownMenuLabel className="max-w-56 truncate">
                    {column.name || column.address}
                </DropdownMenuLabel>
                {column.bit ? (
                    <DropdownMenuRadioGroup
                        value={column.format.bits ?? '01'}
                        onValueChange={(v) =>
                            onFormat(column.address, {
                                ...column.format,
                                bits: v as '01' | 'onoff',
                            })
                        }
                    >
                        <DropdownMenuRadioItem value="01">
                            Show as 0/1
                        </DropdownMenuRadioItem>
                        <DropdownMenuRadioItem value="onoff">
                            Show as OFF/ON
                        </DropdownMenuRadioItem>
                    </DropdownMenuRadioGroup>
                ) : (
                    <DropdownMenuSub>
                        <DropdownMenuSubTrigger>
                            Decimals
                        </DropdownMenuSubTrigger>
                        <DropdownMenuSubContent>
                            <DropdownMenuRadioGroup
                                value={decimals}
                                onValueChange={(v) =>
                                    onFormat(column.address, {
                                        ...column.format,
                                        decimals:
                                            v === 'auto'
                                                ? undefined
                                                : Number(v),
                                    })
                                }
                            >
                                <DropdownMenuRadioItem value="auto">
                                    As logged
                                </DropdownMenuRadioItem>
                                {[0, 1, 2, 3, 4, 5, 6].map((d) => (
                                    <DropdownMenuRadioItem
                                        key={d}
                                        value={String(d)}
                                    >
                                        {d}
                                    </DropdownMenuRadioItem>
                                ))}
                            </DropdownMenuRadioGroup>
                        </DropdownMenuSubContent>
                    </DropdownMenuSub>
                )}
                <DropdownMenuSeparator />
                <DropdownMenuItem onSelect={onHide}>
                    Hide column
                </DropdownMenuItem>
            </DropdownMenuContent>
        </DropdownMenu>
    );
}
