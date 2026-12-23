import { router } from '@inertiajs/react';
import { Check, Download, FileUp, Plus, Search, Trash2, X } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { type LadderJumpTarget } from '@/components/rig/plc-ladder';
import { PlcSymbolSearch } from '@/components/rig/plc-symbol-search';
import { StatusDot } from '@/components/status-dot';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogFooter,
    DialogHeader,
    DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Spinner } from '@/components/ui/spinner';
import { Textarea } from '@/components/ui/textarea';
import { useAppearance } from '@/hooks/use-appearance';
import { MAX_UPLOAD_BYTES, sendInChunks } from '@/lib/chunked-upload';
import { sendJson } from '@/lib/http';
import { scrollIframeToNetwork } from '@/lib/ladder-scroll';
import { cn } from '@/lib/utils';
import type { Rig } from '@/types/portal';

export type ProgramBlockSummary = {
    key: string;
    name: string;
    kind: string;
    layout_source: string;
    networks: number;
};

export type ProgramReportSummary = {
    blocks: number;
    ok: number;
    attention: number;
    failed: number;
    rungs: number;
    status?: string | null;
    importer_version?: string | null;
};

export type ProgramVersion = {
    id: string;
    number: number;
    source: 'upload';
    label: string;
    uploaded_at: string;
    uploaded_by: string;
    file_name: string;
    notes: string;
    xml_files: string[];
    pack_files: string[];
    project_files?: string[];
    size_bytes: number;
    changed: string[];
    activations: { at: string; by: string }[];
    active: boolean;
    vendor?: string;
    format?: string;
    has_logic_ir?: boolean;
    convert_message?: string;
    layout_source?: string;
    import_summary?: {
        blocks: number;
        exact: number;
        decoded_mc7?: number;
        approximate: number;
        unsupported?: Record<string, number>;
        changed_blocks?: string[];
        changed_rungs?: string[];
        changed_tags?: string[];
        failed?: { block: string; checks: string[] }[];
        warnings?: { block: string; warning: string }[];
    };
};

export type ProgramsData = {
    error?: string;
    plc_id?: string;
    plc_name?: string;
    rig_id?: string;
    pack?: string;
    active_id?: string | null;
    has_program?: boolean;
    versions?: ProgramVersion[];
    blocks?: ProgramBlockSummary[];
    report_summary?: ProgramReportSummary | null;
};

type Switched = {
    id: string;
    number: number;
    ladder: { ok: boolean; errors: string[]; warnings: string[] };
};

export type ProgramResult = {
    version?: ProgramVersion;
    skipped?: string[];
    activated?: Switched | null;
    detection?: {
        vendor: string;
        format: string;
        label: string;
        message: string;
    };
    convert_log?: string;
} | null;

const VENDOR_LABEL: Record<string, string> = {
    tia: 'Siemens TIA',
    step7: 'Step7',
    click: 'CLICK',
    proficy: 'Proficy / Cimplicity',
    omron: 'Omron',
    unknown: 'Unknown',
    plcopen: 'PLCopen',
    rockwell: 'Allen-Bradley',
};

