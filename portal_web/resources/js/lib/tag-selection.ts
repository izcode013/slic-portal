import { useCallback, useEffect, useState } from 'react';
import type {
    HistoryPreset,
    HistoryStep,
    HistoryView,
} from '@/lib/tag-history';

export const MAX_SELECTED_TAGS = 12;

const PREFIX = 'slic.tagsel.';
const PREFS_PREFIX = 'slic.tagsel.prefs.';

export type UserId = string | number;

export type StoredSelection = {
    addresses: string[];
    updatedAt: number;
};

export type HistoryPrefs = {
    preset: HistoryPreset | 'custom';
    fromMs: number | null;
    toMs: number | null;
    step: HistoryStep;
    view: HistoryView;
    updatedAt: number;
};

type Listener = () => void;

const memory = new Map<string, string>();
const listeners = new Map<string, Set<Listener>>();
let storageBound = false;

export const normTagAddress = (address: string): string =>
    address.replace(/\s+/g, '').toUpperCase();

export function selectionKey(userId: UserId, plcId: string): string {
    return `${PREFIX}${userId}.${plcId}`;
}

export function prefsKey(userId: UserId, plcId: string): string {
    return `${PREFS_PREFIX}${userId}.${plcId}`;
}

function readRaw(key: string): string | null {
    try {
        if (typeof window !== 'undefined' && window.localStorage) {
            const val = window.localStorage.getItem(key);
            if (val !== null) {
                memory.set(key, val);
            } else {
                memory.delete(key);
            }

            return val;
        }
    } catch {
        // Storage unavailable; fall back to in-memory map.
    }

    return memory.get(key) ?? null;
}

function writeRaw(key: string, value: string): void {
    memory.set(key, value);
    try {
        if (typeof window !== 'undefined' && window.localStorage) {
            window.localStorage.setItem(key, value);
        }
    } catch {
        // Storage unavailable; in-memory value is still kept for this session.
    }
}

function removeRaw(key: string): void {
    memory.delete(key);
    try {
        if (typeof window !== 'undefined' && window.localStorage) {
            window.localStorage.removeItem(key);
        }
    } catch {
        // Storage unavailable; in-memory entry already removed.
    }
}

function notify(key: string): void {
    const set = listeners.get(key);
    if (!set) {
        return;
    }
    for (const fn of set) {
        fn();
    }
}

function ensureStorageListener(): void {
    if (storageBound || typeof window === 'undefined') {
        return;
    }
    storageBound = true;
    window.addEventListener('storage', (e: StorageEvent) => {
        if (e.key === null) {
            memory.clear();
            for (const key of listeners.keys()) {
                notify(key);
            }

            return;
        }
        if (!e.key.startsWith(PREFIX)) {
            return;
        }
        if (e.newValue === null) {
            memory.delete(e.key);
        } else {
            memory.set(e.key, e.newValue);
        }
        notify(e.key);
    });
}

function cleanAddresses(addresses: readonly string[]): string[] {
    const out: string[] = [];
    const seen = new Set<string>();
    for (const raw of addresses) {
        const trimmed = typeof raw === 'string' ? raw.trim() : '';
        if (!trimmed) {
            continue;
        }
        const key = normTagAddress(trimmed);
        if (seen.has(key)) {
            continue;
        }
        seen.add(key);
        out.push(trimmed);
        if (out.length >= MAX_SELECTED_TAGS) {
            break;
        }
    }

    return out;
}

function readSelection(key: string): StoredSelection {
    const raw = readRaw(key);
    if (!raw) {
        return { addresses: [], updatedAt: 0 };
    }
    try {
        const parsed = JSON.parse(raw) as Partial<StoredSelection>;
        const addresses = Array.isArray(parsed.addresses)
            ? cleanAddresses(parsed.addresses)
            : [];
        const updatedAt =
            typeof parsed.updatedAt === 'number' ? parsed.updatedAt : 0;

        return { addresses, updatedAt };
    } catch {
        return { addresses: [], updatedAt: 0 };
    }
}

function writeSelection(key: string, addresses: readonly string[]): string[] {
    const cleaned = cleanAddresses(addresses);
    if (cleaned.length === 0) {
        removeRaw(key);
    } else {
        const payload: StoredSelection = {
            addresses: cleaned,
            updatedAt: Date.now(),
        };
        writeRaw(key, JSON.stringify(payload));
    }
    notify(key);

    return cleaned;
}

