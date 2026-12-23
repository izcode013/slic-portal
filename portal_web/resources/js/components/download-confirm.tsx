import { Download } from 'lucide-react';
import { type ReactNode, useCallback, useState } from 'react';
import { Button } from '@/components/ui/button';
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogFooter,
    DialogHeader,
    DialogTitle,
} from '@/components/ui/dialog';
import { Spinner } from '@/components/ui/spinner';
import { downloadFile, saveBlob } from '@/lib/download';

export type DownloadRequest = {
    /** Expected file name; for a server file the server's name wins when it sends one. */
    filename: string;
    /** What is in the file, e.g. "3 tags, 18 Dec 2026, 13:05 to 14:05". */
    detail: string;
} & (
    | { url: string; make?: never }
    /** A file built in the browser from data already on screen. */
    | { make: () => Blob; url?: never }
) & {
        /** Runs once the file was saved. */
        onSaved?: () => void;
    };

/**
 * Every CSV download asks first. Cancel, Esc or a click outside downloads nothing.
 * Render `dialog` once; call `ask()` from any button.
 */
export function useConfirmDownload(): {
    ask: (request: DownloadRequest) => void;
    dialog: ReactNode;
} {
    const [pending, setPending] = useState<DownloadRequest | null>(null);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState<string | null>(null);

    const ask = useCallback((request: DownloadRequest) => {
        setError(null);
        setPending(request);
    }, []);

    const confirm = async () => {
        if (!pending) {
            return;
        }
        setBusy(true);
        setError(null);
        try {
            if (pending.make) {
                saveBlob(pending.make(), pending.filename);
            } else {
                await downloadFile(pending.url, pending.filename);
            }
            pending.onSaved?.();
            setPending(null);
        } catch (e) {
            setError(e instanceof Error ? e.message : String(e));
        } finally {
            setBusy(false);
        }
    };

    const dialog = (
        <Dialog
            open={pending !== null}
            onOpenChange={(open) => {
                if (!open && !busy) {
                    setPending(null);
                }
            }}
        >
            <DialogContent className="sm:max-w-md">
                <DialogHeader>
                    <DialogTitle>Download CSV?</DialogTitle>
                    <DialogDescription className="break-words">
                        <span className="font-mono text-foreground">
                            {pending?.filename}
                        </span>
                        {pending?.detail ? ` — ${pending.detail}.` : ''}
                    </DialogDescription>
                </DialogHeader>
                {error && (
                    <p className="text-sm text-destructive-text">{error}</p>
                )}
                <DialogFooter>
                    <Button
                        type="button"
                        variant="outline"
                        disabled={busy}
                        onClick={() => setPending(null)}
                    >
                        Cancel
                    </Button>
                    <Button
                        type="button"
                        disabled={busy}
                        onClick={() => void confirm()}
                    >
                        {busy ? <Spinner /> : <Download />}
                        Download
                    </Button>
                </DialogFooter>
            </DialogContent>
        </Dialog>
    );

    return { ask, dialog };
}
