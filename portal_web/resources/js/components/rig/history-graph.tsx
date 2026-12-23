import { ZoomOut } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import uPlot from 'uplot';
import 'uplot/dist/uPlot.min.css';
import { Button } from '@/components/ui/button';
import { useAppearance } from '@/hooks/use-appearance';
import {
    type HistoryResult,
    isBitSeries,
    seriesBand,
    seriesRangeDecimals,
    type YTicks,
    yTickLabels,
} from '@/lib/tag-history';

const COLORS = [
    '#2563eb',
    '#dc2626',
    '#16a34a',
    '#d97706',
    '#7c3aed',
    '#0891b2',
    '#db2777',
    '#65a30d',
    '#ea580c',
    '#4f46e5',
    '#0d9488',
    '#9333ea',
];
const DARK_TOKENS = [
    '--graph-1',
    '--graph-2',
    '--graph-3',
    '--graph-4',
    '--graph-5',
    '--graph-6',
];

/** Series colours and grid colour for the current theme (dark reads the theme tokens). */
function graphColors(dark: boolean): { series: string[]; grid: string } {
    if (!dark) {
        return { series: COLORS, grid: 'rgba(128,128,128,0.18)' };
    }
    const css = getComputedStyle(document.documentElement);
    const read = (name: string) => css.getPropertyValue(name).trim();
    const series = DARK_TOKENS.map(read).filter(Boolean);

    return {
        series: series.length ? series : COLORS,
        grid: read('--graph-grid') || 'rgba(128,128,128,0.18)',
    };
}

/** Plot-area height for a bit strip (excludes the bottom time axis so the last strip never squashes). */
const BIT_PLOT_HEIGHT = 64;
const X_AXIS_HEIGHT = 50;
const X_AXIS_COMPACT = 6;
const BIT_Y_RANGE: uPlot.Range.MinMax = [-0.2, 1.2];
const MIN_NUMBER_HEIGHT = 110;
const MAX_NUMBER_HEIGHT = 260;
const MIN_Y_AXIS_SIZE = 72;
/** Room on the right so the last point and its dot are not cut off at the edge. */
const PLOT_PADDING: uPlot.Padding = [8, 16, 0, 0];
/** An invisible max or min series; only the band between the two is drawn. */
function bandEdge(): uPlot.Series {
    return {
        stroke: 'transparent',
        width: 0,
        spanGaps: false,
        points: { show: false, stroke: 'transparent', fill: 'transparent' },
    };
}

/**
 * One left-axis width for every strip (so the time axes stay lined up), wide enough
 * for the longest label any number series can get, minus sign and separators included.
 */
function yAxisSize(columns: (number | null)[][][], bits: boolean[]): number {
    let longest = 3; // "OFF"
    columns.forEach((cols, i) => {
        if (bits[i]) {
            return;
        }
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
        if (min === Infinity) {
            return;
        }
        // Axis ticks can step a little past the data, and flat series are padded.
        const d = seriesRangeDecimals(cols);
        const pad = Math.max(
            d > 0 ? 10 ** -d : 1,
            (max - min) * 0.1,
            Math.abs(max) * 0.05,
        );
        for (const edge of [min - pad, max + pad]) {
            const text =
                d > 0
                    ? edge.toLocaleString(undefined, {
                          minimumFractionDigits: d,
                          maximumFractionDigits: d,
                      })
                    : Math.round(edge).toLocaleString();
            longest = Math.max(longest, text.length + 2);
        }
    });

    return Math.max(MIN_Y_AXIS_SIZE, Math.ceil(longest * 7.5 + 22));
}

function dataRange(cols: (number | null)[][]): {
    min: number | null;
    max: number | null;
} {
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

    return min === Infinity ? { min: null, max: null } : { min, max };
}

const lastTickLog = new Map<string, string>();

/** Console trace of each number axis's ticks (only when they change). */
function logYTicks(
    name: string,
    splits: number[],
    range: { min: number | null; max: number | null },
    ticks: YTicks,
): void {
    const key = JSON.stringify([splits, ticks.labels]);
    if (lastTickLog.get(name) === key) {
        return;
    }
    lastTickLog.set(name, key);
    console.info('[history y-axis]', name, {
        splits,
        dataMin: range.min,
        dataMax: range.max,
        mode: ticks.mode,
        decimals: ticks.decimals,
        labels: ticks.labels,
    });
}

