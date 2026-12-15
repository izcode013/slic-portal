import { Maximize2, Minimize2, Shrink, ZoomIn, ZoomOut } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Spinner } from '@/components/ui/spinner';
import { useAppearance } from '@/hooks/use-appearance';
import { localTime, rigParam } from '@/lib/http';
import { cn } from '@/lib/utils';
import { ladder as ladderRoute } from '@/routes/rigs';

type LadderView = 'readable' | 'grid';

type BlockOpt = {
    id: string;
    label: string;
    layout_source?: string | null;
    warning?: string | null;
};

type Ladder = {
    html?: string;
    height?: number;
    time?: string | null;
    matched?: number;
    program?: { has_program: boolean; label: string; format?: string };
    blocks?: BlockOpt[];
    block?: string;
    error?: string | null;
    offline?: boolean;
    /** Selected block — returned once Claude adds them to the ladder JSON. */
    layout_source?: string | null;
    warning?: string | null;
    view?: LadderView;
};

function blockStoreKey(plcId: string): string {
    return `slic.ladder.block.${plcId}`;
}

function viewStoreKey(plcId: string): string {
    return `slic.ladder.view.${plcId}`;
}

function savedBlock(plcId: string, options: BlockOpt[]): string {
    if (!options.length) {
        return '';
    }
    const saved = localStorage.getItem(blockStoreKey(plcId));
    return options.find((b) => b.id === saved)?.id ?? options[0].id;
}

function savedView(plcId: string): LadderView {
    const saved = localStorage.getItem(viewStoreKey(plcId));
    return saved === 'grid' ? 'grid' : 'readable';
}

function blockMeta(
    ladder: Ladder | null,
    blockId: string,
): { layout_source?: string | null; warning?: string | null } {
    const fromList = ladder?.blocks?.find((b) => b.id === blockId);
    return {
        layout_source: ladder?.layout_source ?? fromList?.layout_source ?? null,
        warning: ladder?.warning ?? fromList?.warning ?? null,
    };
}

