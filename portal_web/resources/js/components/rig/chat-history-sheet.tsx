import { History, Trash2 } from 'lucide-react';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import {
    Sheet,
    SheetContent,
    SheetDescription,
    SheetHeader,
    SheetTitle,
    SheetTrigger,
} from '@/components/ui/sheet';
import { Skeleton } from '@/components/ui/skeleton';
import { Spinner } from '@/components/ui/spinner';
import { rigParam, sendJson } from '@/lib/http';
import { cn } from '@/lib/utils';
import { destroy, index, show } from '@/routes/rigs/chat/conversations';
import type {
    AnswerRole,
    ChatConversationSummary,
    ChatConversationView,
} from '@/types/portal';

type Page = {
    data: ChatConversationSummary[];
    current_page: number;
    last_page: number;
    total: number;
};

const SEARCH_DELAY_MS = 250;

const ROLE_LABEL: Record<AnswerRole, string> = {
    Technician: 'Tech',
    Driller: 'Driller',
    Management: 'Management',
};

const GROUP_ORDER = ['Today', 'Yesterday', 'This week', 'Older'] as const;

function groupOf(iso: string | null, now: Date): (typeof GROUP_ORDER)[number] {
    if (!iso) {
        return 'Older';
    }

    const day = (d: Date) =>
        new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
    const days = Math.round((day(now) - day(new Date(iso))) / 86_400_000);

    if (days <= 0) {
        return 'Today';
    }

    if (days === 1) {
        return 'Yesterday';
    }

    return days < 7 ? 'This week' : 'Older';
}

function when(iso: string | null, group: string): string {
    if (!iso) {
        return '';
    }

    const d = new Date(iso);

    return group === 'Today' || group === 'Yesterday'
        ? d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
        : d.toLocaleDateString([], {
              month: 'short',
              day: 'numeric',
              hour: 'numeric',
              minute: '2-digit',
          });
}

function ConversationRow({
    c,
    group,
    current,
    opening,
    onOpen,
    onHide,
}: {
    c: ChatConversationSummary;
    group: string;
    current: boolean;
    opening: string | null;
    onOpen: (id: string) => void;
    onHide: (id: string) => void;
}) {
    const id = c.conversation_id;

    return (
        <li
            className={cn(
                'group flex items-center gap-1 pr-1',
                current && 'bg-accent',
            )}
        >
            <button
                type="button"
                className="min-w-0 flex-1 px-3 py-2 text-left"
                aria-current={current ? 'true' : undefined}
                disabled={opening !== null}
                onClick={() => onOpen(id)}
            >
                <span className="flex items-center gap-2">
                    <span className="min-w-0 flex-1 truncate text-sm">
                        {c.title || 'Untitled'}
                    </span>
                    {opening === id && <Spinner />}
                </span>
                <span className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
                    <span>{when(c.last_at, group)}</span>
                    <span>
                        {c.message_count}{' '}
                        {c.message_count === 1 ? 'question' : 'questions'}
                    </span>
                    {c.answer_role && (
                        <Badge
                            variant="secondary"
                            className="px-1.5 py-0 text-[10px]"
                        >
                            {ROLE_LABEL[c.answer_role]}
                        </Badge>
                    )}
                    {c.user && !c.own && (
                        <span className="font-medium text-foreground">
                            {c.user.name}
                        </span>
                    )}
                    {current && (
                        <span className="text-foreground">Current</span>
                    )}
                </span>
            </button>
            <Button
                variant="ghost"
                size="icon"
                className="size-8 opacity-0 group-hover:opacity-100 focus-visible:opacity-100"
                title="Remove from history"
                onClick={() => onHide(id)}
            >
                <Trash2 />
                <span className="sr-only">Remove from history</span>
            </Button>
        </li>
    );
}

