import { Head, Link, router, usePage } from '@inertiajs/react';
import { Bot, Cpu, LayoutDashboard } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import { ChatHistorySheet } from '@/components/rig/chat-history-sheet';
import {
    KnowledgePane,
    KnowledgeSheet,
} from '@/components/rig/knowledge-sheet';
import type { LadderJumpTarget } from '@/components/rig/plc-ladder';
import {
    parsePanel,
    PlcOverview,
    plcTabLabel,
} from '@/components/rig/plc-overview';
import { RigOverview } from '@/components/rig/rig-overview';
import { SlicbotChat } from '@/components/rig/slicbot-chat';
import { StatusDot } from '@/components/status-dot';
import { Badge } from '@/components/ui/badge';
import { useRig } from '@/hooks/use-rigs';
import { rigParam, sendJson } from '@/lib/http';
import { cn } from '@/lib/utils';
import { show as rigShow, watch } from '@/routes/rigs';
import type {
    ChatConversationView,
    ChatMessage,
    KbDoc,
    Rig,
} from '@/types/portal';

type Tab = 'overview' | 'plcs' | 'chat';

type Props = {
    rig: Rig;
    tab: Tab;
    channel: string;
    messages: ChatMessage[];
    conversationId: string | null;
    docs?: KbDoc[];
};

type ChatView = {
    key: number;
    id: string | null;
    messages: ChatMessage[];
    viewing: string | null;
};

const TABS: { id: Tab; label: string; icon: typeof Cpu }[] = [
    { id: 'overview', label: 'Overview', icon: LayoutDashboard },
    { id: 'plcs', label: 'PLCs', icon: Cpu },
    { id: 'chat', label: 'SlicBot', icon: Bot },
];

const HEARTBEAT_MS = 45_000;

