import { AlertTriangle, ExternalLink, Search, X } from 'lucide-react';
import { useEffect, useState } from 'react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Spinner } from '@/components/ui/spinner';
import { rigParam } from '@/lib/http';

export type SymbolUse = {
    block: string;
    block_name?: string;
    network: number | null;
    title?: string;
    op?: string;
    access: 'read' | 'write';
    text: string;
};

export type SymbolSearchEntry = {
    name: string;
    address: string;
    datatype: string;
    comment: string;
    uses: SymbolUse[];
    blocks?: MatchingBlock[];
    use_count?: number;
    truncated?: boolean;
};

export type LimitedBlock = {
    block: string;
    state: string;
};

export type MatchingBlock = {
    block: string;
    block_name?: string;
    networks: (number | null)[];
    count: number;
};

export type SymbolSearchResponse = {
    query: string;
    results: SymbolSearchEntry[];
    matching_blocks?: MatchingBlock[];
    blocks_total?: number;
    blocks_searchable?: number;
    blocks_limited?: LimitedBlock[];
    complete: boolean;
    note?: string;
};

const MIN_CHARS = 2;
const DEBOUNCE_MS = 300;

function searchUrl(rigId: string, plcId: string, query: string): string {
    const base = `/rigs/${rigParam(rigId)}/plcs/${encodeURIComponent(plcId)}/program/search`;

    return `${base}?q=${encodeURIComponent(query)}`;
}

/**
 * Symbol search + where-used panel for one PLC's active uploaded program.
 * Read-only: queries stored logic IR through the Laravel proxy.
 */