function size(bytes: number): string {
    return bytes >= 1024 * 1024
        ? `${(bytes / 1024 / 1024).toFixed(1)} MB`
        : `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

function when(iso: string): string {
    const d = new Date(iso);

    return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
}

function base(plcId: string): string {
    return `/admin/plcs/${encodeURIComponent(plcId)}/programs`;
}

function withRig(url: string): string {
    const rig = new URLSearchParams(window.location.search).get('rig');

    return rig ? `${url}?rig=${encodeURIComponent(rig)}` : url;
}

function go(params: { rig?: string | null; plc?: string | null }) {
    const query: Record<string, string> = { tab: 'programs' };

    if (params.rig) {
        query.rig = params.rig;
    }

    if (params.plc) {
        query.plc = params.plc;
    }

    router.get('/admin', query, { preserveScroll: true });
}

function postProgram(
    plcId: string,
    payload: Record<string, string | boolean>,
): Promise<void> {
    return new Promise((resolve, reject) => {
        router.post(withRig(base(plcId)), payload, {
            preserveScroll: true,
            onSuccess: () => resolve(),
            onError: (errors) =>
                reject(
                    new Error(Object.values(errors)[0] ?? 'The upload failed.'),
                ),
        });
    });
}

const PROGRAM_FILE_RE = /\.(zip|rar|xml|md|swxcf|swx|l5x|plcopen)$/i;
const PROGRAM_ACCEPT = '.zip,.rar,.xml,.md,.swxcf,.swx,.l5x,.plcopen';

function pickProgramFile(next: File | null): {
    file: File | null;
    error: string | null;
} {
    if (!next) {
        return { file: null, error: null };
    }

    if (!PROGRAM_FILE_RE.test(next.name)) {
        return {
            file: null,
            error: 'Upload a .zip/.rar, Proficy .SwxCF, Rockwell .L5X, PLCopen/.xml, or the pack .md file.',
        };
    }

    if (next.size > MAX_UPLOAD_BYTES) {
        return { file: null, error: 'Programs can be up to 40 MB.' };
    }

    return { file: next, error: null };
}

function Uploader({
    plcId,
    pack,
    onDone,
}: {
    plcId: string;
    pack: string;
    onDone?: () => void;
}) {
    const input = useRef<HTMLInputElement>(null);
    const [file, setFile] = useState<File | null>(null);
    const [notes, setNotes] = useState('');
    const [activate, setActivate] = useState(true);
    const [progress, setProgress] = useState<number | null>(null);
    const [error, setError] = useState<string | null>(null);
    const [dragging, setDragging] = useState(false);

    function takeFile(next: File | null) {
        const picked = pickProgramFile(next);
        setFile(picked.file);
        setError(picked.error);
    }

    async function upload() {
        if (!file) {
            return;
        }

        const picked = pickProgramFile(file);
        if (!picked.file) {
            setError(picked.error);
            return;
        }

        setError(null);
        setProgress(0);

        try {
            const id = await sendInChunks(picked.file, 'program', setProgress);
            await postProgram(plcId, {
                upload_id: id,
                file_name: picked.file.name,
                notes,
                activate,
            });
            setFile(null);
            setNotes('');
            onDone?.();
        } catch (e) {
            setError((e as Error).message);
        } finally {
            setProgress(null);
        }
    }

    return (
        <div className="space-y-3 rounded-lg border p-4">
            <div className="space-y-1">
                <h4 className="font-medium">Add a new program</h4>
                <p className="text-sm text-muted-foreground">
                    Kept only for this PLC. Proficy / Machine Edition .SwxCF (LD
                    blocks for ladder), or Machine Edition “Export All Blocks”
                    XML; TIA Openness / TIA project zip for Siemens; or {pack}
                    .md. CLICK, Omron, and Step7 are detected but not imported
                    yet. Nothing is sent to the PLC.
                </p>
            </div>
            <div
                role="button"
                tabIndex={0}
                onClick={() => progress === null && input.current?.click()}
                onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        if (progress === null) {
                            input.current?.click();
                        }
                    }
                }}
                onDragEnter={(e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    if (progress === null) {
                        setDragging(true);
                    }
                }}
                onDragOver={(e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    if (progress === null) {
                        setDragging(true);
                    }
                }}
                onDragLeave={(e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    if (e.currentTarget.contains(e.relatedTarget as Node)) {
                        return;
                    }
                    setDragging(false);
                }}
                onDrop={(e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    setDragging(false);
                    if (progress !== null) {
                        return;
                    }
                    takeFile(e.dataTransfer.files?.[0] ?? null);
                }}
                className={cn(
                    'flex cursor-pointer flex-col items-center justify-center gap-2 rounded-lg border border-dashed px-4 py-8 text-center transition-colors',
                    dragging
                        ? 'border-primary bg-selected'
                        : 'border-muted-foreground/30 hover:border-muted-foreground/50 hover:bg-muted/40',
                    progress !== null && 'pointer-events-none opacity-60',
                )}
            >
                <FileUp className="size-6 text-muted-foreground" />
                <div className="space-y-1">
                    <p className="text-sm font-medium">
                        {dragging
                            ? 'Drop file to attach'
                            : 'Drop a file here, or click to choose'}
                    </p>
                    <p className="text-xs text-muted-foreground">
                        .zip / .rar / .SwxCF / .L5X / PLCopen XML, or pack .md ·
                        up to 40 MB
                    </p>
                </div>
                {file && (
                    <p className="max-w-full truncate text-sm text-foreground">
                        {file.name} ({size(file.size)})
                    </p>
                )}
                <input
                    ref={input}
                    type="file"
                    accept={PROGRAM_ACCEPT}
                    className="hidden"
                    onChange={(e) => {
                        takeFile(e.target.files?.[0] ?? null);
                        e.target.value = '';
                    }}
                />
            </div>
            <Textarea
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
                placeholder="What changed? (shown in the version list)"
                rows={2}
                maxLength={2000}
            />
            <div className="flex items-center gap-2">
                <Checkbox
                    id="program-activate"
                    checked={activate}
                    onCheckedChange={(v) => setActivate(v === true)}
                />
                <Label htmlFor="program-activate" className="font-normal">
                    Also make it the active program for chat &amp; ladder
                </Label>
            </div>
            {progress !== null && (
                <div className="space-y-1">
                    <p className="text-xs text-muted-foreground">
                        Uploading… {Math.round(progress * 100)} %
                    </p>
                    <div className="h-1.5 overflow-hidden rounded-full bg-muted">
                        <div
                            className="h-full bg-primary transition-[width]"
                            style={{ width: `${progress * 100}%` }}
                        />
                    </div>
                </div>
            )}
            {error && <p className="text-sm text-destructive-text">{error}</p>}
            <Button
                type="button"
                size="sm"
                disabled={!file || progress !== null}
                onClick={upload}
            >
                {progress !== null ? <Spinner /> : <FileUp />}
                Save program
            </Button>
        </div>
    );
}

function ImportSummary({
    summary,
}: {
    summary?: ProgramVersion['import_summary'];
}) {
    if (!summary) {
        return null;
    }
    const unsupported = Object.entries(summary.unsupported ?? {});

    return (
        <div className="space-y-1 text-xs text-muted-foreground">
            <p>
                {summary.blocks} blocks imported, {summary.exact} exact,{' '}
                {summary.decoded_mc7 ?? 0} decoded from machine code,{' '}
                {summary.approximate} approximate.
            </p>
            {unsupported.length > 0 && (
                <p>
                    Unsupported:{' '}
                    {unsupported
                        .map(([name, count]) => `${name} × ${count}`)
                        .join(', ')}
                </p>
            )}
            {(summary.changed_blocks?.length ?? 0) > 0 && (
                <p>Blocks changed: {summary.changed_blocks!.join(', ')}</p>
            )}
            {(summary.changed_rungs?.length ?? 0) > 0 && (
                <p>
                    Rungs changed:{' '}
                    {summary.changed_rungs!.slice(0, 24).join(', ')}
                </p>
            )}
            {(summary.changed_tags?.length ?? 0) > 0 && (
                <p>
                    Tags changed:{' '}
                    {summary.changed_tags!.slice(0, 24).join(', ')}
                </p>
            )}
            {summary.failed?.map((item) => (
                <p key={item.block}>
                    {item.block}: {item.checks.join('; ')}
                </p>
            ))}
            {summary.warnings?.map((item) => (
                <p key={`${item.block}-warning`}>
                    {item.block}: {item.warning}
                </p>
            ))}
        </div>
    );
}

function ResultNote({ result }: { result: ProgramResult }) {
    if (!result) {
        return null;
    }

    const switched = result.activated;

    return (
        <div className="space-y-1 rounded-md bg-muted p-3 text-sm">
            {result.version && (
                <p className="font-medium">
                    Saved as version {result.version.number}.
                    {result.version.changed.length
                        ? ` Changed: ${result.version.changed.join(', ')}.`
                        : ' No files differ from the program it replaced.'}
                </p>
            )}
            {result.detection && (
                <p>
                    Detected: {result.detection.label}
                    {result.detection.message
                        ? ` — ${result.detection.message}`
                        : ''}
                </p>
            )}
            {result.version?.convert_message && !result.detection?.message && (
                <p>{result.version.convert_message}</p>
            )}
            <ImportSummary summary={result.version?.import_summary} />
            {switched && (
                <p>
                    Chat and ladder for this PLC now use version{' '}
                    {switched.number}.
                </p>
            )}
            {!!result.skipped?.length && (
                <p className="text-muted-foreground">
                    Skipped (not program files): {result.skipped.join(', ')}
                </p>
            )}
            {switched?.ladder.errors.map((e) => (
                <p key={e} className="text-destructive-text">
                    Ladder: {e}
                </p>
            ))}
            {switched?.ladder.warnings.map((w) => (
                <p key={w} className="text-muted-foreground">
                    Ladder: {w}
                </p>
            ))}
        </div>
    );
}

function VersionRow({ plcId, v }: { plcId: string; v: ProgramVersion }) {
    const [busy, setBusy] = useState(false);

    function setActive() {
        if (
            !window.confirm(
                `Make version ${v.number} the active program for this PLC's chat and ladder?`,
            )
        ) {
            return;
        }

        setBusy(true);
        router.post(
            withRig(`${base(plcId)}/${encodeURIComponent(v.id)}/activate`),
            {},
            { preserveScroll: true, onFinish: () => setBusy(false) },
        );
    }

    const last = v.activations.at(-1);

    return (
        <li
            className={cn(
                'space-y-1.5 rounded-lg border p-3',
                v.active && 'border-primary bg-selected',
            )}
        >
            <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium">Version {v.number}</span>
                {v.active ? (
                    <Badge>Active</Badge>
                ) : (
                    <Badge variant="secondary">On record</Badge>
                )}
                {v.vendor && (
                    <Badge variant="outline">
                        {VENDOR_LABEL[v.vendor] ?? v.vendor}
                    </Badge>
                )}
                {v.has_logic_ir && <Badge variant="secondary">Logic IR</Badge>}
                <span className="ml-auto flex items-center gap-1">
                    <Button variant="ghost" size="sm" asChild>
                        <a
                            href={`${base(plcId)}/${encodeURIComponent(v.id)}/download`}
                        >
                            <Download />
                            Download
                        </a>
                    </Button>
                    {!v.active && (
                        <Button
                            variant="outline"
                            size="sm"
                            onClick={setActive}
                            disabled={busy}
                        >
                            {busy ? <Spinner /> : <Check />}
                            Make active
                        </Button>
                    )}
                </span>
            </div>
            <p className="text-xs text-muted-foreground">
                {when(v.uploaded_at)} · {v.uploaded_by}
                {v.file_name ? ` · ${v.file_name}` : ''}
                {v.format ? ` · ${v.format}` : ''} · {v.xml_files.length} XML,{' '}
                {v.pack_files.length} pack
                {(v.project_files?.length ?? 0) > 0
                    ? `, ${v.project_files!.length} project`
                    : ''}{' '}
                · {size(v.size_bytes)}
            </p>
            {v.convert_message && (
                <p className="text-xs text-muted-foreground">
                    {v.convert_message}
                </p>
            )}
            <ImportSummary summary={v.import_summary} />
            {v.notes && <p className="text-sm">{v.notes}</p>}
            <p className="text-xs text-muted-foreground">
                {v.changed.length
                    ? `Changed: ${v.changed.join(', ')}`
                    : 'Same files as the program it replaced'}
            </p>
            {last && (
                <p className="text-xs text-muted-foreground">
                    Last put in use {when(last.at)} by {last.by}
                </p>
            )}
        </li>
    );
}

