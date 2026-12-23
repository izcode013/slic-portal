import {
    AlertTriangle,
    ChevronDown,
    ChevronUp,
    Maximize2,
    Minimize2,
    Search,
    Shrink,
    X,
    ZoomIn,
    ZoomOut,
} from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import {
    type MatchingBlock,
    type SymbolSearchEntry,
    type SymbolSearchResponse,
} from '@/components/rig/plc-symbol-search';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Spinner } from '@/components/ui/spinner';
import { useAppearance } from '@/hooks/use-appearance';
import { localTime, rigParam } from '@/lib/http';
import {
    clampLadderZoom,
    clearIframeNetworkHighlights,
    LADDER_ZOOM_MAX,
    LADDER_ZOOM_MIN,
    findHitInNetwork,
    focusLadderFindHit,
    highlightIframeNetworks,
    type LadderFind,
    ladderFindFor,
    postLadderFind,
    postLadderZoom,
    scrollIframeToNetwork,
} from '@/lib/ladder-scroll';
import { cn } from '@/lib/utils';
import { ladder as ladderRoute } from '@/routes/rigs';

export type LadderJumpTarget = {
    block: string;
    network: number | null;
    nonce: number;
    search?: SymbolSearchResponse | null;
    symbol?: SymbolSearchEntry | null;
    /** Pre-fill the symbol search box and auto-pick the exact match if unambiguous. */
    searchQuery?: string | null;
};

const SYMBOL_SEARCH_MIN_CHARS = 2;
const SYMBOL_SEARCH_DEBOUNCE_MS = 300;
const LIVE_POLL_MS = 2000;
const LIVE_BACKOFF_MS = [2000, 4000, 8000, 30000] as const;

type LiveValuesPayload = {
    configured?: boolean;
    ok?: boolean;
    no_data?: boolean;
    stale?: boolean;
    time_ms?: number | null;
    age_s?: number | null;
    values?: Record<string, number | boolean | string | null>;
    error?: string | null;
};

function symbolSearchUrl(rigId: string, plcId: string, query: string): string {
    const base = `/rigs/${rigParam(rigId)}/plcs/${encodeURIComponent(plcId)}/program/search`;

    return `${base}?q=${encodeURIComponent(query)}`;
}

/** items must be 0 or 1 only — never other query text. */
function liveValuesUrl(rigId: string, plcId: string, items: 0 | 1 = 0): string {
    const base = `/rigs/${rigParam(rigId)}/plcs/${encodeURIComponent(plcId)}/live-values`;

    return items === 1 ? `${base}?items=1` : `${base}?items=0`;
}

/** Push the latest live-values payload into the ladder iframe only. */
function postLiveToIframe(
    iframe: HTMLIFrameElement | null | undefined,
    payload: LiveValuesPayload,
): void {
    const win = iframe?.contentWindow;
    if (!win) {
        return;
    }
    win.postMessage({ type: 'slic-live', ...payload }, '*');
}

/** Per-symbol block summary; falls back to grouping uses[] for bare-address entries. */
function blocksForSymbol(entry: SymbolSearchEntry): MatchingBlock[] {
    if (Array.isArray(entry.blocks)) {
        return entry.blocks;
    }
    const byBlock = new Map<string, MatchingBlock>();
    for (const u of entry.uses ?? []) {
        let row = byBlock.get(u.block);
        if (!row) {
            row = {
                block: u.block,
                block_name: u.block_name,
                networks: [],
                count: 0,
            };
            byBlock.set(u.block, row);
        }
        row.count += 1;
        if (u.network != null && !row.networks.includes(u.network)) {
            row.networks.push(u.network);
        }
    }

    return Array.from(byBlock.values());
}

function symbolUseCount(entry: SymbolSearchEntry): number {
    return entry.use_count ?? entry.uses?.length ?? 0;
}

function symbolChipLabel(entry: SymbolSearchEntry): string {
    if (entry.name && entry.address) {
        return `${entry.name} · ${entry.address}`;
    }

    return entry.name || entry.address || '(symbol)';
}

/** Network chips shown per matching block before "+N" folds the rest away. */
const MATCH_NETS_SHOWN = 8;

type BlockOpt = {
    id: string;
    label: string;
    key?: string;
    name?: string;
    layout_source?: string | null;
    warning?: string | null;
};

/** Split a block option into its key (e.g. FB30) and name (e.g. AutoDriller). */
function blockParts(
    b: BlockOpt,
    fallbackName?: string,
): { key: string; name: string; full: string } {
    const key = (b.key ?? b.id ?? '').trim();
    const rawName = (b.name ?? b.label ?? fallbackName ?? '').trim();
    const name = rawName && rawName !== key ? rawName : '';
    const full = key && name ? `${key} ${name}` : key || name || '—';

    return { key, name, full };
}

function BlockTitle({
    blockKey,
    name,
    selected = false,
}: {
    blockKey: string;
    name: string;
    selected?: boolean;
}) {
    if (blockKey && name) {
        return (
            <span className="flex min-w-0 items-baseline gap-1.5">
                <span
                    className={cn(
                        'shrink-0 font-mono',
                        selected
                            ? 'text-primary-foreground/80'
                            : 'text-muted-foreground',
                    )}
                >
                    {blockKey}
                </span>
                <span className="min-w-0 truncate">{name}</span>
            </span>
        );
    }

    return (
        <span className={cn('block min-w-0 truncate', blockKey && 'font-mono')}>
            {blockKey || name || '—'}
        </span>
    );
}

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
};

function blockStoreKey(plcId: string): string {
    return `slic.ladder.block.${plcId}`;
}

