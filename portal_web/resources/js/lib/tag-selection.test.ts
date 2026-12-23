import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
    clearUserSelections,
    createTagSelectionStore,
    MAX_SELECTED_TAGS,
    prefsKey,
    selectionKey,
} from './tag-selection';

function makeMockStorage() {
    const data = new Map<string, string>();

    return {
        get length() {
            return data.size;
        },
        key: (index: number) => Array.from(data.keys())[index] ?? null,
        getItem: (key: string) => data.get(key) ?? null,
        setItem: (key: string, value: string) => {
            data.set(key, String(value));
        },
        removeItem: (key: string) => {
            data.delete(key);
        },
        clear: () => {
            data.clear();
        },
    };
}

describe('tag-selection store', () => {
    let storage: ReturnType<typeof makeMockStorage>;

    beforeEach(() => {
        storage = makeMockStorage();
        vi.stubGlobal('window', {
            localStorage: storage,
            addEventListener: vi.fn(),
        });
        clearUserSelections(1);
        clearUserSelections(2);
    });

    it('stores and retrieves selections per user and per PLC in order', () => {
        const u1 = createTagSelectionStore(1);
        u1.set('plc-a', ['DB30.DBD176', 'M439.5', 'DB30.DBD180']);
        u1.set('plc-b', ['%R00001']);

        expect(u1.get('plc-a')).toEqual([
            'DB30.DBD176',
            'M439.5',
            'DB30.DBD180',
        ]);
        expect(u1.get('plc-b')).toEqual(['%R00001']);

        const raw = JSON.parse(
            storage.getItem(selectionKey(1, 'plc-a')) ?? '{}',
        );
        expect(raw.addresses).toEqual(['DB30.DBD176', 'M439.5', 'DB30.DBD180']);
        expect(typeof raw.updatedAt).toBe('number');
    });

    it('isolates selections between different users', () => {
        const u1 = createTagSelectionStore(1);
        const u2 = createTagSelectionStore(2);

        u1.set('plc-a', ['DB30.DBD176', 'M439.5']);
        expect(u2.get('plc-a')).toEqual([]);
    });

    it('clears all keys for a user on logout without touching other users', () => {
        const u1 = createTagSelectionStore(1);
        const u2 = createTagSelectionStore(2);

        u1.set('plc-a', ['DB30.DBD176']);
        u1.set('plc-b', ['M439.5']);
        u1.setPrefs('plc-a', {
            preset: '6h',
            fromMs: null,
            toMs: null,
            step: 'auto',
            view: 'graph',
        });
        u2.set('plc-a', ['%R00001']);

        clearUserSelections(1);

        expect(u1.get('plc-a')).toEqual([]);
        expect(u1.get('plc-b')).toEqual([]);
        expect(u1.getPrefs('plc-a')).toBeNull();
        expect(storage.getItem(selectionKey(1, 'plc-a'))).toBeNull();
        expect(storage.getItem(prefsKey(1, 'plc-a'))).toBeNull();
        expect(u2.get('plc-a')).toEqual(['%R00001']);
    });

    it('drops stale addresses with prune and returns the removed count', () => {
        const u1 = createTagSelectionStore(1);
        u1.set('plc-a', ['DB30.DBD176', 'OLD_TAG', 'M439.5', 'GONE_TAG']);

        const removed = u1.prune('plc-a', ['db30.dbd176', 'M439.5', 'OTHER']);

        expect(removed).toBe(2);
        expect(u1.get('plc-a')).toEqual(['DB30.DBD176', 'M439.5']);
    });

    it('enforces a maximum of 12 unique tags', () => {
        const u1 = createTagSelectionStore(1);
        const many = Array.from({ length: 20 }, (_, i) => `DB1.DBD${i * 4}`);
        u1.set('plc-a', [...many, 'db1.dbd0']);

        expect(u1.get('plc-a')).toHaveLength(MAX_SELECTED_TAGS);
        expect(u1.get('plc-a')).toEqual(many.slice(0, MAX_SELECTED_TAGS));

        u1.add('plc-a', 'DB99.DBD0');
        expect(u1.get('plc-a')).toHaveLength(MAX_SELECTED_TAGS);
    });

    it('falls back to in-memory storage when localStorage throws', () => {
        const broken = {
            get length() {
                throw new Error('SecurityError');
            },
            key: () => {
                throw new Error('SecurityError');
            },
            getItem: () => {
                throw new Error('SecurityError');
            },
            setItem: () => {
                throw new Error('SecurityError');
            },
            removeItem: () => {
                throw new Error('SecurityError');
            },
        };
        vi.stubGlobal('window', {
            localStorage: broken,
            addEventListener: vi.fn(),
        });

        const u1 = createTagSelectionStore(1);
        u1.add('plc-x', 'DB30.DBD176');
        u1.add('plc-x', 'M439.5');
        expect(u1.get('plc-x')).toEqual(['DB30.DBD176', 'M439.5']);

        u1.remove('plc-x', 'DB30.DBD176');
        expect(u1.get('plc-x')).toEqual(['M439.5']);

        clearUserSelections(1);
        expect(u1.get('plc-x')).toEqual([]);
    });
});
