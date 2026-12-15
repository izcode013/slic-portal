import { type PlcDetailKey, plcDetails } from '@/lib/plc';
import { cn } from '@/lib/utils';
import type { Plc } from '@/types/portal';

export function PlcDetails({
    plc,
    omit = [],
    className,
}: {
    plc: Plc;
    omit?: PlcDetailKey[];
    className?: string;
}) {
    const details = plcDetails(plc).filter((d) => !omit.includes(d.key));
    if (details.length === 0) {
        return null;
    }

    return (
        <dl
            className={cn(
                'grid grid-cols-[repeat(auto-fill,minmax(10rem,1fr))] gap-x-4 gap-y-2 text-sm',
                className,
            )}
        >
            {details.map((d) => (
                <div key={d.key} className="min-w-0">
                    <dt className="text-xs text-muted-foreground">{d.label}</dt>
                    <dd className="break-words">{d.value}</dd>
                </div>
            ))}
        </dl>
    );
}