function savedBlock(plcId: string, options: BlockOpt[]): string {
    if (!options.length) {
        return '';
    }
    const saved = localStorage.getItem(blockStoreKey(plcId));
    return options.find((b) => b.id === saved)?.id ?? options[0].id;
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
    online,
    liveSource,
    dataAgeS,
    tick,
    reload = 0,
    target = null,
}: {
    rigId: string;
    plcId: string;
    online?: boolean;
    liveSource?: string;
    dataAgeS?: number | null;
    tick?: string | null;
    reload?: number;
    target?: LadderJumpTarget | null;
}) {
    const [blocks, setBlocks] = useState<BlockOpt[]>([]);
    const [block, setBlock] = useState<string>(() => target?.block || '');
    const [ladder, setLadder] = useState<Ladder | null>(null);
    const [loading, setLoading] = useState(false);
    const [zoom, setZoom] = useState(1);
    const [fullscreen, setFullscreen] = useState(false);
    const [query, setQuery] = useState(
        () => target?.search?.query ?? target?.searchQuery ?? '',
    );
    const [matchIndex, setMatchIndex] = useState(0);
    /** Boxes the ladder page drew for the search (slic-find-result); null = not answered yet. */
    const [findCount, setFindCount] = useState<number | null>(null);
    /** After a network jump, focus the first box inside this network once the page answers. */
    const focusNetRef = useRef<number | null>(null);
    const [symbolSearch, setSymbolSearch] =
        useState<SymbolSearchResponse | null>(() => target?.search ?? null);
    const [symbolSearching, setSymbolSearching] = useState(false);
    const [chosenSymbol, setChosenSymbol] = useState<SymbolSearchEntry | null>(
        () => target?.symbol ?? null,
    );
    const [pickerOpen, setPickerOpen] = useState(false);
    const [warningExpanded, setWarningExpanded] = useState(false);
    const panelRef = useRef<HTMLDivElement>(null);
    const scrollRef = useRef<HTMLDivElement>(null);
    const iframeRef = useRef<HTMLIFrameElement>(null);
    const searchRef = useRef<HTMLInputElement>(null);
    const searchWrapRef = useRef<HTMLDivElement>(null);
    const prevPlcIdRef = useRef(plcId);
    const pendingNetworkRef = useRef<number | null>(target?.network ?? null);
    const autoPickQueryRef = useRef<string | null>(
        target?.searchQuery?.trim() || null,
    );
    const autoPickTargetRef = useRef<{
        block: string;
        network: number | null;
    } | null>(
        target?.searchQuery
            ? { block: target.block, network: target.network }
            : null,
    );
    const latestLiveRef = useRef<LiveValuesPayload | null>(null);
    const [livePollEnabled, setLivePollEnabled] = useState(true);
    const { resolvedAppearance } = useAppearance();
    const dark = resolvedAppearance === 'dark';
    const ladderFindPlan = useMemo(
        () =>
            ladderFindFor(
                query,
                chosenSymbol,
                symbolSearch,
                SYMBOL_SEARCH_MIN_CHARS,
            ),
        [query, chosenSymbol, symbolSearch],
    );
    const ladderFindKey = JSON.stringify(ladderFindPlan);
    const finding =
        ladderFindPlan.find.addresses.length +
            ladderFindPlan.find.names.length >
        0;
    /** Names-only retry, sent when the address boxes nothing (see ladderFindFor). */
    const findFallbackRef = useRef<{
        find: LadderFind;
        scroll: boolean;
    } | null>(null);
    /** Box the search on the page; the reply lands in the message listener. */
    const sendFind = (
        frame: HTMLIFrameElement | null,
        scroll: boolean,
        focusNet: number | null = null,
    ) => {
        setMatchIndex(0);
        setFindCount(null);
        focusNetRef.current = focusNet;
        findFallbackRef.current = ladderFindPlan.fallback
            ? { find: ladderFindPlan.fallback, scroll }
            : null;
        postLadderFind(frame, ladderFindPlan.find, scroll);
    };

    // Readable is the only view now; drop the view choice older builds saved.
    useEffect(() => {
        localStorage.removeItem(`slic.ladder.view.${plcId}`);
    }, [plcId]);

    // Reset when switching PLCs so ECS LAB tabs never stick on a Proficy PLC.
    useEffect(() => {
        if (prevPlcIdRef.current === plcId) {
            return;
        }
        prevPlcIdRef.current = plcId;
        setBlocks([]);
        setBlock('');
        setLadder(null);
        setZoom(1);
        setFullscreen(false);
        setQuery('');
        setMatchIndex(0);
        setFindCount(null);
        focusNetRef.current = null;
        setSymbolSearch(null);
        setSymbolSearching(false);
        setChosenSymbol(null);
        setPickerOpen(false);
        setWarningExpanded(false);
        pendingNetworkRef.current = null;
        latestLiveRef.current = null;
        setLivePollEnabled(true);
    }, [plcId]);

    // Ladder iframe asks for the latest values after its scripts boot.
    useEffect(() => {
        const onMessage = (event: MessageEvent) => {
            if (event.source !== iframeRef.current?.contentWindow) {
                return;
            }
            const data = event.data as {
                type?: string;
                count?: unknown;
            } | null;
            if (data?.type === 'slic-find-result') {
                const count =
                    typeof data.count === 'number' && data.count > 0
                        ? Math.floor(data.count)
                        : 0;
                const fallback = findFallbackRef.current;
                findFallbackRef.current = null;
                if (count === 0 && fallback) {
                    postLadderFind(
                        iframeRef.current,
                        fallback.find,
                        fallback.scroll,
                    );

                    return;
                }
                setFindCount(count);
                const net = focusNetRef.current;
                focusNetRef.current = null;
                const at =
                    net != null && count > 0
                        ? findHitInNetwork(iframeRef.current, net)
                        : -1;
                setMatchIndex(Math.max(0, at));
                if (at >= 0) {
                    focusLadderFindHit(iframeRef.current, at);
                }

                return;
            }
            if (!data || data.type !== 'slic-live-ready') {
                return;
            }
            if (latestLiveRef.current) {
                postLiveToIframe(iframeRef.current, latestLiveRef.current);
            }
        };
        window.addEventListener('message', onMessage);

        return () => window.removeEventListener('message', onMessage);
    }, []);

    // Poll live values while a block is shown; pause when the tab is hidden.
    useEffect(() => {
        if (
            !livePollEnabled ||
            !block ||
            !ladder?.html ||
            ladder.error ||
            loading
        ) {
            return;
        }

        let cancelled = false;
        let timer: ReturnType<typeof setTimeout> | undefined;
        let controller: AbortController | null = null;
        let failStreak = 0;

        const schedule = (ms: number) => {
            timer = setTimeout(() => {
                void tick();
            }, ms);
        };

        const tick = async () => {
            if (cancelled) {
                return;
            }
            if (document.visibilityState === 'hidden') {
                schedule(LIVE_POLL_MS);

                return;
            }

            controller?.abort();
            controller = new AbortController();
            try {
                const res = await fetch(liveValuesUrl(rigId, plcId), {
                    headers: { Accept: 'application/json' },
                    signal: controller.signal,
                });
                if (cancelled) {
                    return;
                }
                if (!res.ok) {
                    throw new Error(`HTTP ${res.status}`);
                }
                const body = (await res.json()) as LiveValuesPayload;
                if (body.configured === false) {
                    latestLiveRef.current = body;
                    setLivePollEnabled(false);

                    return;
                }
                latestLiveRef.current = body;
                postLiveToIframe(iframeRef.current, body);
                failStreak = 0;
                schedule(LIVE_POLL_MS);
            } catch (err) {
                if (
                    cancelled ||
                    (err instanceof DOMException && err.name === 'AbortError')
                ) {
                    return;
                }
                // Keep last known state; back off before the next attempt.
                failStreak += 1;
                const delay =
                    LIVE_BACKOFF_MS[
                        Math.min(failStreak - 1, LIVE_BACKOFF_MS.length - 1)
                    ];
                schedule(delay);
            }
        };

        const onVisibility = () => {
            if (cancelled || document.visibilityState !== 'visible') {
                return;
            }
            if (timer !== undefined) {
                clearTimeout(timer);
            }
            void tick();
        };

        document.addEventListener('visibilitychange', onVisibility);
        void tick();

        return () => {
            cancelled = true;
            if (timer !== undefined) {
                clearTimeout(timer);
            }
            controller?.abort();
            document.removeEventListener('visibilitychange', onVisibility);
        };
    }, [
        livePollEnabled,
        block,
        ladder?.html,
        ladder?.error,
        loading,
        rigId,
        plcId,
    ]);

    // Step 1: debounced Symbol search populates results[] without switching the block list yet.
    useEffect(() => {
        const trimmed = query.trim();
        if (trimmed.length < SYMBOL_SEARCH_MIN_CHARS) {
            setSymbolSearching(false);
            setSymbolSearch(null);
            setPickerOpen(false);
            setWarningExpanded(false);

            return;
        }
        if (symbolSearch && symbolSearch.query === trimmed) {
            return;
        }

        const controller = new AbortController();
        const timer = window.setTimeout(() => {
            setSymbolSearching(true);

            fetch(symbolSearchUrl(rigId, plcId, trimmed), {
                headers: { Accept: 'application/json' },
                signal: controller.signal,
            })
                .then(async (res) => {
                    if (!res.ok) {
                        setSymbolSearch(null);
                        setPickerOpen(false);
                        return;
                    }
                    const body = (await res.json()) as SymbolSearchResponse;
                    setSymbolSearch(body);
                    setWarningExpanded(false);

                    const autoQ = autoPickQueryRef.current;
                    if (autoQ && autoQ === trimmed) {
                        autoPickQueryRef.current = null;
                        const wanted = autoPickTargetRef.current;
                        autoPickTargetRef.current = null;
                        const norm = (s: string) =>
                            s.replace(/\s+/g, '').toLowerCase();
                        const exact = body.results.filter(
                            (r) => norm(r.address) === norm(trimmed),
                        );
                        const picked =
                            exact.length === 1
                                ? exact[0]
                                : exact.length === 0 &&
                                    body.results.length === 1
                                  ? body.results[0]
                                  : null;
                        if (picked) {
                            setChosenSymbol(picked);
                            setPickerOpen(false);
                            if (wanted?.block) {
                                pendingNetworkRef.current = wanted.network;
                                setBlock(wanted.block);
                                localStorage.setItem(
                                    blockStoreKey(plcId),
                                    wanted.block,
                                );
                            } else {
                                const first = blocksForSymbol(picked)[0];
                                if (first) {
                                    const firstNet =
                                        first.networks.find(
                                            (n): n is number => n != null,
                                        ) ?? null;
                                    pendingNetworkRef.current = firstNet;
                                    setBlock(first.block);
                                    localStorage.setItem(
                                        blockStoreKey(plcId),
                                        first.block,
                                    );
                                }
                            }
                            return;
                        }
                    }

                    setPickerOpen(body.results.length > 0);
                })
                .catch(() => {
                    if (!controller.signal.aborted) {
                        setSymbolSearch(null);
                        setPickerOpen(false);
                    }
                })
                .finally(() => {
                    if (!controller.signal.aborted) {
                        setSymbolSearching(false);
                    }
                });
        }, SYMBOL_SEARCH_DEBOUNCE_MS);

        return () => {
            window.clearTimeout(timer);
            controller.abort();
        };
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [query, rigId, plcId]);

    // Close the Step 1 symbol table on outside click.
    useEffect(() => {
        if (!pickerOpen) {
            return;
        }
        const onMouseDown = (e: MouseEvent) => {
            if (
                searchWrapRef.current &&
                !searchWrapRef.current.contains(e.target as Node)
            ) {
                setPickerOpen(false);
            }
        };
        document.addEventListener('mousedown', onMouseDown);

        return () => document.removeEventListener('mousedown', onMouseDown);
    }, [pickerOpen]);

    // Jump to a specific block + network requested by the Symbol search panel.
    useEffect(() => {
        if (!target) {
            return;
        }
        if (target.search) {
            setSymbolSearch(target.search);
            setQuery(target.search.query);
            setWarningExpanded(false);
        } else if (target.searchQuery) {
            const trimmed = target.searchQuery.trim();
            autoPickQueryRef.current = trimmed;
            autoPickTargetRef.current = {
                block: target.block,
                network: target.network,
            };
            setChosenSymbol(null);
            setSymbolSearch(null);
            setQuery(trimmed);
            setWarningExpanded(false);
        }
        const preselected = target.symbol ?? null;
        if (preselected) {
            setChosenSymbol(preselected);
            setPickerOpen(false);
        }
        pendingNetworkRef.current = target.network;
        if (target.block && target.block !== block) {
            setBlock(target.block);
            localStorage.setItem(blockStoreKey(plcId), target.block);
            return;
        }
        // Same block already rendered: scroll & highlight immediately.
        const matchingForBlock =
            (preselected ? blocksForSymbol(preselected) : [])
                .find((m) => m.block === target.block)
                ?.networks.filter((n): n is number => n != null) ?? [];
        const toHighlight =
            matchingForBlock.length > 0
                ? matchingForBlock
                : target.network != null
                  ? [target.network]
                  : [];
        if (toHighlight.length > 0 && ladder?.html) {
            if (
                highlightIframeNetworks(
                    iframeRef.current,
                    toHighlight,
                    target.network,
                )
            ) {
                pendingNetworkRef.current = null;
            }
        }
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [target?.nonce]);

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
        // Intentionally omit `blocks` from deps — only refetch on block/plc/tick/theme.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [block, dark, tick, rigId, plcId, reload]);

    useEffect(() => {
        if (!fullscreen && !pickerOpen) {
            return;
        }
        const onKey = (e: KeyboardEvent) => {
            if (e.key === 'Escape') {
                if (pickerOpen) {
                    setPickerOpen(false);
                    return;
                }
                if (fullscreen) {
                    setFullscreen(false);
                }
            }
        };
        window.addEventListener('keydown', onKey);
        return () => window.removeEventListener('keydown', onKey);
    }, [fullscreen, pickerOpen]);

    const pick = (id: string) => {
        setBlock(id);
        localStorage.setItem(blockStoreKey(plcId), id);
    };

    // The ladder page scales its drawings itself; 1 = fitted to the panel width.
    const changeZoom = (next: (z: number) => number) =>
        setZoom((z) => clampLadderZoom(next(z)));

    useEffect(() => {
        postLadderZoom(iframeRef.current, zoom);
    }, [zoom]);

    const tabs = blocks.length > 0 ? blocks : ladder?.blocks || [];
    const q = query.trim().toLowerCase();
    const filteredTabs = useMemo(() => {
        if (!q) {
            return tabs;
        }
        return tabs.filter((b) => {
            const { full } = blockParts(b);

            return (
                full.toLowerCase().includes(q) ||
                b.label.toLowerCase().includes(q) ||
                b.id.toLowerCase().includes(q)
            );
        });
    }, [tabs, q]);

    const matchingEntries = useMemo(() => {
        if (!chosenSymbol) {
            return [];
        }
        const raw = blocksForSymbol(chosenSymbol);
        if (raw.length === 0) {
            return [];
        }
        if (tabs.length === 0) {
            return raw.map((match) => ({
                tab: {
                    id: match.block,
                    label: match.block_name || match.block,
                } as BlockOpt,
                match,
            }));
        }
        const byId = new Map(tabs.map((t) => [t.id, t]));
        const out: { tab: BlockOpt; match: MatchingBlock }[] = [];
        for (const match of raw) {
            const tab = byId.get(match.block);
            if (tab) {
                out.push({ tab, match });
            }
        }

        return out;
    }, [chosenSymbol, tabs]);

    const [expandedMatches, setExpandedMatches] = useState<Set<string>>(
        () => new Set(),
    );
    const toggleMatchExpanded = (id: string) =>
        setExpandedMatches((cur) => {
            const next = new Set(cur);
            if (next.has(id)) {
                next.delete(id);
            } else {
                next.add(id);
            }

            return next;
        });

    const inMatchingMode = chosenSymbol !== null;
    const activeMatchNetworks = useMemo(() => {
        if (!inMatchingMode) {
            return [];
        }
        const entry = matchingEntries.find((e) => e.tab.id === block);
        if (!entry) {
            return [];
        }

        return entry.match.networks.filter((n): n is number => n != null);
    }, [inMatchingMode, matchingEntries, block]);

    const chooseSymbol = (entry: SymbolSearchEntry) => {
        setChosenSymbol(entry);
        setPickerOpen(false);
    };

    const pickMatching = (
        id: string,
        networks: (number | null)[],
        focus: number | null = null,
    ) => {
        const clean = networks.filter((n): n is number => n != null);
        const firstNet = focus ?? clean[0] ?? null;
        pendingNetworkRef.current = firstNet;
        if (id !== block) {
            setBlock(id);
            localStorage.setItem(blockStoreKey(plcId), id);
            return;
        }
        if (highlightIframeNetworks(iframeRef.current, clean, firstNet)) {
            pendingNetworkRef.current = null;
        }
        // Re-box the search without the page's own scroll, then centre the hit in that network.
        sendFind(iframeRef.current, false, firstNet);
    };

    const clearMatchingFilter = () => {
        setChosenSymbol(null);
        setPickerOpen(false);
        setQuery('');
        setSymbolSearch(null);
        setWarningExpanded(false);
        pendingNetworkRef.current = null;
        clearIframeNetworkHighlights(iframeRef.current);
    };

    const symbolResults = symbolSearch?.results ?? [];
    // Step 1: while symbol results are shown, keep the full block list untouched;
    // when there are no symbol results, fall back to normal block-name filtering.
    const visibleTabs =
        !chosenSymbol && symbolResults.length > 0 ? tabs : filteredTabs;
    const noSymbolFound =
        !chosenSymbol &&
        !symbolSearching &&
        query.trim().length >= SYMBOL_SEARCH_MIN_CHARS &&
        symbolSearch !== null &&
        symbolSearch.query === query.trim() &&
        symbolResults.length === 0;
    const limitedBlocks = symbolSearch?.blocks_limited ?? [];

    const matchCount = finding ? (findCount ?? 0) : 0;

    // Box the searched address on the ladder whenever the search or the chosen symbol
    // changes; an empty search clears it. New blocks get it from the iframe's onLoad.
    useEffect(() => {
        sendFind(iframeRef.current, true);
        // ladderFindKey stands in for ladderFindPlan.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [ladderFindKey]);

    // Keep network highlights in sync when the current block already matches a symbol search
    // or when the user returns to "Show all blocks".
    useEffect(() => {
        if (
            loading ||
            !ladder?.html ||
            (ladder.block && ladder.block !== block)
        ) {
            return;
        }
        const iframe = iframeRef.current;
        if (!iframe) {
            return;
        }
        if (activeMatchNetworks.length > 0) {
            if (
                highlightIframeNetworks(
                    iframe,
                    activeMatchNetworks,
                    pendingNetworkRef.current,
                )
            ) {
                pendingNetworkRef.current = null;
            }
        } else if (pendingNetworkRef.current == null) {
            clearIframeNetworkHighlights(iframe);
        }
    }, [activeMatchNetworks, block, ladder?.block, ladder?.html, loading]);

    const jumpMatch = (delta: number) => {
        if (matchCount < 1) {
            return;
        }
        const next = (matchIndex + delta + matchCount) % matchCount;
        setMatchIndex(next);
        focusLadderFindHit(iframeRef.current, next);
    };

    const meta = blockMeta(ladder, block);
    const approximate = meta.layout_source === 'approximate';
    const warning = (meta.warning || '').trim();
    const hasFreshLiveData = liveSource === 'battleship' && Boolean(online);
    const activeTab = tabs.find((b) => b.id === block);
    const activeBlock = activeTab
        ? blockParts(activeTab)
        : block
          ? { key: block, name: '', full: block }
          : null;
    return (
        <div
            ref={panelRef}
            onKeyDown={(e) => {
                if (!(e.ctrlKey || e.metaKey) || e.altKey) {
                    return;
                }
                if (e.key === '+' || e.key === '=') {
                    e.preventDefault();
                    changeZoom((z) => z + 0.1);
                } else if (e.key === '-') {
                    e.preventDefault();
                    changeZoom((z) => z - 0.1);
                } else if (e.key === '0') {
                    e.preventDefault();
                    setZoom(1);
                }
            }}
            className={cn(
                'flex flex-col gap-2 rounded-xl border bg-card',
                // Cap height so the block list stays put while only the rungs scroll.
                fullscreen
                    ? 'fixed inset-3 z-50 gap-3 p-3 shadow-2xl sm:inset-6'
                    : 'h-[min(85vh,calc(100dvh-10rem))] max-h-[min(85vh,calc(100dvh-10rem))]',
            )}
        >
            <div className="flex min-h-0 flex-1 items-stretch gap-3 overflow-hidden p-2 sm:p-3">
                <div className="flex w-52 shrink-0 flex-col gap-1.5 self-stretch sm:w-60">
                    <div ref={searchWrapRef} className="relative shrink-0">
                        <Search className="pointer-events-none absolute top-1/2 left-2 size-3.5 -translate-y-1/2 text-muted-foreground" />
                        <input
                            ref={searchRef}
                            type="search"
                            value={query}
                            onFocus={() => {
                                if (!chosenSymbol && symbolResults.length > 0) {
                                    setPickerOpen(true);
                                }
                            }}
                            onChange={(e) => {
                                const next = e.target.value;
                                setQuery(next);
                                if (chosenSymbol) {
                                    setChosenSymbol(null);
                                    clearIframeNetworkHighlights(
                                        iframeRef.current,
                                    );
                                }
                            }}
                            onKeyDown={(e) => {
                                if (e.key === 'Escape' && pickerOpen) {
                                    e.preventDefault();
                                    e.stopPropagation();
                                    setPickerOpen(false);
                                    return;
                                }
                                if (e.key === 'Enter') {
                                    e.preventDefault();
                                    if (
                                        pickerOpen &&
                                        symbolResults.length === 1
                                    ) {
                                        chooseSymbol(symbolResults[0]);
                                        return;
                                    }
                                    jumpMatch(e.shiftKey ? -1 : 1);
                                }
                            }}
                            placeholder="Search blocks or symbols"
                            aria-label="Search ladder blocks and symbols"
                            className="h-8 w-full rounded-md border bg-background py-1 pr-7 pl-7 font-mono text-xs"
                        />
                        {symbolSearching && (
                            <Spinner className="pointer-events-none absolute top-1/2 right-2 size-3.5 -translate-y-1/2 text-muted-foreground" />
                        )}

                        {pickerOpen && symbolResults.length > 0 && (
                            <div
                                role="region"
                                aria-label="Symbol search results"
                                className="absolute top-full left-0 z-30 mt-1 max-h-64 w-[min(30rem,calc(100vw-3rem))] overflow-auto rounded-lg border bg-popover text-popover-foreground shadow-lg"
                            >
                                <table className="w-full text-left text-xs">
                                    <thead className="sticky top-0 bg-muted/95 text-[11px] text-muted-foreground backdrop-blur">
                                        <tr>
                                            <th className="px-2.5 py-1.5 font-medium">
                                                Symbol
                                            </th>
                                            <th className="px-2 py-1.5 font-medium whitespace-nowrap">
                                                Address
                                            </th>
                                            <th className="px-2 py-1.5 font-medium whitespace-nowrap">
                                                Data type
                                            </th>
                                            <th className="px-2.5 py-1.5 text-right font-medium whitespace-nowrap">
                                                Uses
                                            </th>
                                        </tr>
                                    </thead>
                                    <tbody className="divide-y">
                                        {symbolResults.map((entry, idx) => {
                                            const uses = symbolUseCount(entry);
                                            const zero = uses === 0;

                                            return (
                                                <tr
                                                    key={`${entry.name}:${entry.address}:${idx}`}
                                                    tabIndex={0}
                                                    role="button"
                                                    title={
                                                        entry.comment ||
                                                        symbolChipLabel(entry)
                                                    }
                                                    onClick={() =>
                                                        chooseSymbol(entry)
                                                    }
                                                    onKeyDown={(e) => {
                                                        if (
                                                            e.key === 'Enter' ||
                                                            e.key === ' '
                                                        ) {
                                                            e.preventDefault();
                                                            chooseSymbol(entry);
                                                        }
                                                    }}
                                                    className={cn(
                                                        'cursor-pointer transition-colors hover:bg-muted/70 focus-visible:bg-muted/70 focus-visible:outline-none',
                                                        zero &&
                                                            'text-muted-foreground opacity-65',
                                                    )}
                                                >
                                                    <td className="max-w-[14rem] px-2.5 py-1.5 align-top">
                                                        <div className="truncate font-mono font-medium">
                                                            {entry.name || '—'}
                                                        </div>
                                                        {entry.comment && (
                                                            <div className="truncate text-[10px] text-muted-foreground">
                                                                {entry.comment}
                                                            </div>
                                                        )}
                                                    </td>
                                                    <td className="px-2 py-1.5 align-top font-mono whitespace-nowrap">
                                                        {entry.address || '—'}
                                                    </td>
                                                    <td className="px-2 py-1.5 align-top font-mono whitespace-nowrap">
                                                        {entry.datatype || '—'}
                                                    </td>
                                                    <td className="px-2.5 py-1.5 text-right align-top whitespace-nowrap tabular-nums">
                                                        {zero ? (
                                                            <span className="text-[10px] italic">
                                                                no uses found
                                                            </span>
                                                        ) : (
                                                            <Badge
                                                                variant="secondary"
                                                                className="h-4 px-1.5 font-mono text-[10px]"
                                                            >
                                                                {uses}
                                                            </Badge>
                                                        )}
                                                    </td>
                                                </tr>
                                            );
                                        })}
                                    </tbody>
                                </table>
                            </div>
                        )}
                    </div>

                    {noSymbolFound && (
                        <p className="shrink-0 px-1 text-[11px] text-muted-foreground">
                            No symbol found
                        </p>
                    )}

                    {chosenSymbol && (
                        <div className="flex shrink-0 flex-col gap-1">
                            <div
                                className="flex items-center justify-between gap-1 rounded-md border bg-primary/10 px-2 py-1 text-xs"
                                title={
                                    chosenSymbol.comment ||
                                    symbolChipLabel(chosenSymbol)
                                }
                            >
                                <span className="min-w-0 truncate font-mono font-medium">
                                    {symbolChipLabel(chosenSymbol)}
                                </span>
                                <button
                                    type="button"
                                    onClick={clearMatchingFilter}
                                    aria-label="Clear selected symbol"
                                    title="Clear selected symbol"
                                    className="inline-flex size-4 shrink-0 items-center justify-center rounded hover:bg-primary/20"
                                >
                                    <X className="size-3" />
                                </button>
                            </div>
                            <div className="flex items-center justify-between gap-1.5 px-0.5">
                                <span className="truncate text-[11px] font-medium text-muted-foreground">
                                    Matching blocks ({matchingEntries.length})
                                </span>
                                <Button
                                    type="button"
                                    size="sm"
                                    variant="ghost"
                                    className="h-6 shrink-0 px-1.5 text-[11px]"
                                    onClick={clearMatchingFilter}
                                >
                                    Show all blocks
                                </Button>
                            </div>
                        </div>
                    )}

                    {symbolSearch && !symbolSearch.complete && (
                        <div className="shrink-0 rounded-md border border-amber-500/40 bg-amber-500/10 px-2 py-1 text-[11px] leading-snug text-amber-950 dark:text-amber-100">
                            <button
                                type="button"
                                onClick={() => setWarningExpanded((v) => !v)}
                                aria-expanded={warningExpanded}
                                className="flex w-full items-center gap-1.5 text-left"
                            >
                                <AlertTriangle className="size-3 shrink-0 text-amber-600 dark:text-amber-400" />
                                <span className="min-w-0 flex-1 truncate">
                                    {limitedBlocks.length > 0
                                        ? `${limitedBlocks.length} ${limitedBlocks.length === 1 ? 'block' : 'blocks'} not searched, ${warningExpanded ? 'hide list' : 'show list'}`
                                        : `Some blocks not searched, ${warningExpanded ? 'hide details' : 'show details'}`}
                                </span>
                            </button>
                            {warningExpanded && (
                                <div className="mt-1.5 space-y-1 border-t border-amber-500/25 pt-1.5">
                                    <p>
                                        {symbolSearch.note ||
                                            'Some blocks are protected or only partly decoded, so their logic is not searched.'}
                                    </p>
                                    {limitedBlocks.length > 0 && (
                                        <p className="max-h-24 overflow-y-auto font-mono text-[10px] opacity-90">
                                            {limitedBlocks
                                                .map(
                                                    (b) =>
                                                        `${b.block} (${b.state})`,
                                                )
                                                .join(', ')}
                                        </p>
                                    )}
                                </div>
                            )}
                        </div>
                    )}

                    <div
                        role="tablist"
                        aria-label={
                            inMatchingMode ? 'Matching blocks' : 'Program block'
                        }
                        aria-orientation="vertical"
                        className="flex min-h-0 flex-1 flex-col gap-1 overflow-y-auto rounded-lg bg-muted p-1"
                    >
                        {inMatchingMode ? (
                            matchingEntries.length === 0 ? (
                                <p className="px-2 py-3 text-center text-[11px] text-muted-foreground">
                                    No use found in decoded blocks
                                </p>
                            ) : (
                                matchingEntries.map(({ tab: b, match }) => {
                                    const approx =
                                        b.layout_source === 'approximate';
                                    const warn = Boolean(b.warning);
                                    const nets = match.networks.filter(
                                        (n): n is number => n != null,
                                    );
                                    const netsLabel =
                                        nets.length > 0
                                            ? `NW ${nets.join(', ')}`
                                            : '';
                                    const selected = block === b.id;
                                    const expanded = expandedMatches.has(b.id);
                                    const shownNets =
                                        expanded ||
                                        nets.length <= MATCH_NETS_SHOWN
                                            ? nets
                                            : nets.slice(0, MATCH_NETS_SHOWN);
                                    const {
                                        key: blockKey,
                                        name: blockName,
                                        full: blockLabel,
                                    } = blockParts(b, match.block_name);

                                    return (
                                        <div
                                            key={b.id}
                                            className={cn(
                                                'relative flex w-full shrink-0 flex-col gap-1 rounded-md px-2.5 py-1.5 text-xs leading-5 transition-colors',
                                                selected
                                                    ? 'bg-primary text-primary-foreground shadow-sm'
                                                    : 'text-foreground hover:bg-background/60',
                                            )}
                                        >
                                            <button
                                                type="button"
                                                role="tab"
                                                aria-selected={selected}
                                                onClick={() =>
                                                    pickMatching(
                                                        b.id,
                                                        match.networks,
                                                    )
                                                }
                                                className="flex w-full min-w-0 items-center justify-between gap-1.5 text-left font-medium"
                                                title={`${blockLabel} · ${match.count} ${match.count === 1 ? 'use' : 'uses'}${netsLabel ? ` · ${netsLabel}` : ''}`}
                                            >
                                                <BlockTitle
                                                    blockKey={blockKey}
                                                    name={blockName}
                                                    selected={selected}
                                                />
                                                <Badge
                                                    variant={
                                                        selected
                                                            ? 'secondary'
                                                            : 'outline'
                                                    }
                                                    className="h-4 shrink-0 px-1.5 font-mono text-[10px] tabular-nums"
                                                >
                                                    {match.count}
                                                </Badge>
                                            </button>
                                            {nets.length > 0 && (
                                                <div className="flex flex-wrap items-center gap-1 text-[10px] leading-none tabular-nums">
                                                    <span
                                                        className={
                                                            selected
                                                                ? 'text-primary-foreground/85'
                                                                : 'text-muted-foreground'
                                                        }
                                                    >
                                                        NW
                                                    </span>
                                                    {shownNets.map((n) => (
                                                        <button
                                                            key={n}
                                                            type="button"
                                                            title={`Go to ${match.block} network ${n}`}
                                                            onClick={() =>
                                                                pickMatching(
                                                                    b.id,
                                                                    match.networks,
                                                                    n,
                                                                )
                                                            }
                                                            className={cn(
                                                                'rounded border px-1 py-0.5 underline-offset-2 hover:underline focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none',
                                                                selected
                                                                    ? 'border-primary-foreground/40 text-primary-foreground'
                                                                    : 'border-border bg-background/60 text-foreground',
                                                            )}
                                                        >
                                                            {n}
                                                        </button>
                                                    ))}
                                                    {nets.length >
                                                        MATCH_NETS_SHOWN && (
                                                        <button
                                                            type="button"
                                                            aria-expanded={
                                                                expanded
                                                            }
                                                            onClick={() =>
                                                                toggleMatchExpanded(
                                                                    b.id,
                                                                )
                                                            }
                                                            className="px-0.5 underline-offset-2 hover:underline"
                                                        >
                                                            {expanded
                                                                ? 'less'
                                                                : `+${nets.length - MATCH_NETS_SHOWN}`}
                                                        </button>
                                                    )}
                                                </div>
                                            )}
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
                                        </div>
                                    );
                                })
                            )
                        ) : visibleTabs.length === 0 ? (
                            <p className="px-2 py-3 text-center text-[11px] text-muted-foreground">
                                No blocks match
                            </p>
                        ) : (
                            visibleTabs.map((b) => {
                                const approx =
                                    b.layout_source === 'approximate';
                                const warn = Boolean(b.warning);
                                const selected = block === b.id;
                                const {
                                    key: blockKey,
                                    name: blockName,
                                    full: blockLabel,
                                } = blockParts(b);

                                return (
                                    <button
                                        key={b.id}
                                        type="button"
                                        role="tab"
                                        aria-selected={selected}
                                        onClick={() => pick(b.id)}
                                        className={cn(
                                            'relative w-full shrink-0 rounded-md px-2.5 py-1.5 text-left text-xs leading-5 font-medium transition-colors',
                                            selected
                                                ? 'bg-primary text-primary-foreground shadow-sm'
                                                : 'text-foreground hover:bg-background/60',
                                        )}
                                        title={
                                            b.warning
                                                ? `${blockLabel} — ${b.warning}`
                                                : approx
                                                  ? `${blockLabel} — Approximate layout`
                                                  : blockLabel
                                        }
                                    >
                                        <BlockTitle
                                            blockKey={blockKey}
                                            name={blockName}
                                            selected={selected}
                                        />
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
                            })
                        )}
                    </div>
                </div>

                <div className="flex min-h-0 min-w-0 flex-1 flex-col gap-2 overflow-hidden">
                    <div className="flex shrink-0 flex-wrap items-center gap-2">
                        <div className="flex items-center gap-1">
                            <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                className="size-7 p-0"
                                title="Zoom out (Ctrl -)"
                                disabled={zoom <= LADDER_ZOOM_MIN}
                                onClick={() => changeZoom((z) => z - 0.1)}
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
                                title="Zoom in (Ctrl +)"
                                disabled={zoom >= LADDER_ZOOM_MAX}
                                onClick={() => changeZoom((z) => z + 0.1)}
                            >
                                <ZoomIn className="size-3.5" />
                            </Button>
                            <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                className="h-7 px-2 text-xs"
                                title="Fit ladder width to the panel (Ctrl 0)"
                                onClick={() => setZoom(1)}
                            >
                                <Shrink className="size-3.5" />
                                Fit
                            </Button>
                        </div>

                        <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            className="size-7 p-0"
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

                        {finding && (
                            <div
                                className="flex items-center gap-1"
                                aria-live="polite"
                            >
                                <span className="text-[11px] text-muted-foreground">
                                    {findCount === null
                                        ? 'Looking in this block…'
                                        : matchCount > 0
                                          ? `${matchCount} found in this block`
                                          : 'Not used in this block'}
                                </span>
                                {matchCount > 1 && (
                                    <span className="font-mono text-[11px] text-muted-foreground tabular-nums">
                                        {(matchIndex % matchCount) + 1}/
                                        {matchCount}
                                    </span>
                                )}
                                <Button
                                    type="button"
                                    size="sm"
                                    variant="outline"
                                    className="size-7 p-0"
                                    title="Previous match (Shift+Enter)"
                                    disabled={matchCount < 2}
                                    onClick={() => jumpMatch(-1)}
                                >
                                    <ChevronUp className="size-3.5" />
                                </Button>
                                <Button
                                    type="button"
                                    size="sm"
                                    variant="outline"
                                    className="size-7 p-0"
                                    title="Next match (Enter)"
                                    disabled={matchCount < 2}
                                    onClick={() => jumpMatch(1)}
                                >
                                    <ChevronDown className="size-3.5" />
                                </Button>
                            </div>
                        )}
                    </div>

                    <div className="flex shrink-0 flex-wrap items-center gap-2 text-xs text-muted-foreground">
                        {activeBlock && (
                            <span
                                className="min-w-0 truncate font-medium text-foreground"
                                title={activeBlock.full}
                            >
                                <BlockTitle
                                    blockKey={activeBlock.key}
                                    name={activeBlock.name}
                                />
                            </span>
                        )}
                        {hasFreshLiveData ? (
                            <span>
                                {dataAgeS != null
                                    ? `Live values · updated ${Math.max(0, Math.round(dataAgeS))}s ago`
                                    : 'Live values'}
                            </span>
                        ) : (
                            <span>
                                No live values for this PLC right now, so values
                                are blank.
                            </span>
                        )}
                        {ladder?.time && <span>{localTime(ladder.time)}</span>}
                        {loading && <Spinner />}
                    </div>

                    {approximate && (
                        <p className="shrink-0 rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm text-amber-950 dark:text-amber-100">
                            Approximate layout: some rungs could not be read
                            exactly. SlicBot should not cite these rung numbers
                            as exact.
                        </p>
                    )}
                    {warning && (
                        <p className="shrink-0 rounded-md border border-violet-500/40 bg-violet-500/10 px-3 py-2 text-sm text-violet-950 dark:text-violet-100">
                            {warning}
                        </p>
                    )}

                    {!ladder ? (
                        <p className="flex items-center gap-2 py-2 text-sm text-muted-foreground">
                            <Spinner /> Drawing the ladder…
                        </p>
                    ) : ladder.error ? (
                        <p className="py-2 text-sm text-destructive-text">
                            {ladder.error}
                        </p>
                    ) : (
                        <>
                            <div
                                ref={scrollRef}
                                className={cn(
                                    'ladder-frame min-h-60 flex-1 overflow-hidden rounded-md border',
                                    'border-border bg-muted/40',
                                )}
                            >
                                <iframe
                                    ref={iframeRef}
                                    title={`Ladder logic, ${activeBlock?.full ?? block}`}
                                    srcDoc={ladder.html}
                                    // allow-scripts: live values, zoom and find in the page itself.
                                    // allow-same-origin: network jumps and stepping through found items.
                                    sandbox="allow-same-origin allow-scripts"
                                    onLoad={(e) => {
                                        const frame = e.currentTarget;
                                        postLadderZoom(frame, zoom);
                                        if (latestLiveRef.current) {
                                            postLiveToIframe(
                                                frame,
                                                latestLiveRef.current,
                                            );
                                        }
                                        const net = pendingNetworkRef.current;
                                        const jumped =
                                            activeMatchNetworks.length > 0
                                                ? highlightIframeNetworks(
                                                      frame,
                                                      activeMatchNetworks,
                                                      net,
                                                  )
                                                : net != null &&
                                                  scrollIframeToNetwork(
                                                      frame,
                                                      null,
                                                      net,
                                                  );
                                        if (jumped) {
                                            pendingNetworkRef.current = null;
                                        }
                                        // A network jump keeps its scroll; the box in it is focused on the reply.
                                        sendFind(frame, net == null, net);
                                    }}
                                    className="block h-full min-h-60 w-full border-0 bg-transparent"
                                />
                            </div>
                        </>
                    )}
                </div>
            </div>
        </div>
    );
}