function layoutBadgeVariant(
    source: string,
): 'secondary' | 'outline' | 'destructive' {
    if (source === 'approximate') {
        return 'destructive';
    }
    if (source === 'decoded_mc7') {
        return 'outline';
    }

    return 'secondary';
}

function layoutLabel(source: string): string {
    return source === 'decoded_mc7' ? 'decoded' : source;
}

const DECODED_MC7_NOTE =
    'Read from compiled code: network numbers and comments are not available. Export the block as source (.awl) for the full view.';

type BlockPayload = {
    block?: string;
    html?: string;
    height?: number;
    layout_source?: string;
    warning?: string;
    error?: string;
};

function ProgramBlocks({
    plcId,
    blocks,
    summary,
    jumpTarget = null,
}: {
    plcId: string;
    blocks: ProgramBlockSummary[];
    summary?: ProgramReportSummary | null;
    jumpTarget?: LadderJumpTarget | null;
}) {
    const [filter, setFilter] = useState('');
    const [selected, setSelected] = useState<string | null>(null);
    const [payload, setPayload] = useState<BlockPayload | null>(null);
    const [loading, setLoading] = useState(false);
    const previewRef = useRef<HTMLDivElement>(null);
    const scrollerRef = useRef<HTMLDivElement>(null);
    const pendingNetworkRef = useRef<number | null>(null);
    const { resolvedAppearance } = useAppearance();
    const dark = resolvedAppearance === 'dark';

    useEffect(() => {
        setSelected(null);
        setPayload(null);
        setFilter('');
        pendingNetworkRef.current = null;
    }, [plcId]);

    useEffect(() => {
        if (!jumpTarget?.block) {
            return;
        }
        const matchedKey =
            blocks.find(
                (b) =>
                    b.key === jumpTarget.block || b.name === jumpTarget.block,
            )?.key ?? jumpTarget.block;
        pendingNetworkRef.current = jumpTarget.network;
        if (matchedKey !== selected) {
            setSelected(matchedKey);
        } else if (jumpTarget.network != null && payload?.html) {
            const iframe = scrollerRef.current?.querySelector('iframe') ?? null;
            if (
                scrollIframeToNetwork(
                    iframe,
                    scrollerRef.current,
                    jumpTarget.network,
                    1,
                )
            ) {
                pendingNetworkRef.current = null;
            }
        }
        window.requestAnimationFrame(() => {
            previewRef.current?.scrollIntoView({
                behavior: 'smooth',
                block: 'nearest',
            });
        });
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [jumpTarget?.nonce]);

    // Load only the opened block's networks on demand from the per-block JSON endpoint.
    useEffect(() => {
        if (!selected) {
            setPayload(null);
            return;
        }
        const controller = new AbortController();
        setLoading(true);

        const params = new URLSearchParams({
            block: selected,
            dark: dark ? '1' : '0',
        });
        fetch(`${base(plcId)}/block?${params.toString()}`, {
            headers: { Accept: 'application/json' },
            signal: controller.signal,
        })
            .then(async (res) => {
                const body = (await res.json()) as BlockPayload & {
                    message?: string;
                };
                if (!res.ok) {
                    setPayload({
                        error:
                            body.message || body.error || `HTTP ${res.status}`,
                    });
                    return;
                }
                setPayload(body);
            })
            .catch((e: unknown) => {
                if (!controller.signal.aborted) {
                    setPayload({
                        error: e instanceof Error ? e.message : String(e),
                    });
                }
            })
            .finally(() => {
                if (!controller.signal.aborted) {
                    setLoading(false);
                }
            });

        return () => controller.abort();
    }, [plcId, selected, dark]);

    const q = filter.trim().toLowerCase();
    const visible = useMemo(() => {
        if (!q) {
            return blocks;
        }

        return blocks.filter(
            (b) =>
                b.key.toLowerCase().includes(q) ||
                b.name.toLowerCase().includes(q) ||
                b.kind.toLowerCase().includes(q) ||
                b.layout_source.toLowerCase().includes(q) ||
                layoutLabel(b.layout_source).toLowerCase().includes(q),
        );
    }, [blocks, q]);

    const openBlock = blocks.find((b) => b.key === selected) ?? null;
    const openLayoutSource =
        payload?.layout_source || openBlock?.layout_source || '';

    return (
        <div className="space-y-3">
            <div className="flex flex-wrap items-end justify-between gap-2">
                <div>
                    <h4 className="font-medium">
                        Blocks in the active program ({blocks.length})
                    </h4>
                    <p className="text-xs text-muted-foreground">
                        {summary
                            ? `${summary.rungs} networks · ${summary.ok} ok, ${summary.attention} attention, ${summary.failed} failed${summary.importer_version ? ` · reader v${summary.importer_version}` : ''}. Click a block to load its networks.`
                            : 'Click a block to load its networks on demand.'}
                    </p>
                </div>
                {blocks.length > 10 && (
                    <div className="relative w-full sm:w-64">
                        <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground" />
                        <Input
                            value={filter}
                            onChange={(e) => setFilter(e.target.value)}
                            placeholder="Filter blocks…"
                            className="h-8 pl-8 text-xs"
                            aria-label="Filter program blocks"
                        />
                    </div>
                )}
            </div>

            <div className="max-h-72 overflow-y-auto rounded-lg border">
                <table className="w-full text-left text-xs">
                    <thead className="sticky top-0 bg-muted/95 text-muted-foreground backdrop-blur">
                        <tr>
                            <th className="px-3 py-2 font-medium">Block</th>
                            <th className="px-3 py-2 font-medium">Kind</th>
                            <th className="px-3 py-2 font-medium">Layout</th>
                            <th className="px-3 py-2 text-right font-medium">
                                Networks
                            </th>
                        </tr>
                    </thead>
                    <tbody className="divide-y">
                        {visible.length === 0 ? (
                            <tr>
                                <td
                                    colSpan={4}
                                    className="px-3 py-4 text-center text-muted-foreground"
                                >
                                    No blocks match “{filter.trim()}”.
                                </td>
                            </tr>
                        ) : (
                            visible.map((b) => {
                                const active = selected === b.key;

                                return (
                                    <tr
                                        key={b.key}
                                        onClick={() =>
                                            setSelected(active ? null : b.key)
                                        }
                                        className={cn(
                                            'cursor-pointer transition-colors hover:bg-muted/50',
                                            active &&
                                                'bg-primary/10 dark:bg-selected',
                                        )}
                                    >
                                        <td className="px-3 py-1.5 font-mono font-medium">
                                            {b.name}
                                            {b.name !== b.key && (
                                                <span className="ml-1.5 font-normal text-muted-foreground">
                                                    ({b.key})
                                                </span>
                                            )}
                                        </td>
                                        <td className="px-3 py-1.5">
                                            {b.kind ? (
                                                <Badge
                                                    variant="outline"
                                                    className="font-mono text-[10px]"
                                                >
                                                    {b.kind}
                                                </Badge>
                                            ) : (
                                                '—'
                                            )}
                                        </td>
                                        <td className="px-3 py-1.5">
                                            {b.layout_source ? (
                                                <Badge
                                                    variant={layoutBadgeVariant(
                                                        b.layout_source,
                                                    )}
                                                    className="font-mono text-[10px]"
                                                >
                                                    {layoutLabel(
                                                        b.layout_source,
                                                    )}
                                                </Badge>
                                            ) : (
                                                '—'
                                            )}
                                        </td>
                                        <td className="px-3 py-1.5 text-right font-mono tabular-nums">
                                            {b.networks}
                                        </td>
                                    </tr>
                                );
                            })
                        )}
                    </tbody>
                </table>
            </div>

            {openBlock && (
                <div
                    ref={previewRef}
                    className="space-y-2 rounded-lg border bg-muted/20 p-3"
                >
                    <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-sm font-semibold">
                            {openBlock.name}
                        </span>
                        {openBlock.kind && (
                            <Badge variant="outline" className="font-mono">
                                {openBlock.kind}
                            </Badge>
                        )}
                        <span className="text-xs text-muted-foreground">
                            {openBlock.networks} networks
                        </span>
                        {loading && <Spinner />}
                        <div className="ml-auto flex items-center gap-1">
                            <Button
                                type="button"
                                size="sm"
                                variant="ghost"
                                className="size-7 p-0"
                                title="Close block preview"
                                onClick={() => setSelected(null)}
                            >
                                <X className="size-4" />
                            </Button>
                        </div>
                    </div>

                    {openLayoutSource === 'approximate' && (
                        <p className="rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-1.5 text-xs text-amber-950 dark:text-amber-100">
                            Approximate layout: some rungs could not be read
                            exactly. SlicBot should not cite these rung numbers
                            as exact.
                        </p>
                    )}

                    {openLayoutSource === 'decoded_mc7' && (
                        <p className="rounded-md border border-sky-500/40 bg-sky-500/10 px-3 py-1.5 text-xs text-sky-950 dark:text-sky-100">
                            {DECODED_MC7_NOTE}
                        </p>
                    )}

                    {payload?.warning && (
                        <p className="rounded-md border border-violet-500/40 bg-violet-500/10 px-3 py-1.5 text-xs">
                            {payload.warning}
                        </p>
                    )}

                    {payload?.error ? (
                        <p className="text-sm text-destructive-text">
                            {payload.error}
                        </p>
                    ) : payload?.html ? (
                        <div
                            ref={scrollerRef}
                            className={cn(
                                'max-h-[65vh] overflow-auto rounded-md border border-border bg-background',
                            )}
                        >
                            <iframe
                                title={`Block ${openBlock.name}`}
                                srcDoc={payload.html}
                                sandbox="allow-same-origin"
                                onLoad={(e) => {
                                    const net = pendingNetworkRef.current;
                                    if (net == null) {
                                        return;
                                    }
                                    if (
                                        scrollIframeToNetwork(
                                            e.currentTarget,
                                            scrollerRef.current,
                                            net,
                                            1,
                                        )
                                    ) {
                                        pendingNetworkRef.current = null;
                                    }
                                }}
                                className="block w-full border-0 bg-transparent"
                                style={{
                                    height: Math.max(
                                        240,
                                        payload.height ?? 420,
                                    ),
                                }}
                            />
                        </div>
                    ) : (
                        <p className="flex items-center gap-2 py-2 text-xs text-muted-foreground">
                            <Spinner /> Loading {openBlock.name}…
                        </p>
                    )}
                </div>
            )}
        </div>
    );
}

/** TEMPORARY: move all programs, tag list and tag notes for one PLC to a deleted folder. */
function DeleteAllProgramsButton({
    plcId,
    plcLabel,
}: {
    plcId: string;
    plcLabel: string;
}) {
    const [open, setOpen] = useState(false);
    const [password, setPassword] = useState('');
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState<string | null>(null);

    const close = () => {
        if (busy) {
            return;
        }
        setOpen(false);
        setPassword('');
        setError(null);
    };

    const submit = async () => {
        setBusy(true);
        setError(null);
        try {
            await sendJson('POST', `${base(plcId)}/delete-all`, { password });
            setOpen(false);
            setPassword('');
            router.reload();
        } catch (e) {
            setError(e instanceof Error ? e.message : String(e));
        } finally {
            setBusy(false);
        }
    };

    return (
        <>
            <div className="flex items-center gap-1.5">
                <Badge variant="outline" className="text-[10px] font-normal">
                    Temporary
                </Badge>
                <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="text-destructive-text hover:text-destructive-text"
                    onClick={() => {
                        setPassword('');
                        setError(null);
                        setOpen(true);
                    }}
                >
                    <Trash2 />
                    Delete all
                </Button>
            </div>
            <Dialog open={open} onOpenChange={(next) => !next && close()}>
                <DialogContent>
                    <DialogHeader>
                        <DialogTitle>Delete all programs</DialogTitle>
                        <DialogDescription>
                            Delete all programs, the tag list and tag notes for{' '}
                            {plcLabel}? They are moved to a deleted folder and
                            an administrator can restore them. This does not
                            touch the PLC.
                        </DialogDescription>
                    </DialogHeader>
                    <form
                        className="space-y-3"
                        onSubmit={(e) => {
                            e.preventDefault();
                            void submit();
                        }}
                    >
                        <div className="space-y-1">
                            <Label htmlFor={`delete-all-pw-${plcId}`}>
                                Your portal password
                            </Label>
                            <Input
                                id={`delete-all-pw-${plcId}`}
                                type="password"
                                autoComplete="current-password"
                                autoFocus
                                value={password}
                                onChange={(e) => setPassword(e.target.value)}
                                disabled={busy}
                            />
                        </div>
                        {error && (
                            <p
                                className="text-sm text-destructive-text"
                                role="alert"
                            >
                                {error}
                            </p>
                        )}
                        <DialogFooter>
                            <Button
                                type="button"
                                variant="outline"
                                disabled={busy}
                                onClick={close}
                            >
                                Cancel
                            </Button>
                            <Button
                                type="submit"
                                variant="destructive"
                                disabled={busy || !password}
                            >
                                {busy && <Spinner />}
                                Delete all
                            </Button>
                        </DialogFooter>
                    </form>
                </DialogContent>
            </Dialog>
        </>
    );
}

function PlcProgramPanel({
    plcId,
    plcLabel,
    data,
    result,
}: {
    plcId: string;
    plcLabel: string;
    data: ProgramsData;
    result: ProgramResult;
}) {
    const [adding, setAdding] = useState(false);
    const [jumpTarget, setJumpTarget] = useState<LadderJumpTarget | null>(null);
    const versions = data.versions ?? [];
    const active = versions.find((v) => v.active);
    const pack = data.pack ?? 'TPC';

    useEffect(() => {
        setJumpTarget(null);
    }, [plcId]);

    useEffect(() => {
        if (result?.version) {
            setAdding(false);
        }
    }, [result]);

    return (
        <section className="space-y-4 rounded-xl border bg-card p-4 shadow-sm">
            <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="space-y-1">
                    <h3 className="text-base font-semibold">{plcLabel}</h3>
                    <p className="text-sm text-muted-foreground">
                        Programs for this PLC only — chat and ladder use the
                        active one.
                    </p>
                </div>
                <Button
                    type="button"
                    size="sm"
                    variant={adding ? 'secondary' : 'default'}
                    onClick={() => setAdding((v) => !v)}
                >
                    <Plus />
                    {adding ? 'Hide add form' : 'Add a new program'}
                </Button>
            </div>

            <div className="rounded-lg border bg-muted/40 p-4">
                <p className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
                    Currently using
                </p>
                <div className="mt-1 flex flex-wrap items-center gap-2">
                    {active ? (
                        <>
                            <p className="text-lg font-semibold">
                                Version {active.number}
                            </p>
                            <Badge>Active for chat &amp; ladder</Badge>
                            {active.vendor && (
                                <Badge variant="outline">
                                    {VENDOR_LABEL[active.vendor] ??
                                        active.vendor}
                                </Badge>
                            )}
                            {active.has_logic_ir && (
                                <Badge variant="secondary">Logic IR</Badge>
                            )}
                        </>
                    ) : (
                        <p className="text-lg font-semibold">No program yet</p>
                    )}
                </div>
                {active ? (
                    <p className="mt-1 text-sm text-muted-foreground">
                        {active.file_name || active.label}
                        {active.format ? ` · ${active.format}` : ''}
                        {active.uploaded_at
                            ? ` · saved ${when(active.uploaded_at)}`
                            : ''}
                        {active.convert_message
                            ? ` · ${active.convert_message}`
                            : ''}
                    </p>
                ) : (
                    <p className="mt-1 text-sm text-muted-foreground">
                        Add a program below, then make it active for chat and
                        ladder.
                    </p>
                )}
                <div className="mt-3">
                    <Button variant="ghost" size="sm" asChild>
                        <a href={`${base(plcId)}/template/download`}>
                            <Download />
                            Download starter template
                        </a>
                    </Button>
                </div>
            </div>

            {adding && (
                <Uploader
                    plcId={plcId}
                    pack={pack}
                    onDone={() => setAdding(false)}
                />
            )}

            <ResultNote result={result} />

            {data.has_program && data.rig_id && (
                <PlcSymbolSearch
                    rigId={data.rig_id}
                    plcId={plcId}
                    onOpenUse={(block, network) =>
                        setJumpTarget({ block, network, nonce: Date.now() })
                    }
                />
            )}

            {(data.blocks?.length ?? 0) > 0 && (
                <ProgramBlocks
                    plcId={plcId}
                    blocks={data.blocks!}
                    summary={data.report_summary}
                    jumpTarget={jumpTarget}
                />
            )}

            <div className="space-y-3">
                <div className="flex flex-wrap items-start justify-between gap-2">
                    <div>
                        <h4 className="font-medium">
                            Pick which program is active
                        </h4>
                        <p className="text-sm text-muted-foreground">
                            {versions.length
                                ? 'Only one can be active. The others stay on record for this PLC.'
                                : 'No programs on record for this PLC yet.'}
                        </p>
                    </div>
                    <DeleteAllProgramsButton
                        plcId={plcId}
                        plcLabel={plcLabel}
                    />
                </div>
                {versions.length ? (
                    <ul className="space-y-2">
                        {versions.map((v) => (
                            <VersionRow key={v.id} plcId={plcId} v={v} />
                        ))}
                    </ul>
                ) : (
                    !adding && (
                        <Button
                            type="button"
                            size="sm"
                            onClick={() => setAdding(true)}
                        >
                            <Plus />
                            Add the first program
                        </Button>
                    )
                )}
            </div>
        </section>
    );
}

function matchesQuery(haystack: string, query: string): boolean {
    return haystack.toLowerCase().includes(query);
}

/** Pick a rig, then a PLC; see current program, add versions, and choose the active one. */
export function ProgramVersions({
    rigs,
    rigId,
    plcId,
    data,
    result,
}: {
    rigs: Rig[];
    rigId: string | null;
    plcId: string | null;
    data: ProgramsData | null;
    result: ProgramResult;
}) {
    const [search, setSearch] = useState('');
    const withPlcs = useMemo(() => rigs.filter((r) => r.plcs.length), [rigs]);
    const plc = rigs.flatMap((r) => r.plcs).find((p) => p.id === plcId);
    const selectedRigId = rigId || plc?.rig_id || data?.rig_id || null;
    const selectedRig = withPlcs.find((r) => r.id === selectedRigId) ?? null;
    const q = search.trim().toLowerCase();

    const filteredRigs = useMemo(() => {
        if (!q) {
            return withPlcs;
        }

        return withPlcs.filter(
            (rig) =>
                matchesQuery(rig.name, q) ||
                matchesQuery(rig.id, q) ||
                matchesQuery(rig.site ?? '', q) ||
                rig.plcs.some(
                    (p) =>
                        matchesQuery(p.name, q) ||
                        matchesQuery(p.equipment ?? '', q) ||
                        matchesQuery(p.host ?? '', q),
                ),
        );
    }, [withPlcs, q]);

    const filteredPlcs = useMemo(() => {
        if (!selectedRig) {
            return [];
        }

        if (!q) {
            return selectedRig.plcs;
        }

        const rigMatched =
            matchesQuery(selectedRig.name, q) ||
            matchesQuery(selectedRig.id, q) ||
            matchesQuery(selectedRig.site ?? '', q);

        if (rigMatched) {
            return selectedRig.plcs;
        }

        return selectedRig.plcs.filter(
            (p) =>
                matchesQuery(p.name, q) ||
                matchesQuery(p.equipment ?? '', q) ||
                matchesQuery(p.host ?? '', q),
        );
    }, [selectedRig, q]);

    // One PLC on the rig → open it without an extra click.
    useEffect(() => {
        if (!selectedRig || plcId || selectedRig.plcs.length !== 1) {
            return;
        }

        go({ rig: selectedRig.id, plc: selectedRig.plcs[0].id });
    }, [selectedRig, plcId]);

    if (!withPlcs.length) {
        return (
            <p className="text-sm text-muted-foreground">
                Add a PLC under Rig Management first.
            </p>
        );
    }

    const plcLabel = plc?.name ?? data?.plc_name ?? plcId ?? 'PLC';

    return (
        <div className="space-y-4">
            <div className="relative max-w-md">
                <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
                <Input
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                    placeholder="Search rigs or PLCs…"
                    className="pl-9"
                    aria-label="Search rigs or PLCs"
                />
            </div>

            <section className="space-y-2">
                <h3 className="text-sm font-medium">1. Pick a rig</h3>
                {filteredRigs.length ? (
                    <div className="flex flex-wrap gap-2">
                        {filteredRigs.map((rig) => (
                            <Button
                                key={rig.id}
                                type="button"
                                size="sm"
                                variant={
                                    rig.id === selectedRigId
                                        ? 'default'
                                        : 'outline'
                                }
                                className={cn(
                                    rig.id === selectedRigId && 'shadow',
                                )}
                                onClick={() =>
                                    go({
                                        rig: rig.id,
                                        plc:
                                            rig.plcs.length === 1
                                                ? rig.plcs[0].id
                                                : plc?.rig_id === rig.id
                                                  ? plc.id
                                                  : null,
                                    })
                                }
                            >
                                <StatusDot online={rig.plc_online > 0} />
                                {rig.name}
                                <span className="text-xs tabular-nums opacity-70">
                                    {rig.plc_online}/{rig.plc_total}
                                </span>
                            </Button>
                        ))}
                    </div>
                ) : (
                    <p className="text-sm text-muted-foreground">
                        No rigs match “{search.trim()}”.
                    </p>
                )}
            </section>

            {selectedRig && (
                <section className="space-y-2">
                    <h3 className="text-sm font-medium">
                        2. Pick a PLC on {selectedRig.name}
                    </h3>
                    {filteredPlcs.length ? (
                        <div className="flex flex-wrap gap-2">
                            {filteredPlcs.map((p) => (
                                <Button
                                    key={p.id}
                                    type="button"
                                    size="sm"
                                    variant={
                                        p.id === plcId ? 'default' : 'outline'
                                    }
                                    className={cn(p.id === plcId && 'shadow')}
                                    onClick={() =>
                                        go({
                                            rig: selectedRig.id,
                                            plc: p.id,
                                        })
                                    }
                                >
                                    <StatusDot online={p.online} />
                                    {p.name}
                                    {p.equipment ? (
                                        <span className="max-w-[10rem] truncate text-xs opacity-70">
                                            {p.equipment}
                                        </span>
                                    ) : null}
                                </Button>
                            ))}
                        </div>
                    ) : (
                        <p className="text-sm text-muted-foreground">
                            No PLCs on {selectedRig.name} match “{search.trim()}
                            ”.
                        </p>
                    )}
                </section>
            )}

            {!selectedRigId && (
                <p className="text-sm text-muted-foreground">
                    Choose a rig to see its PLCs.
                </p>
            )}

            {selectedRig && !plcId && filteredPlcs.length > 1 && (
                <p className="text-sm text-muted-foreground">
                    Choose a PLC to see the program in use, add a new one, and
                    pick which version is active.
                </p>
            )}

            {plcId && data?.error && (
                <p className="text-sm text-destructive-text">{data.error}</p>
            )}

            {plcId && data && !data.error && (
                <PlcProgramPanel
                    plcId={plcId}
                    plcLabel={
                        plc?.equipment
                            ? `${plcLabel} · ${plc.equipment}`
                            : plcLabel
                    }
                    data={data}
                    result={result}
                />
            )}
        </div>
    );
}
