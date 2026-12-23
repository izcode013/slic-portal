import { createPortal } from 'react-dom';
import uPlot from 'uplot';
import {
    formatYAxisTicks,
    type HistoryResult,
    isBitSeries,
    seriesBand,
} from '@/lib/tag-history';

/** Landscape A4 with 10 mm margins is about 1040 CSS px wide; drawn at 2x for a sharp print. */
const PRINT_W = 1040;
const SCALE = 2;
const BIT_H = 96;
const NUMBER_H = 210;
const BIT_Y_RANGE: uPlot.Range.MinMax = [-0.2, 1.2];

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

/** An invisible max or min series; only the band between the two is drawn. */
function bandEdge(): uPlot.Series {
    return {
        stroke: 'transparent',
        width: 0,
        spanGaps: false,
        points: { show: false },
    };
}

export type PrintPanel = {
    name: string;
    address: string;
    /** PNG of the panel as a data: URL. */
    src: string;
    height: number;
};

export type PrintHeader = {
    plcName: string;
    rigName: string;
    rangeText: string;
    /** Set when the graph was zoomed in: the loaded range it was zoomed from. */
    zoomedFrom: string | null;
    interval: string;
    printedText: string;
};

const nextTask = () => new Promise((resolve) => setTimeout(resolve, 0));

/**
 * One black-on-white image per series for the given time range: lines over a grey
 * min–max band for numbers, steps with a light grey fill for bits, its own time
 * axis on every panel.
 */
export async function renderPrintPanels(
    data: HistoryResult,
    range: { min: number; max: number },
): Promise<PrintPanel[]> {
    const host = document.createElement('div');
    host.style.cssText = 'position:fixed;left:-20000px;top:0;';
    document.body.appendChild(host);
    const font = `${11 * SCALE}px system-ui, sans-serif`;
    const axis = {
        stroke: '#000',
        font,
        grid: { stroke: '#d4d4d4', width: SCALE },
        ticks: { stroke: '#000', width: SCALE, size: 5 * SCALE },
    };
    const panels: PrintPanel[] = [];

    try {
        for (let i = 0; i < data.series.length; i++) {
            const s = data.series[i];
            const values = data.values[i] ?? [];
            const bit = isBitSeries(s.agg, values);
            const band = bit ? null : seriesBand(data, i);
            const height = bit ? BIT_H : NUMBER_H;
            const el = document.createElement('div');
            host.appendChild(el);
            const plot = new uPlot(
                {
                    width: PRINT_W * SCALE,
                    height: height * SCALE,
                    ms: 1,
                    padding: [8 * SCALE, 16 * SCALE, 0, 0],
                    legend: { show: false },
                    cursor: { show: false },
                    // The min and max edges come first so the band is drawn behind the line.
                    ...(band
                        ? {
                              bands: [
                                  { series: [1, 2], fill: 'rgba(0,0,0,0.2)' },
                              ],
                          }
                        : {}),
                    scales: {
                        x: { time: true, range: () => [range.min, range.max] },
                        y: bit
                            ? { auto: false, range: BIT_Y_RANGE }
                            : { auto: true, range: numberYRange },
                    },
                    axes: [
                        { ...axis, size: 34 * SCALE },
                        {
                            ...axis,
                            size: 90 * SCALE,
                            ...(bit
                                ? {
                                      splits: () => [0, 1],
                                      values: (_u: uPlot, splits: number[]) =>
                                          splits.map((v) =>
                                              v === 1
                                                  ? 'ON'
                                                  : v === 0
                                                    ? 'OFF'
                                                    : '',
                                          ),
                                  }
                                : { values: formatYAxisTicks }),
                        },
                    ],
                    series: [
                        {},
                        ...(band ? [bandEdge(), bandEdge()] : []),
                        {
                            stroke: '#000',
                            width: 1.6 * SCALE,
                            spanGaps: false,
                            ...(bit
                                ? {
                                      paths: uPlot.paths.stepped!({
                                          align: 1,
                                      }),
                                  }
                                : {}),
                            points: data.changed?.[i]
                                ? {
                                      show: true,
                                      size: 4 * SCALE,
                                      fill: '#000',
                                      stroke: '#000',
                                      filter: () => {
                                          const flags = data.changed![i];
                                          const idxs: number[] = [];
                                          for (
                                              let k = 0;
                                              k < flags.length;
                                              k++
                                          ) {
                                              if (flags[k]) {
                                                  idxs.push(k);
                                              }
                                          }

                                          return idxs;
                                      },
                                  }
                                : { show: false },
                            ...(bit ? { fill: 'rgba(0,0,0,0.12)' } : {}),
                        },
                    ],
                },
                (band
                    ? [data.times, band.maxs, band.mins, values]
                    : [data.times, values]) as uPlot.AlignedData,
                el,
            );
            await nextTask();
            const canvas = el.querySelector('canvas');
            panels.push({
                name: s.name || s.address,
                address: s.address,
                src: canvas ? canvas.toDataURL('image/png') : '',
                height,
            });
            plot.destroy();
        }
    } finally {
        host.remove();
    }

    return panels;
}

const PRINT_CSS = `
@page { size: landscape; margin: 10mm; }
@media screen { #history-print { display: none; } }
@media print {
  html, body { background: #fff !important; }
  body > *:not(#history-print) { display: none !important; }
  #history-print { display: block; color: #000; background: #fff; font: 11px system-ui, sans-serif; }
  #history-print .hp-panel { break-inside: avoid; page-break-inside: avoid; margin-top: 8px; }
  #history-print img { display: block; width: 100%; height: auto; }
}`;

/** Print-only page: header, one full-width panel per tag, and the read-only note. */
export function HistoryPrintView({
    header,
    panels,
}: {
    header: PrintHeader;
    panels: PrintPanel[];
}) {
    return createPortal(
        <div id="history-print">
            <style>{PRINT_CSS}</style>
            <header
                style={{ borderBottom: '1px solid #000', paddingBottom: 6 }}
            >
                <div style={{ fontSize: 16, fontWeight: 600 }}>
                    {header.plcName} · tag history
                </div>
                <div>Rig: {header.rigName}</div>
                <div>
                    Tags:{' '}
                    {panels.map((p, i) => (
                        <span key={`${p.address}-${i}`}>
                            {i > 0 ? '; ' : ''}
                            {p.name} ({p.address})
                        </span>
                    ))}
                </div>
                <div>
                    {header.zoomedFrom ? 'Zoomed in: ' : 'Range: '}
                    {header.rangeText}
                    {header.zoomedFrom
                        ? ` (loaded range ${header.zoomedFrom})`
                        : ''}
                </div>
                <div>Interval: {header.interval}</div>
                <div>{header.printedText}</div>
            </header>
            {panels.map((p, i) => (
                <section key={`${p.address}-${i}`} className="hp-panel">
                    <div style={{ fontWeight: 600 }}>
                        {p.name}{' '}
                        <span
                            style={{ fontFamily: 'monospace', fontWeight: 400 }}
                        >
                            {p.address}
                        </span>
                    </div>
                    <img src={p.src} alt={`${p.name} (${p.address})`} />
                </section>
            ))}
            <footer
                style={{
                    marginTop: 10,
                    borderTop: '1px solid #000',
                    paddingTop: 4,
                }}
            >
                Read-only history logged by battleship.
            </footer>
        </div>,
        document.body,
    );
}