export default function RigShow({
    rig: initial,
    tab,
    channel,
    messages,
    conversationId,
    docs,
}: Props) {
    const [chat, setChat] = useState<ChatView>({
        key: 0,
        id: conversationId,
        messages,
        viewing: null,
    });
    const [currentId, setCurrentId] = useState(conversationId);
    // Live status from the rigs channel wins over the copy rendered with the page.
    const rig = useRig(initial.id) ?? initial;
    const online = rig.plc_online > 0;
    const query = new URL(usePage().url, window.location.origin).searchParams;
    const splitId = query.get('split');
    const selectedPlcId = tab === 'plcs' ? query.get('plc') : null;
    const selectedPlc = selectedPlcId
        ? rig.plcs.find((p) => p.id === selectedPlcId)
        : undefined;
    const initialPanel = parsePanel(query.get('panel'));
    const initialTarget = useMemo<LadderJumpTarget | null>(() => {
        const block = query.get('block') ?? '';
        const search = query.get('q')?.trim() ?? '';
        const net = Number(query.get('network'));
        const network = Number.isFinite(net) && net > 0 ? net : null;
        if (!block && !search) {
            return null;
        }

        return {
            block,
            network,
            nonce: Date.now(),
            searchQuery: search || null,
        };
        // Read once per selected PLC; later URL edits come from the panel itself.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [selectedPlcId]);

    function plcsUrl(params: Record<string, string | null | undefined> = {}) {
        const q = Object.fromEntries(
            Object.entries(params).filter(
                (e): e is [string, string] =>
                    typeof e[1] === 'string' && e[1] !== '',
            ),
        );

        return rigShow.url(
            { rig: rigParam(rig.id), tab: 'plcs' },
            Object.keys(q).length ? { query: q } : undefined,
        );
    }

    /** Client-side: no reload, but a history entry so the back button works. */
    function selectPlc(plcId: string | null) {
        router.push({
            url: plcsUrl({ plc: plcId }),
            preserveState: true,
            preserveScroll: false,
        });
        window.scrollTo({ top: 0 });
    }

    function rememberPanel(panel: string | null) {
        if (!selectedPlcId) {
            return;
        }
        const keepTarget = panel === 'ladder';
        const url = plcsUrl({
            plc: selectedPlcId,
            panel,
            block: keepTarget ? query.get('block') : null,
            network: keepTarget ? query.get('network') : null,
            q: keepTarget ? query.get('q') : null,
        });
        if (url !== window.location.pathname + window.location.search) {
            router.replace({ url, preserveState: true, preserveScroll: true });
        }
    }
    const listed = docs?.find((d) => d.id === splitId);
    const splitDoc: KbDoc | null =
        tab === 'chat' && splitId
            ? (listed ?? {
                  id: splitId,
                  title: 'Document',
                  file_name: '',
                  mime: 'application/pdf',
                  size_bytes: 0,
                  size_label: '',
                  rig_id: rig.id,
                  notes: '',
                  uploaded_at: '',
              })
            : null;

    function openBesideChat(doc: KbDoc) {
        router.visit(
            rigShow.url(
                { rig: rigParam(rig.id), tab: 'chat' },
                { query: { split: doc.id } },
            ),
            { preserveState: tab === 'chat', preserveScroll: true },
        );
    }

    function openConversation(conv: ChatConversationView) {
        setChat((cur) => ({
            key: cur.key + 1,
            id: conv.own ? conv.conversation_id : null,
            messages: conv.messages,
            viewing: conv.own ? null : conv.user.name,
        }));

        if (conv.own) {
            setCurrentId(conv.conversation_id);
        }

        if (tab !== 'chat') {
            router.visit(rigShow.url({ rig: rigParam(rig.id), tab: 'chat' }), {
                preserveState: true,
                preserveScroll: true,
            });
        }
    }

    function closeSplit() {
        router.visit(rigShow.url({ rig: rigParam(rig.id), tab: 'chat' }), {
            preserveState: true,
            preserveScroll: true,
            replace: true,
        });
    }

    useEffect(() => {
        const beat = () =>
            sendJson('POST', watch.url(rigParam(rig.id))).catch(() => {});
        const timer = window.setInterval(beat, HEARTBEAT_MS);

        return () => window.clearInterval(timer);
    }, [rig.id]);

    return (
        <>
            <Head title={rig.name} />
            <div
                className={cn(
                    'flex flex-1 flex-col gap-4 p-4',
                    // Chat: lock to the viewport so the title, tabs and ask bar stay put.
                    tab === 'chat' &&
                        'h-[calc(100dvh-4rem)] max-h-[calc(100dvh-4rem)] overflow-hidden md:h-svh md:max-h-svh',
                )}
            >
                {/* A selected PLC takes over the page: drop the rig header so the ladder gets the height. */}
                <div
                    className={cn(
                        'flex shrink-0 flex-wrap items-start justify-between gap-3',
                        selectedPlc && 'hidden',
                    )}
                >
                    <div className="min-w-0">
                        <h1 className="flex items-center gap-2 text-xl font-semibold">
                            {rig.name}
                            <Badge
                                className={
                                    online
                                        ? 'border-transparent bg-emerald-600 text-white dark:bg-success dark:text-success-foreground'
                                        : 'border-transparent bg-red-600 text-white dark:bg-muted dark:text-foreground'
                                }
                            >
                                <StatusDot
                                    online={online}
                                    className={
                                        online
                                            ? 'bg-white shadow-none'
                                            : 'bg-white/90 shadow-none'
                                    }
                                />
                                {online ? 'Online' : 'Offline'}
                            </Badge>
                        </h1>
                        <p className="text-sm text-muted-foreground">
                            {rig.site || 'No site set'}
                        </p>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                        <ChatHistorySheet
                            rigId={rig.id}
                            currentId={currentId}
                            onOpen={openConversation}
                        />
                        <KnowledgeSheet docs={docs} onSplit={openBesideChat} />
                    </div>
                </div>

                <nav className="flex h-9 w-full shrink-0 items-center rounded-lg bg-muted p-[3px] text-muted-foreground">
                    {TABS.map((t) => {
                        const plcTab = t.id === 'plcs' && selectedPlc;
                        const className = cn(
                            'inline-flex h-full min-w-0 flex-1 items-center justify-center gap-1.5 rounded-md px-3 text-sm font-medium transition-colors [&_svg]:size-4 [&_svg]:shrink-0',
                            tab === t.id
                                ? 'bg-primary text-primary-foreground shadow-sm'
                                : 'hover:bg-background/60 hover:text-foreground',
                        );

                        // On a selected PLC the PLCs tab is renamed; clicking it goes back to the table.
                        return plcTab ? (
                            <button
                                key={t.id}
                                type="button"
                                aria-current="page"
                                title={selectedPlc.name}
                                onClick={() => selectPlc(null)}
                                className={className}
                            >
                                <t.icon />
                                <span className="truncate">
                                    {plcTabLabel(selectedPlc.name)}
                                </span>
                            </button>
                        ) : (
                            <Link
                                key={t.id}
                                aria-current={tab === t.id ? 'page' : undefined}
                                href={rigShow.url({
                                    rig: rigParam(rig.id),
                                    tab: t.id === 'overview' ? undefined : t.id,
                                })}
                                preserveScroll
                                prefetch
                                className={className}
                            >
                                <t.icon />
                                {t.label}
                            </Link>
                        );
                    })}
                </nav>

                <div
                    className={
                        tab === 'chat'
                            ? splitDoc
                                ? 'grid min-h-0 flex-1 grid-cols-1 gap-4 overflow-hidden md:grid-cols-2'
                                : 'flex min-h-0 flex-1 flex-col overflow-hidden'
                            : 'flex min-h-0 flex-1 flex-col'
                    }
                >
                    {tab === 'chat' ? (
                        <SlicbotChat
                            key={`${rig.id}:${chat.key}`}
                            rig={rig}
                            initialMessages={chat.messages}
                            initialConversationId={chat.id}
                            viewingName={chat.viewing}
                            onConversationChange={setCurrentId}
                            className="min-h-0 flex-1 overflow-hidden"
                        />
                    ) : tab === 'plcs' ? (
                        <PlcOverview
                            rig={rig}
                            channel={channel}
                            selectedPlc={selectedPlcId}
                            initialPanel={initialPanel}
                            initialTarget={initialTarget}
                            docs={docs}
                            onSplit={openBesideChat}
                            onSelect={selectPlc}
                            onPanelChange={rememberPanel}
                        />
                    ) : (
                        <RigOverview rig={rig} docs={docs} />
                    )}
                    {splitDoc && tab === 'chat' && (
                        <KnowledgePane
                            doc={splitDoc}
                            onClose={closeSplit}
                            className="h-full min-h-0"
                        />
                    )}
                </div>
            </div>
        </>
    );
}

RigShow.layout = {
    breadcrumbs: [],
};
