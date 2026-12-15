import { usePage } from '@inertiajs/react';
import { useEcho } from '@laravel/echo-react';
import { createContext, useContext, useEffect, useState } from 'react';
import type { Rig, RigsStatus, RigsUpdate } from '@/types/portal';

const EMPTY: RigsStatus = {
    rigs: [],
    summary: {
        rigs_online: 0,
        rigs_total: 0,
        plcs_online: 0,
        plcs_total: 0,
        questions_today: 0,
    },
};

const RigsContext = createContext<RigsStatus>(EMPTY);

function applyUpdate(status: RigsStatus, update: RigsUpdate): RigsStatus {
    const rigs: Rig[] = status.rigs.map((rig) => {
        const plcs = rig.plcs.map((p) =>
            update.plcs[p.id] ? { ...p, ...update.plcs[p.id] } : p,
        );
        const online = plcs.filter((p) => p.online).length;

        return {
            ...rig,
            plcs,
            plc_online: online,
            status: online ? 'Online' : 'Offline',
        };
    });

    return {
        ...status,
        rigs,
        summary: update.summary,
        checked_at: update.checked_at ?? status.checked_at,
    };
}

/**
 * Rig/PLC status for every page. Starts from the server's last sweep (shared Inertia
 * prop) and follows the `rigs` websocket channel after that.
 */
export function RigsProvider({ children }: { children: React.ReactNode }) {
    const shared = usePage().props.rigsStatus as RigsStatus | null | undefined;
    const [status, setStatus] = useState<RigsStatus>(shared ?? EMPTY);

    // A new page visit brings a fresh sweep (and any rigs added since).
    useEffect(() => {
        if (shared) {
            setStatus(shared);
        }
    }, [shared]);

    useEcho<RigsUpdate>('rigs', '.rigs.updated', (update) => {
        setStatus((current) => applyUpdate(current, update));
    });

    return (
        <RigsContext.Provider value={status}>{children}</RigsContext.Provider>
    );
}

export function useRigs(): RigsStatus {
    return useContext(RigsContext);
}

export function useRig(rigId: string): Rig | undefined {
    return useRigs().rigs.find((r) => r.id === rigId);
}