/** Pad flat number series (min === max) by ±max(1, 5% of |value|) so the line sits in the middle. */
function numberYRange(_u: uPlot, min: number, max: number): uPlot.Range.MinMax {
    if (
        min == null ||
        max == null ||
        !Number.isFinite(min) ||
        !Number.isFinite(max)
    ) {
        return [min, max];
    }
    if (min === max) {
        const pad = Math.max(1, Math.abs(min) * 0.05);

        return [min - pad, max + pad];
    }

    return [min, max];
}

function changePoints(
    changed: (boolean | number | null)[] | undefined,
    color: string,
    size = 5,
): uPlot.Series.Points {
    if (!changed) {
        return { show: false };
    }
    const idxs: number[] = [];
    for (let k = 0; k < changed.length; k++) {
        if (changed[k]) {
            idxs.push(k);
        }
    }

    return {
        show: true,
        size,
        fill: color,
        stroke: color,
        filter: () => idxs,
    };
}

function formatValue(
    v: number | null | undefined,
    bit: boolean,
    minDecimals = 0,
): string {
    if (v === null || v === undefined) {
        return '—';
    }
    if (bit) {
        return v ? 'ON' : 'OFF';
    }
    if (minDecimals > 3) {
        const clean = Math.abs(v) < 1e-12 ? 0 : v;

        return clean.toFixed(minDecimals);
    }

    return String(Math.round(v * 1000) / 1000);
}

function hoverTime(ms: number): string {
    return new Date(ms).toLocaleString(undefined, {
        dateStyle: 'medium',
        timeStyle: 'medium',
    });
}

/** Number panels share what is left of the window after the bit panels and the page header. */
function numberHeight(bitCount: number, numberCount: number): number {
    if (numberCount === 0) {
        return MIN_NUMBER_HEIGHT;
    }
    const free =
        window.innerHeight -
        330 -
        X_AXIS_HEIGHT -
        bitCount * (BIT_PLOT_HEIGHT + X_AXIS_COMPACT + 24) -
        numberCount * 24;

    return Math.max(
        MIN_NUMBER_HEIGHT,
        Math.min(MAX_NUMBER_HEIGHT, Math.floor(free / numberCount)),
    );
}

/**
 * One stacked panel per series on a shared, local-time axis. Bits draw as steps,
 * numbers as lines over a shaded min–max band, nulls as gaps. Hover shows a cursor
 * and every value; drag zooms.
 */
