import { Link, router } from '@inertiajs/react';
import { StatusDot } from '@/components/status-dot';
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

            <div className="overflow-x-auto rounded-lg border">
                <table className="w-full text-sm">
                    <thead className="bg-muted/50 text-left text-xs text-muted-foreground">
                        <tr>
                            <th className="px-3 py-2 font-medium">PLC</th>
                            <th className="px-3 py-2 font-medium">Equipment</th>
                            <th className="px-3 py-2 font-medium">Program</th>
                            <th className="px-3 py-2 font-medium">Address</th>
                            <th className="px-3 py-2 font-medium">Uptime</th>
                            <th className="px-3 py-2 text-right font-medium">
                                Ping
                            </th>
                        </tr>
                    </thead>
                    <tbody>
                        {rig.plcs.map((plc) => (
                            <tr
                                key={plc.id}
                                onClick={() => router.visit(plcUrl(plc.id))}
                                className="cursor-pointer border-t hover:bg-muted/50"
                            >
                                <td className="px-3 py-2">
                                    <Link
                                        href={plcUrl(plc.id)}
                                        prefetch
                                        title="Open PLC overview"
                                        onClick={(e) => e.stopPropagation()}
                                        className="flex items-center gap-2 font-medium hover:underline"
                                    >
                                        <StatusDot online={plc.online} />
                                        {plc.name}
                                    </Link>
                                </td>
                                <td className="px-3 py-2 font-semibold">
                                    {plc.equipment || (
                                        <span className="font-normal text-muted-foreground">
                                            —
                                        </span>
                                    )}
                                </td>
                                <td className="px-3 py-2 text-xs">
                                    {plc.program ? (
                                        <>
                                            <span className="font-medium">
                                                {plc.program.name ||
                                                    plc.program.pack ||
                                                    'Program'}
                                            </span>
                                            <span className="text-muted-foreground">
                                                {' '}
                                                ·{' '}
                                                {plc.program.has_program
                                                    ? `v${plc.program.number}`
                                                    : 'none'}
                                            </span>
                                        </>
                                    ) : (
                                        <span className="text-muted-foreground">
                                            —
                                        </span>
                                    )}
                                </td>
                                <td className="px-3 py-2 font-mono text-xs">
                                    {plc.host}
                                </td>
                                <td className="px-3 py-2">
                                    {plc.online
                                        ? plc.uptime_label || '—'
                                        : 'Offline'}
                                </td>
                                <td className="px-3 py-2 text-right tabular-nums">
                                    {plc.latency_ms != null
                                        ? `${Math.round(plc.latency_ms)} ms`
                                        : '—'}
                                </td>
                            </tr>
                        ))}
                        {rig.plcs.length === 0 && (
                            <tr>
                                <td
                                    colSpan={6}
                                    className="px-3 py-6 text-center text-muted-foreground"
                                >
                                    No PLCs on this rig yet.
                                </td>
                            </tr>
                        )}
                    </tbody>
                </table>
            </div>
        </div>
    );
}