export function PlcSymbolSearch({
    rigId,
    plcId,
    onOpenUse,
}: {
    rigId: string;
    plcId: string;
    onOpenUse: (
        block: string,
        network: number | null,
        search?: SymbolSearchResponse,
        symbol?: SymbolSearchEntry,
    ) => void;
}) {
    const [input, setInput] = useState('');
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const [data, setData] = useState<SymbolSearchResponse | null>(null);

    // Reset when switching PLCs.
    useEffect(() => {
        setInput('');
        setLoading(false);
        setError(null);
        setData(null);
    }, [rigId, plcId]);

    useEffect(() => {
        const trimmed = input.trim();
        if (trimmed.length < MIN_CHARS) {
            setLoading(false);
            setError(null);
            setData(null);

            return;
        }

        const controller = new AbortController();
        const timer = window.setTimeout(() => {
            setLoading(true);
            setError(null);

            fetch(searchUrl(rigId, plcId, trimmed), {
                headers: { Accept: 'application/json' },
                signal: controller.signal,
            })
                .then(async (res) => {
                    const body = (await res.json().catch(() => ({}))) as
                        | SymbolSearchResponse
                        | { message?: string; detail?: string };
                    if (!res.ok) {
                        const msg =
                            ('message' in body && body.message) ||
                            ('detail' in body && body.detail) ||
                            `HTTP ${res.status}`;
                        throw new Error(msg);
                    }
                    setData(body as SymbolSearchResponse);
                })
                .catch((e: unknown) => {
                    if (!controller.signal.aborted) {
                        setData(null);
                        setError(e instanceof Error ? e.message : String(e));
                    }
                })
                .finally(() => {
                    if (!controller.signal.aborted) {
                        setLoading(false);
                    }
                });
        }, DEBOUNCE_MS);

        return () => {
            window.clearTimeout(timer);
            controller.abort();
        };
    }, [input, rigId, plcId]);

    const trimmed = input.trim();
    const limited = data?.blocks_limited ?? [];

    return (
        <div className="space-y-3 rounded-lg border bg-card p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                    <h4 className="text-sm font-medium">Symbol search</h4>
                    <p className="text-xs text-muted-foreground">
                        Search by symbol name, address (e.g. M 4.1, Q 251.5), or
                        comment to see where it is read or written.
                    </p>
                </div>
                {loading && (
                    <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
                        <Spinner className="size-3.5" /> Searching…
                    </span>
                )}
            </div>

            <div className="relative">
                <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
                <input
                    type="search"
                    value={input}
                    onChange={(e) => setInput(e.target.value)}
                    placeholder="Type at least 2 characters (e.g. M 4.1 or DW_On)…"
                    aria-label="Search PLC symbols"
                    className="h-9 w-full rounded-md border bg-background py-1 pr-8 pl-8 font-mono text-sm"
                />
                {input && (
                    <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        className="absolute top-1/2 right-1 size-7 -translate-y-1/2 p-0"
                        aria-label="Clear symbol search"
                        onClick={() => setInput('')}
                    >
                        <X className="size-3.5" />
                    </Button>
                )}
            </div>

            {trimmed.length > 0 && trimmed.length < MIN_CHARS && (
                <p className="text-xs text-muted-foreground">
                    Type at least 2 characters to search.
                </p>
            )}

            {error && <p className="text-sm text-destructive-text">{error}</p>}

            {data && !data.complete && (
                <div className="space-y-2 rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-950 dark:text-amber-100">
                    <div className="flex items-start gap-2">
                        <AlertTriangle className="mt-0.5 size-4 shrink-0 text-amber-600 dark:text-amber-400" />
                        <p>{data.note}</p>
                    </div>
                    {limited.length > 0 && (
                        <div className="flex flex-wrap items-center gap-1.5 pl-6">
                            <span className="font-medium">
                                Limited blocks ({limited.length}):
                            </span>
                            {limited.map((item) => (
                                <Badge
                                    key={`${item.block}:${item.state}`}
                                    variant="outline"
                                    className="border-amber-500/40 bg-background/60 font-mono text-[11px]"
                                >
                                    {item.block} ({item.state})
                                </Badge>
                            ))}
                        </div>
                    )}
                </div>
            )}

            {data && data.results.length === 0 && (
                <p className="py-2 text-sm text-muted-foreground">
                    No symbols matched &ldquo;{data.query}&rdquo;.
                </p>
            )}

            {data && data.results.length > 0 && (
                <div className="space-y-3">
                    {data.results.map((entry, idx) => (
                        <div
                            key={`${entry.name}:${entry.address}:${idx}`}
                            className="overflow-hidden rounded-md border bg-background"
                        >
                            <div className="flex flex-wrap items-baseline justify-between gap-2 border-b bg-muted/40 px-3 py-2">
                                <div className="flex flex-wrap items-baseline gap-2">
                                    {entry.name && (
                                        <span className="font-mono text-sm font-semibold">
                                            {entry.name}
                                        </span>
                                    )}
                                    {entry.address && (
                                        <span className="font-mono text-xs text-muted-foreground">
                                            {entry.address}
                                        </span>
                                    )}
                                    {entry.datatype && (
                                        <Badge
                                            variant="outline"
                                            className="font-mono text-[10px]"
                                        >
                                            {entry.datatype}
                                        </Badge>
                                    )}
                                </div>
                                {entry.truncated && (
                                    <span className="text-[11px] text-muted-foreground">
                                        Showing first {entry.uses.length} uses
                                    </span>
                                )}
                            </div>

                            {entry.comment && (
                                <p className="border-b px-3 py-1.5 text-xs text-muted-foreground">
                                    {entry.comment}
                                </p>
                            )}

                            {entry.uses.length === 0 ? (
                                <p className="px-3 py-2.5 text-xs text-muted-foreground">
                                    No use found in decoded blocks
                                </p>
                            ) : (
                                <div className="max-h-72 overflow-auto">
                                    <table className="w-full text-left text-xs">
                                        <thead className="sticky top-0 bg-muted/60 text-muted-foreground">
                                            <tr>
                                                <th className="px-3 py-1.5 font-medium">
                                                    Block
                                                </th>
                                                <th className="px-3 py-1.5 font-medium">
                                                    Network
                                                </th>
                                                <th className="px-3 py-1.5 font-medium">
                                                    Access
                                                </th>
                                                <th className="px-3 py-1.5 font-medium">
                                                    Statement
                                                </th>
                                            </tr>
                                        </thead>
                                        <tbody className="divide-y">
                                            {entry.uses.map((use, useIdx) => {
                                                const isWrite =
                                                    use.access === 'write';
                                                const blockTitle =
                                                    use.block_name &&
                                                    use.block_name !== use.block
                                                        ? `${use.block} (${use.block_name})`
                                                        : use.block;

                                                return (
                                                    <tr
                                                        key={`${use.block}:${use.network ?? ''}:${useIdx}`}
                                                        tabIndex={0}
                                                        role="button"
                                                        onClick={() =>
                                                            onOpenUse(
                                                                use.block,
                                                                use.network,
                                                                data,
                                                                entry,
                                                            )
                                                        }
                                                        onKeyDown={(e) => {
                                                            if (
                                                                e.key ===
                                                                    'Enter' ||
                                                                e.key === ' '
                                                            ) {
                                                                e.preventDefault();
                                                                onOpenUse(
                                                                    use.block,
                                                                    use.network,
                                                                    data,
                                                                    entry,
                                                                );
                                                            }
                                                        }}
                                                        title={`Open ${use.block}${use.network != null ? ` at Network ${use.network}` : ''} in ladder`}
                                                        className="cursor-pointer transition-colors hover:bg-muted/60 focus-visible:bg-muted/60 focus-visible:outline-none"
                                                    >
                                                        <td className="px-3 py-1.5 font-mono font-medium whitespace-nowrap">
                                                            <span className="inline-flex items-center gap-1">
                                                                {blockTitle}
                                                                <ExternalLink className="size-3 text-muted-foreground" />
                                                            </span>
                                                        </td>
                                                        <td className="px-3 py-1.5">
                                                            {use.network !=
                                                            null ? (
                                                                <span className="font-mono tabular-nums">
                                                                    NW{' '}
                                                                    {
                                                                        use.network
                                                                    }
                                                                </span>
                                                            ) : (
                                                                <span className="text-muted-foreground">
                                                                    —
                                                                </span>
                                                            )}
                                                            {use.title && (
                                                                <span className="ml-1.5 text-muted-foreground">
                                                                    {use.title}
                                                                </span>
                                                            )}
                                                        </td>
                                                        <td className="px-3 py-1.5 whitespace-nowrap">
                                                            <Badge
                                                                variant={
                                                                    isWrite
                                                                        ? 'default'
                                                                        : 'secondary'
                                                                }
                                                                className={
                                                                    isWrite
                                                                        ? 'bg-amber-600 text-[10px] text-white hover:bg-amber-600'
                                                                        : 'text-[10px]'
                                                                }
                                                            >
                                                                {isWrite
                                                                    ? 'Write'
                                                                    : 'Read'}
                                                            </Badge>
                                                        </td>
                                                        <td className="px-3 py-1.5 font-mono">
                                                            {use.text}
                                                        </td>
                                                    </tr>
                                                );
                                            })}
                                        </tbody>
                                    </table>
                                </div>
                            )}
                        </div>
                    ))}
                </div>
            )}
        </div>
    );
}
