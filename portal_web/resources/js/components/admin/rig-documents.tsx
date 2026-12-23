import { router } from '@inertiajs/react';
import { ChevronRight, FileText, FileUp, Trash2 } from 'lucide-react';
import { useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import {
    Collapsible,
    CollapsibleContent,
    CollapsibleTrigger,
} from '@/components/ui/collapsible';
import {
    MAX_UPLOAD_BYTES as MAX_BYTES,
    sendInChunks,
} from '@/lib/chunked-upload';
import { cn } from '@/lib/utils';
import type { KbDoc } from '@/types/portal';

function finish(payload: Record<string, string>): Promise<void> {
    return new Promise((resolve, reject) => {
        router.post('/admin/documents', payload, {
            preserveScroll: true,
            preserveState: true,
            onSuccess: () => resolve(),
            onError: (errors) =>
                reject(
                    new Error(Object.values(errors)[0] ?? 'The upload failed.'),
                ),
        });
    });
}

async function uploadPdf(
    file: File,
    rigId: string,
    onProgress: (fraction: number) => void,
): Promise<void> {
    const id = await sendInChunks(file, 'document', onProgress);
    await finish({
        upload_id: id,
        file_name: file.name,
        title: file.name.replace(/\.pdf$/i, ''),
        rig_id: rigId,
    });
}

/** A rig's manuals and drawings: list, open, upload (PDF), remove. */
export function RigDocuments({
    rigId,
    docs,
}: {
    rigId: string;
    docs: KbDoc[];
}) {
    const input = useRef<HTMLInputElement>(null);
    const [busy, setBusy] = useState<{ name: string; progress: number } | null>(
        null,
    );
    const [error, setError] = useState<string | null>(null);
    const [open, setOpen] = useState(false);

    async function upload(files: File[]) {
        setError(null);
        for (const file of files) {
            if (!/\.pdf$/i.test(file.name)) {
                setError(`${file.name} is not a PDF.`);
                continue;
            }
            if (file.size > MAX_BYTES) {
                setError(`${file.name} is over 40 MB.`);
                continue;
            }
            setBusy({ name: file.name, progress: 0 });
            try {
                await uploadPdf(file, rigId, (progress) =>
                    setBusy({ name: file.name, progress }),
                );
            } catch (e) {
                setError(`${file.name}: ${(e as Error).message}`);
            }
        }
        setBusy(null);
        setOpen(true);
    }

    function remove(doc: KbDoc) {
        if (!window.confirm(`Remove ${doc.title}?`)) {
            return;
        }
        router.delete(`/admin/documents/${encodeURIComponent(doc.id)}`, {
            preserveScroll: true,
        });
    }

    return (
        <Collapsible
            open={open}
            onOpenChange={setOpen}
            className="mt-3 border-t pt-3"
        >
            <div className="flex items-center justify-between gap-2">
                <CollapsibleTrigger asChild>
                    <button
                        type="button"
                        className="-mx-1 flex items-center gap-1 rounded-md px-1 py-0.5 text-xs font-medium text-muted-foreground hover:text-foreground"
                    >
                        <ChevronRight
                            className={cn(
                                'size-3.5 transition-transform',
                                open && 'rotate-90',
                            )}
                        />
                        Documents
                        <span className="tabular-nums">({docs.length})</span>
                    </button>
                </CollapsibleTrigger>
                <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={busy !== null}
                    onClick={() => input.current?.click()}
                >
                    <FileUp />
                    Upload document
                </Button>
                <input
                    ref={input}
                    type="file"
                    accept="application/pdf,.pdf"
                    multiple
                    className="hidden"
                    onChange={(e) => {
                        const files = Array.from(e.target.files ?? []);
                        e.target.value = '';
                        if (files.length) {
                            void upload(files);
                        }
                    }}
                />
            </div>

            {busy && (
                <div className="mt-2 space-y-1">
                    <p className="truncate text-xs text-muted-foreground">
                        Uploading {busy.name}… {Math.round(busy.progress * 100)}
                        %
                    </p>
                    <div className="h-1.5 overflow-hidden rounded-full bg-muted">
                        <div
                            className="h-full bg-primary transition-[width]"
                            style={{ width: `${busy.progress * 100}%` }}
                        />
                    </div>
                </div>
            )}
            {error && (
                <p className="mt-2 text-xs text-destructive-text">{error}</p>
            )}

            <CollapsibleContent>
                {docs.length === 0 && (
                    <p className="mt-2 px-2 text-xs text-muted-foreground">
                        No documents yet.
                    </p>
                )}
                <ul className="mt-2 space-y-1">
                    {docs.map((doc) => (
                        <li
                            key={doc.id}
                            className="flex items-center gap-2 rounded-md px-2 py-1 text-sm hover:bg-muted/60"
                        >
                            <FileText className="size-4 shrink-0 text-muted-foreground" />
                            <a
                                href={`/knowledge/${encodeURIComponent(doc.id)}`}
                                target="_blank"
                                rel="noreferrer"
                                className="min-w-0 flex-1 truncate hover:underline"
                                title={doc.file_name}
                            >
                                {doc.title}
                            </a>
                            <span className="shrink-0 text-xs text-muted-foreground tabular-nums">
                                {doc.size_label}
                            </span>
                            <Button
                                type="button"
                                size="icon"
                                variant="ghost"
                                className="size-7"
                                aria-label={`Remove ${doc.title}`}
                                onClick={() => remove(doc)}
                            >
                                <Trash2 />
                            </Button>
                        </li>
                    ))}
                </ul>
            </CollapsibleContent>
        </Collapsible>
    );
}