/** Ladder for one PLC; block tabs come from that PLC's program (Proficy LD or TIA sheets). */
export function PlcLadder({
    rigId,
    plcId,
    tick,
    reload = 0,
}: {
    rigId: string;
    plcId: string;
    tick?: string | null;
    reload?: number;
}) {
    const [blocks, setBlocks] = useState<BlockOpt[]>([]);
    const [block, setBlock] = useState<string>('');
    const [view, setView] = useState<LadderView>(() => savedView(plcId));
    const [ladder, setLadder] = useState<Ladder | null>(null);
    const [loading, setLoading] = useState(false);
    const [zoom, setZoom] = useState(1);
    const [fullscreen, setFullscreen] = useState(false);
    const panelRef = useRef<HTMLDivElement>(null);
    const scrollRef = useRef<HTMLDivElement>(null);
    const { resolvedAppearance } = useAppearance();
    const dark = resolvedAppearance === 'dark';

    // Reset when switching PLCs so ECS LAB tabs never stick on a Proficy PLC.
    useEffect(() => {
        setBlocks([]);
        setBlock('');
        setLadder(null);
        setZoom(1);
        setView(savedView(plcId));
        setFullscreen(false);
    }, [plcId]);

    useEffect(() => {
        const controller = new AbortController();
        setLoading(true);

        fetch(
            ladderRoute.url(
                { rig: rigParam(rigId), plc: plcId },
                {
                    query: {
                        ...(block ? { block } : {}),
                        dark: dark ? 1 : 0,
                        // Forwarded once Claude accepts view=readable|grid.
                        view,
                    },
                },
            ),
            {
                headers: { Accept: 'application/json' },
                signal: controller.signal,
            },
        )
            .then(async (res) => {
                const body = (await res.json()) as Ladder & {
                    message?: string;
                    errors?: Record<string, string[]>;
                };

                if (!res.ok) {
                    const fromField = body.errors?.block?.[0];
                    setLadder({
                        error:
                            fromField ||
                            body.message ||
                            body.error ||
                            `HTTP ${res.status}`,
                        blocks: body.blocks,
                    });
                    if (body.blocks?.length) {
                        setBlocks(body.blocks);
                    }
                    return;
                }

                const nextBlocks = body.blocks?.length ? body.blocks : blocks;
                if (body.blocks?.length) {
                    setBlocks(body.blocks);
                }

                const nextBlock =
                    (body.block &&
                        nextBlocks.some((b) => b.id === body.block) &&
                        body.block) ||
                    savedBlock(plcId, nextBlocks);
                if (nextBlock && nextBlock !== block) {
                    setBlock(nextBlock);
                    localStorage.setItem(blockStoreKey(plcId), nextBlock);
                }

                setLadder(body);
            })
            .catch((e: unknown) => {
                if (!controller.signal.aborted) {
                    setLadder({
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
        // Intentionally omit `blocks` from deps — only refetch on block/plc/tick/theme/view.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [block, dark, tick, rigId, plcId, reload, view]);

    useEffect(() => {
        if (!fullscreen) {
            return;
        }
        const onKey = (e: KeyboardEvent) => {
            if (e.key === 'Escape') {
                setFullscreen(false);
            }
        };
        window.addEventListener('keydown', onKey);
        return () => window.removeEventListener('keydown', onKey);
    }, [fullscreen]);

    const pick = (id: string) => {
        setBlock(id);
        localStorage.setItem(blockStoreKey(plcId), id);
        setZoom(1);
    };

    const pickView = (next: LadderView) => {
        setView(next);
        localStorage.setItem(viewStoreKey(plcId), next);
        setZoom(1);
    };

    const fitWidth = () => {
        const scroller = scrollRef.current;
        const iframe = scroller?.querySelector('iframe');
        if (!scroller || !iframe) {
            setZoom(1);
            return;
        }
        const docWidth =
            iframe.contentDocument?.documentElement?.scrollWidth ||
            iframe.scrollWidth ||
            0;
        const avail = scroller.clientWidth - 8;
        if (docWidth > 0 && avail > 0) {
            setZoom(Math.min(1, Math.max(0.35, avail / docWidth)));
        } else {
            setZoom(1);
        }
    };

    const tabs = blocks.length > 0 ? blocks : ladder?.blocks || [];
    const meta = blockMeta(ladder, block);
    const approximate = meta.layout_source === 'approximate';
    const warning = (meta.warning || '').trim();
    const baseHeight = ladder?.height ?? 400;
    const frameHeight = Math.max(240, Math.round(baseHeight * zoom));

    return (
        <div
            ref={panelRef}
            className={cn(
                'flex flex-col gap-2 rounded-xl border bg-card',
                dark ? 'border-border/80 bg-zinc-950' : 'bg-card',
                fullscreen &&
                    'fixed inset-3 z-50 gap-3 p-3 shadow-2xl sm:inset-6',
            )}
        >
            <div className="flex min-h-0 flex-1 items-stretch gap-3 p-2 sm:p-3">
                <div
                    role="tablist"
                    aria-label="Program block"
                    aria-orientation="vertical"
                    className="flex w-48 shrink-0 flex-col gap-1 overflow-y-auto rounded-lg bg-muted p-1 sm:w-52"
                >
                    {tabs.map((b) => {
                        const approx = b.layout_source === 'approximate';
                        const warn = Boolean(b.warning);
                        return (
                            <button
                                key={b.id}
                                type="button"
                                role="tab"
                                aria-selected={block === b.id}
                                onClick={() => pick(b.id)}
                                className={cn(
                                    'relative w-full truncate rounded-md px-3 py-1.5 text-left font-mono text-xs font-medium transition-colors',
                                    block === b.id
                                        ? 'bg-primary text-primary-foreground shadow-sm'
                                        : 'text-muted-foreground hover:bg-background/60 hover:text-foreground',
                                )}
                                title={
                                    b.warning ||
                                    (approx ? 'Approximate layout' : b.label)
                                }
                            >
                                {b.label}
                                {(approx || warn) && (
                                    <span
                                        className={cn(
                                            'absolute top-1.5 right-1.5 size-1.5 rounded-full',
                                            approx
                                                ? 'bg-amber-500'
                                                : 'bg-violet-500',
                                        )}
                                    />
                                )}
                            </button>
                        );
                    })}
                </div>

                <div className="flex min-w-0 flex-1 flex-col gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                        <div
                            role="group"
                            aria-label="Ladder view"
                            className="flex rounded-md border p-0.5"
                        >
                            <Button
                                type="button"
                                size="sm"
                                variant={
                                    view === 'readable' ? 'default' : 'ghost'
                                }
                                className="h-7 px-2 text-xs"
                                title="SLIC readable template (when the API supports view=readable)"
                                onClick={() => pickView('readable')}
                            >
                                Readable
                            </Button>
                            <Button
                                type="button"
                                size="sm"
                                variant={view === 'grid' ? 'default' : 'ghost'}
                                className="h-7 px-2 text-xs"
                                title="Vendor grid (raw stored positions)"
                                onClick={() => pickView('grid')}
                            >
                                Vendor grid
                            </Button>
                        </div>

                        <div className="flex items-center gap-1">
                            <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                className="size-7 p-0"
                                title="Zoom out"
                                onClick={() =>
                                    setZoom((z) =>
                                        Math.max(
                                            0.35,
                                            Math.round((z - 0.1) * 10) / 10,
                                        ),
                                    )
                                }
                            >
                                <ZoomOut className="size-3.5" />
                            </Button>
                            <span className="w-10 text-center font-mono text-xs text-muted-foreground tabular-nums">
                                {Math.round(zoom * 100)}%
                            </span>
                            <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                className="size-7 p-0"
                                title="Zoom in"
                                onClick={() =>
                                    setZoom((z) =>
                                        Math.min(
                                            2,
                                            Math.round((z + 0.1) * 10) / 10,
                                        ),
                                    )
                                }
                            >
                                <ZoomIn className="size-3.5" />
                            </Button>
                            <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                className="h-7 px-2 text-xs"
                                title="Fit ladder width to the panel"
                                onClick={fitWidth}
                            >
                                <Shrink className="size-3.5" />
                                Fit
                            </Button>
                        </div>

                        <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            className="ml-auto size-7 p-0"
                            title={
                                fullscreen
                                    ? 'Exit full screen (Esc)'
                                    : 'Full screen'
                            }
                            onClick={() => setFullscreen((f) => !f)}
                        >
                            {fullscreen ? (
                                <Minimize2 className="size-3.5" />
                            ) : (
                                <Maximize2 className="size-3.5" />
                            )}
                        </Button>
                    </div>

                    <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                        {ladder?.offline && (
                            <span>Offline · monitors blank</span>
                        )}
                        {ladder?.time && <span>{localTime(ladder.time)}</span>}
                        {loading && <Spinner />}
                        <span className="text-[11px]">
                            View: {view}
                            {ladder?.view && ladder.view !== view
                                ? ` (API: ${ladder.view})`
                                : view === 'readable'
                                  ? ' · readable drawing when the API supports it'
                                  : ''}
                        </span>
                    </div>

                    {approximate && (
                        <p className="rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm text-amber-950 dark:text-amber-100">
                            Approximate layout: some rungs could not be read
                            exactly. SlicBot should not cite these rung numbers
                            as exact.
                        </p>
                    )}
                    {warning && (
                        <p className="rounded-md border border-violet-500/40 bg-violet-500/10 px-3 py-2 text-sm text-violet-950 dark:text-violet-100">
                            {warning}
                        </p>
                    )}

                    {!ladder ? (
                        <p className="flex items-center gap-2 py-2 text-sm text-muted-foreground">
                            <Spinner /> Drawing the ladder…
                        </p>
                    ) : ladder.error ? (
                        <p className="py-2 text-sm text-destructive">
                            {ladder.error}
                        </p>
                    ) : (
                        <>
                            {ladder.matched === 0 && (
                                <p className="text-xs text-muted-foreground">
                                    None of this program&apos;s tags were read
                                    from this PLC, so the monitor values are
                                    blank.
                                </p>
                            )}
                            <div
                                ref={scrollRef}
                                className={cn(
                                    'ladder-frame min-h-0 flex-1 overflow-auto rounded-md border',
                                    dark
                                        ? 'border-zinc-700 bg-zinc-900'
                                        : 'border-border bg-muted/40',
                                    fullscreen && 'min-h-[70vh]',
                                )}
                            >
                                <div
                                    className="origin-top-left"
                                    style={{
                                        width: `${100 / zoom}%`,
                                        transform: `scale(${zoom})`,
                                        transformOrigin: 'top left',
                                    }}
                                >
                                    <iframe
                                        title={`Ladder logic, ${tabs.find((b) => b.id === block)?.label ?? block}`}
                                        srcDoc={ladder.html}
                                        sandbox=""
                                        className="block w-full border-0 bg-transparent"
                                        style={{ height: frameHeight }}
                                    />
                                </div>
                            </div>
                        </>
                    )}
                </div>
            </div>
        </div>
    );
}