export function ChatHistorySheet({
    rigId,
    currentId,
    onOpen,
}: {
    rigId: string;
    currentId: string | null;
    onOpen: (conversation: ChatConversationView) => void;
}) {
    const [open, setOpen] = useState(false);
    const [search, setSearch] = useState('');
    const [items, setItems] = useState<ChatConversationSummary[] | null>(null);
    const [page, setPage] = useState({ current: 1, last: 1 });
    const [loadingMore, setLoadingMore] = useState(false);
    const [opening, setOpening] = useState<string | null>(null);
    const [error, setError] = useState<string | null>(null);

    const fetchPage = useCallback(
        (n: number, q: string) =>
            sendJson<Page>(
                'GET',
                index.url(rigParam(rigId), {
                    query: { page: n, ...(q ? { search: q } : {}) },
                }),
            ),
        [rigId],
    );

    useEffect(() => {
        if (!open) {
            return;
        }

        let cancelled = false;
        const timer = window.setTimeout(
            () => {
                fetchPage(1, search.trim())
                    .then((res) => {
                        if (!cancelled) {
                            setItems(res.data);
                            setPage({
                                current: res.current_page,
                                last: res.last_page,
                            });
                            setError(null);
                        }
                    })
                    .catch((e: Error) => !cancelled && setError(e.message));
            },
            search ? SEARCH_DELAY_MS : 0,
        );

        return () => {
            cancelled = true;
            window.clearTimeout(timer);
        };
    }, [open, search, fetchPage]);

    async function loadMore() {
        setLoadingMore(true);

        try {
            const res = await fetchPage(page.current + 1, search.trim());
            setItems((cur) => [...(cur ?? []), ...res.data]);
            setPage({ current: res.current_page, last: res.last_page });
        } catch (e) {
            setError((e as Error).message);
        } finally {
            setLoadingMore(false);
        }
    }

    async function openConversation(id: string) {
        setOpening(id);

        try {
            const res = await sendJson<ChatConversationView>(
                'GET',
                show.url({ rig: rigParam(rigId), conversation: id }),
            );
            setOpen(false);
            onOpen(res);
        } catch (e) {
            setError((e as Error).message);
        } finally {
            setOpening(null);
        }
    }

    async function hide(id: string) {
        try {
            await sendJson(
                'DELETE',
                destroy.url({ rig: rigParam(rigId), conversation: id }),
            );
            setItems((cur) =>
                (cur ?? []).filter((c) => c.conversation_id !== id),
            );
        } catch (e) {
            setError((e as Error).message);
        }
    }

    const groups = useMemo(() => {
        const now = new Date();

        return GROUP_ORDER.map((title) => ({
            title,
            items: (items ?? []).filter(
                (c) => groupOf(c.last_at, now) === title,
            ),
        })).filter((g) => g.items.length);
    }, [items]);

    return (
        <Sheet open={open} onOpenChange={setOpen}>
            <SheetTrigger asChild>
                <Button variant="outline" size="sm">
                    <History />
                    Chat history
                </Button>
            </SheetTrigger>
            <SheetContent className="flex w-full flex-col sm:max-w-md">
                <SheetHeader>
                    <SheetTitle>Chat history</SheetTitle>
                    <SheetDescription>
                        Earlier SlicBot conversations on this rig. Open one to
                        read it or keep asking in it.
                    </SheetDescription>
                </SheetHeader>
                <div className="flex min-h-0 flex-1 flex-col gap-4 px-4 pb-4">
                    <Input
                        value={search}
                        onChange={(e) => setSearch(e.target.value)}
                        placeholder="Search questions"
                    />
                    {error && (
                        <p className="text-sm text-destructive-text">{error}</p>
                    )}
                    {items === null ? (
                        <div className="space-y-2">
                            <Skeleton className="h-14" />
                            <Skeleton className="h-14" />
                            <Skeleton className="h-14" />
                        </div>
                    ) : (
                        <div className="min-h-0 flex-1 space-y-5 overflow-y-auto">
                            {groups.map((g) => (
                                <section key={g.title} className="space-y-1">
                                    <h3 className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
                                        {g.title}
                                    </h3>
                                    <ul className="divide-y rounded-lg border">
                                        {g.items.map((c) => (
                                            <ConversationRow
                                                key={c.conversation_id}
                                                c={c}
                                                group={g.title}
                                                current={
                                                    c.own &&
                                                    c.conversation_id ===
                                                        currentId
                                                }
                                                opening={opening}
                                                onOpen={openConversation}
                                                onHide={hide}
                                            />
                                        ))}
                                    </ul>
                                </section>
                            ))}
                            {!groups.length && (
                                <p className="text-sm text-muted-foreground">
                                    {search.trim()
                                        ? 'No conversations match.'
                                        : 'No conversations on this rig yet.'}
                                </p>
                            )}
                            {page.current < page.last && (
                                <Button
                                    variant="outline"
                                    size="sm"
                                    className="w-full"
                                    onClick={loadMore}
                                    disabled={loadingMore}
                                >
                                    {loadingMore && <Spinner />}
                                    Load more
                                </Button>
                            )}
                        </div>
                    )}
                </div>
            </SheetContent>
        </Sheet>
    );
}