export function HistoryGraph({
    data,
    onZoomChange,
}: {
    data: HistoryResult;
    /** The zoomed time range, or null when the whole range is shown. */
    onZoomChange?: (range: { min: number; max: number } | null) => void;
}) {
    const zoomChange = useRef(onZoomChange);
    useEffect(() => {
        zoomChange.current = onZoomChange;
    });
    const panelRefs = useRef<(HTMLDivElement | null)[]>([]);
    const plotsRef = useRef<uPlot[]>([]);
    const [hoverIdx, setHoverIdx] = useState<number | null>(null);
    const [zoomed, setZoomed] = useState(false);
    const dark = useAppearance().resolvedAppearance === 'dark';
    const palette = useMemo(() => graphColors(dark), [dark]);

    const bits = useMemo(
        () =>
            data.series.map((s, i) => isBitSeries(s.agg, data.values[i] ?? [])),
        [data],
    );
    const bands = useMemo(
        () => data.series.map((_s, i) => (bits[i] ? null : seriesBand(data, i))),
        [data, bits],
    );
    const seriesDecimals = useMemo(
        () =>
            data.series.map((_s, i) => {
                if (bits[i]) {
                    return 0;
                }
                const vals = data.values[i] ?? [];
                const band = bands[i];

                return seriesRangeDecimals(
                    band ? [vals, band.mins, band.maxs] : [vals],
                );
            }),
        [data, bits, bands],
    );

    useEffect(() => {
        if (!data.times.length || !data.series.length) {
            return;
        }
        const syncKey = `history-${Math.random().toString(36).slice(2)}`;
        const first = data.times[0];
        const last = data.times[data.times.length - 1];
        const plots: uPlot[] = [];
        let syncing = false;
        const textColor =
            getComputedStyle(panelRefs.current[0] ?? document.body).color ||
            '#888';
        const grid = { stroke: palette.grid, width: 1 };
        const lastPanel = data.series.length - 1;
        const bitCount = bits.filter(Boolean).length;
        const numHeight = numberHeight(bitCount, bits.length - bitCount);
        const columns = data.series.map((_s, i) => {
            const band = bands[i];
            const vals = data.values[i] ?? [];

            return band ? [vals, band.mins, band.maxs] : [vals];
        });
        const yAxis = yAxisSize(columns, bits);
        const dataRanges = columns.map(dataRange);

        data.series.forEach((series, i) => {
            const el = panelRefs.current[i];
            if (!el) {
                return;
            }
            const bit = bits[i];
            const color = palette.series[i % palette.series.length];
            const isLast = i === lastPanel;
            const xAxisHeight = isLast ? X_AXIS_HEIGHT : X_AXIS_COMPACT;
            const band = bands[i];
            // The band's edges come first so its fill is drawn behind the line.
            const valueIdx = band ? 3 : 1;
            const opts: uPlot.Options = {
                width: Math.max(200, el.clientWidth),
                height: (bit ? BIT_PLOT_HEIGHT : numHeight) + xAxisHeight,
                ms: 1,
                padding: PLOT_PADDING,
                legend: { show: false },
                cursor: {
                    sync: { key: syncKey, setSeries: false },
                    drag: { x: true, y: false, setScale: true },
                    points: { size: (_u, si) => (si === valueIdx ? 6 : 0) },
                },
                ...(band
                    ? { bands: [{ series: [1, 2], fill: `${color}33` }] }
                    : {}),
                scales: {
                    x: { time: true },
                    y: bit
                        ? { auto: false, range: BIT_Y_RANGE }
                        : { auto: true, range: numberYRange },
                },
                axes: [
                    isLast
                        ? {
                              stroke: textColor,
                              grid,
                              ticks: grid,
                              size: X_AXIS_HEIGHT,
                          }
                        : {
                              stroke: textColor,
                              grid,
                              ticks: { show: false },
                              values: (_u, splits) => splits.map(() => ''),
                              size: X_AXIS_COMPACT,
                          },
                    {
                        stroke: textColor,
                        grid,
                        ticks: grid,
                        size: yAxis,
                        ...(bit
                            ? {
                                  splits: () => [0, 1],
                                  values: (_u: uPlot, splits: number[]) =>
                                      splits.map((v) =>
                                          v === 1 ? 'ON' : v === 0 ? 'OFF' : '',
                                      ),
                              }
                            : {
                                  values: (
                                      _u: uPlot,
                                      splits: number[],
                                      _axisIdx: number,
                                      _space: number,
                                      incr: number,
                                  ) => {
                                      const ticks = yTickLabels(splits, incr);
                                      logYTicks(
                                          series.name || series.address,
                                          splits,
                                          dataRanges[i],
                                          ticks,
                                      );

                                      return ticks.labels;
                                  },
                              }),
                    },
                ],
                series: [
                    {},
                    ...(band ? [bandEdge(), bandEdge()] : []),
                    {
                        label: series.name || series.address,
                        stroke: color,
                        width: 1.5,
                        spanGaps: false,
                        // Bits hold until the next point; numbers join logged points with
                        // straight lines (no spline, which would overshoot).
                        ...(bit
                            ? {
                                  paths: uPlot.paths.stepped!({ align: 1 }),
                                  fill: `${color}22`,
                              }
                            : {}),
                        points: changePoints(data.changed?.[i], color),
                    },
                ],
                hooks: {
                    setCursor: [(u) => setHoverIdx(u.cursor.idx ?? null)],
                    setScale: [
                        (u, key) => {
                            if (key !== 'x' || syncing) {
                                return;
                            }
                            const { min, max } = u.scales.x;
                            if (min == null || max == null) {
                                return;
                            }
                            syncing = true;
                            for (const other of plots) {
                                if (other !== u) {
                                    other.setScale('x', { min, max });
                                }
                            }
                            syncing = false;
                            const isZoomed = min > first || max < last;
                            setZoomed(isZoomed);
                            zoomChange.current?.(
                                isZoomed ? { min, max } : null,
                            );
                        },
                    ],
                },
            };
            plots.push(
                new uPlot(
                    opts,
                    (band
                        ? [
                              data.times,
                              band.maxs,
                              band.mins,
                              data.values[i] ?? [],
                          ]
                        : [
                              data.times,
                              data.values[i] ?? [],
                          ]) as uPlot.AlignedData,
                    el,
                ),
            );
        });
        plotsRef.current = plots;
        setZoomed(false);
        zoomChange.current?.(null);

        const observer = new ResizeObserver(() => {
            plots.forEach((plot, i) => {
                const el = panelRefs.current[i];
                if (el && el.clientWidth > 0) {
                    plot.setSize({
                        width: el.clientWidth,
                        height: plot.height,
                    });
                }
            });
        });
        panelRefs.current.forEach((el) => el && observer.observe(el));

        return () => {
            observer.disconnect();
            plots.forEach((plot) => plot.destroy());
            plotsRef.current = [];
            setHoverIdx(null);
        };
    }, [data, bits, bands, palette]);

    const resetZoom = () => {
        const plot = plotsRef.current[0];
        if (!plot || !data.times.length) {
            return;
        }
        plot.setScale('x', {
            min: data.times[0],
            max: data.times[data.times.length - 1],
        });
    };

    const idx =
        hoverIdx !== null && hoverIdx >= 0 && hoverIdx < data.times.length
            ? hoverIdx
            : null;

    if (!data.series.length) {
        return (
            <p className="rounded-md border px-3 py-6 text-center text-sm text-muted-foreground">
                Every column is hidden. Show a column to draw it.
            </p>
        );
    }

    return (
        <div className="space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="min-h-5 text-xs tabular-nums">
                    {idx === null ? (
                        <span className="text-muted-foreground">
                            Hover a graph to read the values. Drag across a
                            graph to zoom in.
                        </span>
                    ) : (
                        <span className="font-medium">
                            {hoverTime(data.times[idx])}
                        </span>
                    )}
                </p>
                <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={!zoomed}
                    onClick={resetZoom}
                >
                    <ZoomOut />
                    Reset zoom
                </Button>
            </div>
            <div className="max-h-[min(75vh,calc(100dvh-16rem))] space-y-1 overflow-y-auto rounded-md border p-2 dark:bg-card">
                {data.series.map((s, i) => (
                    <div key={`${s.address}-${i}`} className="min-w-0">
                        <div className="flex items-baseline gap-2 pr-4 text-xs">
                            <span
                                className="inline-block size-2 shrink-0 rounded-full"
                                style={{
                                    background:
                                        palette.series[
                                            i % palette.series.length
                                        ],
                                }}
                            />
                            <span className="truncate font-medium">
                                {s.name || s.address}
                            </span>
                            <span className="shrink-0 font-mono text-muted-foreground">
                                {s.address}
                            </span>
                            <span className="ml-auto shrink-0 font-mono tabular-nums">
                                {idx === null
                                    ? ''
                                    : bands[i]
                                      ? `Low ${formatValue(bands[i].mins[idx], false, seriesDecimals[i])} · Avg ${formatValue(data.values[i]?.[idx], false, seriesDecimals[i])} · High ${formatValue(bands[i].maxs[idx], false, seriesDecimals[i])}`
                                      : formatValue(
                                            data.values[i]?.[idx],
                                            bits[i],
                                            seriesDecimals[i],
                                        )}
                            </span>
                        </div>
                        <div
                            ref={(el) => {
                                panelRefs.current[i] = el;
                            }}
                            className="w-full text-muted-foreground"
                        />
                    </div>
                ))}
            </div>
        </div>
    );
}
