import { describe, expect, it } from 'vitest';
import { clampLadderZoom, ladderFindFor } from '@/lib/ladder-scroll';

const alarmStop = { address: 'M200.3', name: 'ICS_AlarmStop' };
const search = (query: string) => ({ query, results: [alarmStop] });

describe('ladderFindFor', () => {
    it('boxes nothing for an empty or one-letter search', () => {
        expect(ladderFindFor('', null, null).find).toEqual({
            addresses: [],
            names: [],
        });
        expect(ladderFindFor('M', null, null).find.addresses).toEqual([]);
    });

    it('sends a typed address straight away, before symbol results arrive', () => {
        expect(ladderFindFor('M200.3', null, null)).toEqual({
            find: { addresses: ['M200.3'], names: [] },
            fallback: null,
        });
    });

    it('uses the address of a matching symbol and keeps its name as the fallback', () => {
        expect(ladderFindFor('M200.3', null, search('M200.3'))).toEqual({
            find: { addresses: ['M200.3'], names: [] },
            fallback: { addresses: [], names: ['ICS_AlarmStop'] },
        });
        expect(
            ladderFindFor('ics_alarmstop', null, search('ics_alarmstop')).find,
        ).toEqual({ addresses: ['M200.3'], names: [] });
    });

    it('uses the chosen symbol', () => {
        expect(ladderFindFor('Alarm', alarmStop, null).find).toEqual({
            addresses: ['M200.3'],
            names: [],
        });
    });

    it('ignores symbol results for an older query and partial matches', () => {
        expect(ladderFindFor('M200.3', null, search('M200')).fallback).toBe(
            null,
        );
        expect(ladderFindFor('Alarm', null, search('Alarm')).find).toEqual({
            addresses: [],
            names: [],
        });
    });
});

describe('clampLadderZoom', () => {
    it('keeps zoom between 35% and 300%', () => {
        expect(clampLadderZoom(0.1)).toBe(0.35);
        expect(clampLadderZoom(1.6000000001)).toBe(1.6);
        expect(clampLadderZoom(5)).toBe(3);
    });
});
