import { describe, expect, it } from 'vitest';
import {
    type FilterableTag,
    matchesTagFilters,
    programTagCounts,
    type TagFilterState,
} from '@/lib/program-tag-filters';

const tags: (FilterableTag & { id: string })[] = [
    { id: 'prog-live', logged: true, used_in: { count: 2 }, note: 'Pump' },
    { id: 'prog-offline', logged: false, used_in: { count: 1 } },
    { id: 'prog-offline-unused', logged: true },
    { id: 'extra-live', extra: true, logged: true },
];
const values = [1, null, null, 42];

const base: TagFilterState = {
    show: 'all',
    inProgramOnly: false,
    usedOnly: false,
    noteOnly: false,
};

const pick = (overrides: Partial<TagFilterState>) => {
    const f = { ...base, ...overrides };

    return tags
        .filter((t, i) => matchesTagFilters(t, values[i] !== null, f))
        .map((t) => t.id);
};

describe('programTagCounts', () => {
    it('counts live in program, offline in program, and not in tag list', () => {
        expect(programTagCounts(tags, values)).toEqual({
            liveInProgram: 1,
            offlineInProgram: 2,
            notInTagList: 1,
        });
    });
});

describe('matchesTagFilters', () => {
    it('Offline shows program tags with no live value right now (!live and !extra)', () => {
        expect(pick({ show: 'offline' })).toEqual([
            'prog-offline',
            'prog-offline-unused',
        ]);
    });

    it('In program hides extra rows and combines with Live only, Logged, Used only, Has note', () => {
        expect(pick({ inProgramOnly: true })).toEqual([
            'prog-live',
            'prog-offline',
            'prog-offline-unused',
        ]);
        expect(pick({ show: 'live' })).toEqual(['prog-live', 'extra-live']);
        expect(pick({ show: 'live', inProgramOnly: true })).toEqual([
            'prog-live',
        ]);
        expect(pick({ show: 'offline', usedOnly: true })).toEqual([
            'prog-offline',
        ]);
        expect(pick({ show: 'logged', inProgramOnly: true })).toEqual([
            'prog-live',
            'prog-offline-unused',
        ]);
        expect(pick({ noteOnly: true, inProgramOnly: true })).toEqual([
            'prog-live',
        ]);
    });
});
