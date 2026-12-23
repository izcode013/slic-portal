import { PlcCards } from '@/components/rig/plc-overview';
import { Card, CardContent } from '@/components/ui/card';
import { rigParam } from '@/lib/http';
import { show as rigShow } from '@/routes/rigs';
import type { KbDoc, Rig } from '@/types/portal';

function Stat({ label, value }: { label: string; value: string }) {
    return (
        <Card className="gap-1 py-4">
            <CardContent className="px-4">
                <p className="text-xs text-muted-foreground">{label}</p>
                <p className="text-lg font-semibold tabular-nums">{value}</p>
            </CardContent>
        </Card>
    );
}

export function RigOverview({ rig, docs }: { rig: Rig; docs?: KbDoc[] }) {
    const offline = rig.plcs.filter((p) => !p.online);
    const plcUrl = (plcId: string) =>
        rigShow.url(
            { rig: rigParam(rig.id), tab: 'plcs' },
            { query: { plc: plcId } },
        );

    return (
        <div className="space-y-4">
            <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
                <Stat label="Status" value={rig.status} />
                <Stat
                    label="PLCs online"
                    value={`${rig.plc_online} / ${rig.plc_total}`}
                />
                <Stat label="Site" value={rig.site || '—'} />
                <Stat
                    label="Documents"
                    value={docs === undefined ? '…' : String(docs.length)}
                />
            </div>

            {offline.length > 0 && rig.plc_total > 0 && (
                <p className="text-sm text-muted-foreground">
                    {offline.length === rig.plc_total
                        ? 'No PLCs are reporting right now.'
                        : `Not reporting: ${offline.map((p) => p.name).join(', ')}.`}
                </p>
            )}

            <PlcCards plcs={rig.plcs} plcUrl={plcUrl} />
        </div>
    );
}