export function createTagSelectionStore(userId: UserId) {
    const get = (plcId: string): string[] =>
        readSelection(selectionKey(userId, plcId)).addresses;

    const set = (plcId: string, addresses: readonly string[]): string[] =>
        writeSelection(selectionKey(userId, plcId), addresses);

    const add = (plcId: string, address: string): string[] => {
        const cur = get(plcId);
        const key = normTagAddress(address);
        if (
            !address.trim() ||
            cur.length >= MAX_SELECTED_TAGS ||
            cur.some((a) => normTagAddress(a) === key)
        ) {
            return cur;
        }

        return set(plcId, [...cur, address.trim()]);
    };

    const remove = (plcId: string, address: string): string[] => {
        const key = normTagAddress(address);
        const cur = get(plcId);
        const next = cur.filter((a) => normTagAddress(a) !== key);
        if (next.length === cur.length) {
            return cur;
        }

        return set(plcId, next);
    };

    const toggle = (plcId: string, address: string): string[] => {
        const key = normTagAddress(address);
        const cur = get(plcId);

        return cur.some((a) => normTagAddress(a) === key)
            ? remove(plcId, address)
            : add(plcId, address);
    };

    const clear = (plcId: string): void => {
        writeSelection(selectionKey(userId, plcId), []);
    };

    const prune = (plcId: string, validAddresses: Iterable<string>): number => {
        const valid = new Set<string>();
        for (const a of validAddresses) {
            valid.add(normTagAddress(a));
        }
        const cur = get(plcId);
        const kept = cur.filter((a) => valid.has(normTagAddress(a)));
        const removed = cur.length - kept.length;
        if (removed > 0) {
            set(plcId, kept);
        }

        return removed;
    };

    const subscribe = (plcId: string, listener: Listener): (() => void) => {
        ensureStorageListener();
        const key = selectionKey(userId, plcId);
        let setForKey = listeners.get(key);
        if (!setForKey) {
            setForKey = new Set();
            listeners.set(key, setForKey);
        }
        setForKey.add(listener);

        return () => {
            setForKey?.delete(listener);
            if (setForKey && setForKey.size === 0) {
                listeners.delete(key);
            }
        };
    };

    const getPrefs = (plcId: string): HistoryPrefs | null => {
        const raw = readRaw(prefsKey(userId, plcId));
        if (!raw) {
            return null;
        }
        try {
            const p = JSON.parse(raw) as Partial<HistoryPrefs>;
            if (
                typeof p.preset !== 'string' ||
                typeof p.step !== 'string' ||
                (p.view !== 'table' && p.view !== 'graph')
            ) {
                return null;
            }

            return {
                preset: p.preset as HistoryPreset | 'custom',
                fromMs: typeof p.fromMs === 'number' ? p.fromMs : null,
                toMs: typeof p.toMs === 'number' ? p.toMs : null,
                step: p.step as HistoryStep,
                view: p.view,
                updatedAt: typeof p.updatedAt === 'number' ? p.updatedAt : 0,
            };
        } catch {
            return null;
        }
    };

    const setPrefs = (
        plcId: string,
        prefs: Omit<HistoryPrefs, 'updatedAt'>,
    ): void => {
        const key = prefsKey(userId, plcId);
        writeRaw(key, JSON.stringify({ ...prefs, updatedAt: Date.now() }));
        notify(key);
    };

    return {
        get,
        set,
        add,
        remove,
        toggle,
        clear,
        prune,
        subscribe,
        getPrefs,
        setPrefs,
    };
}

/** Clears all selection and history preference keys for one user (e.g. on logout). */
export function clearUserSelections(userId: UserId): void {
    const selPrefix = `${PREFIX}${userId}.`;
    const prefPrefix = `${PREFS_PREFIX}${userId}.`;
    const matches = (k: string) =>
        k.startsWith(selPrefix) || k.startsWith(prefPrefix);

    const affected = new Set<string>();
    for (const k of Array.from(memory.keys())) {
        if (matches(k)) {
            memory.delete(k);
            affected.add(k);
        }
    }

    try {
        if (typeof window !== 'undefined' && window.localStorage) {
            const toRemove: string[] = [];
            for (let i = 0; i < window.localStorage.length; i++) {
                const k = window.localStorage.key(i);
                if (k && matches(k)) {
                    toRemove.push(k);
                }
            }
            for (const k of toRemove) {
                window.localStorage.removeItem(k);
                affected.add(k);
            }
        }
    } catch {
        // Storage unavailable; memory already cleared.
    }

    for (const k of affected) {
        notify(k);
    }
}

export function staleSelectionNotice(removed: number): string {
    return removed === 1
        ? '1 tag was removed from your selection because it is no longer logged.'
        : `${removed} tags were removed from your selection because they are no longer logged.`;
}

/** React hook bound to the shared tag selection store for one user and PLC. */
export function useTagSelection(userId: UserId, plcId: string) {
    const [addresses, setAddresses] = useState<string[]>(() =>
        createTagSelectionStore(userId).get(plcId),
    );

    useEffect(() => {
        const store = createTagSelectionStore(userId);
        setAddresses(store.get(plcId));

        return store.subscribe(plcId, () => {
            setAddresses(store.get(plcId));
        });
    }, [userId, plcId]);

    const set = useCallback(
        (next: readonly string[]) =>
            createTagSelectionStore(userId).set(plcId, next),
        [userId, plcId],
    );
    const add = useCallback(
        (address: string) =>
            createTagSelectionStore(userId).add(plcId, address),
        [userId, plcId],
    );
    const remove = useCallback(
        (address: string) =>
            createTagSelectionStore(userId).remove(plcId, address),
        [userId, plcId],
    );
    const toggle = useCallback(
        (address: string) =>
            createTagSelectionStore(userId).toggle(plcId, address),
        [userId, plcId],
    );
    const clear = useCallback(
        () => createTagSelectionStore(userId).clear(plcId),
        [userId, plcId],
    );
    const prune = useCallback(
        (validAddresses: Iterable<string>) =>
            createTagSelectionStore(userId).prune(plcId, validAddresses),
        [userId, plcId],
    );

    return { addresses, set, add, remove, toggle, clear, prune };
}
