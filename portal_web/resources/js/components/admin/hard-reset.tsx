import { router } from '@inertiajs/react';
import { RotateCcw } from 'lucide-react';
import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { Spinner } from '@/components/ui/spinner';
import { sendJson } from '@/lib/http';

type ResetResult = {
    ok: boolean;
    plc_session: string;
    reloaded: string[];
    failed: string[];
    plcs_total: number;
    plcs_online: number;
};

export function HardReset() {
    const [running, setRunning] = useState(false);
    const [result, setResult] = useState<ResetResult | null>(null);
    const [error, setError] = useState<string | null>(null);

    async function reset() {
        if (
            !window.confirm(
                'Hard reset now? Live values and SlicBot pause for a few seconds while everything reconnects.',
            )
        ) {
            return;
        }
        setRunning(true);
        setError(null);
        setResult(null);
        try {
            setResult(await sendJson<ResetResult>('POST', '/admin/hard-reset'));
            router.reload();
        } catch (e) {
            setError((e as Error).message);
        } finally {
            setRunning(false);
        }
    }

    return (
        <div className="space-y-4 rounded-lg border p-4">
            <div className="space-y-1">
                <h3 className="font-medium">Hard reset</h3>
                <p className="text-sm text-muted-foreground">
                    Use this when live values look stuck or a change to the
                    SLICBOT code isn't showing. It closes the PLC connection,
                    reloads SLICBOT's code from disk, clears cached PLC readings
                    and AI usage, and checks every PLC again.
                </p>
            </div>
            <Button
                type="button"
                variant="destructive"
                onClick={reset}
                disabled={running}
            >
                {running ? <Spinner /> : <RotateCcw />}
                {running ? 'Resetting…' : 'Hard reset'}
            </Button>

            {error && <p className="text-sm text-destructive-text">{error}</p>}
            {result && (
                <div className="space-y-1 rounded-md bg-muted p-3 text-sm">
                    <p className="font-medium">
                        {result.ok
                            ? 'Hard reset done.'
                            : 'Hard reset finished with problems.'}
                    </p>
                    <p>PLC connection {result.plc_session}.</p>
                    <p>
                        Reloaded {result.reloaded.length} code modules.{' '}
                        {result.plcs_online}/{result.plcs_total} PLCs answered
                        the new check.
                    </p>
                    {result.failed.map((f) => (
                        <p key={f} className="text-destructive-text">
                            {f}
                        </p>
                    ))}
                </div>
            )}
        </div>
    );
}
