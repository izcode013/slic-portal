import { describe, expect, it } from 'vitest';
import {
    buildHistoryCsv,
    formatTime,
    HISTORY_DEBOUNCE_MS,
    type HistoryColumn,
    type HistoryRequest,
    type HistoryResult,
    historyRequestKey,
    sortedRowIndices,
} from './tag-history';

function baseRequest(overrides: Partial<HistoryRequest> = {}): HistoryRequest {
    return {
        rigId: 'PH 01',
        plcId: 'plc-1',
        tags: [{ address: 'M100', name: 'Torque' }],
        fromMs: 1_700_000_000_000,
        toMs: 1_700_003_600_000,
        step: 'auto',
        ...overrides,
    };
}

describe('history auto-load helpers', () => {
    it('uses a ~600 ms debounce', () => {
        expect(HISTORY_DEBOUNCE_MS).toBe(600);
    });

    it('produces the same key when nothing changed', () => {
        expect(historyRequestKey(baseRequest())).toBe(
            historyRequestKey(
                baseRequest({
                    tags: [{ address: ' m100 ', name: 'Different label' }],
                }),
            ),
        );
    });

    it('changes the key when tags, range, or interval change', () => {
        const baseline = historyRequestKey(baseRequest());
        expect(
            historyRequestKey(
                baseRequest({
                    tags: [
                        { address: 'M100', name: 'Torque' },
                        { address: 'M101', name: 'Speed' },
                    ],
                }),
            ),
        ).not.toBe(baseline);
        expect(
            historyRequestKey(baseRequest({ fromMs: 1_700_000_001_000 })),
        ).not.toBe(baseline);
        expect(
            historyRequestKey(baseRequest({ toMs: 1_700_003_601_000 })),
        ).not.toBe(baseline);
        expect(historyRequestKey(baseRequest({ step: 'raw' }))).not.toBe(
            baseline,
        );
    });
});

describe('formatTime', () => {
    it('omits milliseconds by default and includes .SSS when requested', () => {
        const ms = Date.UTC(2026, 11, 18, 14, 5, 9, 42);
        expect(formatTime(ms, true)).toBe('2026-12-18 14:05:09');
        expect(formatTime(ms, true, true)).toBe('2026-12-18 14:05:09.042');
        expect(formatTime(ms, false, true)).toMatch(
            /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.042$/,
        );
    });
});

describe('table time sort', () => {
    it('sorts row indices ascending or descending while keeping rows aligned', () => {
        const times = [1_000, 2_000, 3_000];
        expect(sortedRowIndices(times, 'asc')).toEqual([0, 1, 2]);
        expect(sortedRowIndices(times, 'desc')).toEqual([2, 1, 0]);
    });

    it('writes CSV rows in the chosen sort order with values aligned to their times', () => {
        const data: HistoryResult = {
            ok: true,
            from_ms: 1_000,
            to_ms: 3_000,
            step_s: 1,
            points: 3,
            truncated: false,
            series: [{ address: 'M100', name: 'Torque', agg: 'avg' }],
            times: [
                Date.UTC(2026, 11, 18, 10, 0, 1),
                Date.UTC(2026, 11, 18, 10, 0, 2),
                Date.UTC(2026, 11, 18, 10, 0, 3),
            ],
            values: [[10, 20, 30]],
        };
        const columns: HistoryColumn[] = [
            {
                index: 0,
                address: 'M100',
                name: 'Torque',
                bit: false,
                hidden: false,
                format: {},
            },
        ];

        const descLines = buildHistoryCsv(data, columns, [], 'desc')
            .trim()
            .split('\r\n');
        expect(descLines).toHaveLength(4);
        expect(descLines[1]).toContain('2026-12-18T10:00:03+00:00,30');
        expect(descLines[2]).toContain('2026-12-18T10:00:02+00:00,20');
        expect(descLines[3]).toContain('2026-12-18T10:00:01+00:00,10');
    });
});
