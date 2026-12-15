import { usePage } from '@inertiajs/react';
import { UserAvatar } from '@/components/user-avatar';
import { useEcho } from '@laravel/echo-react';
import { Bot, Eye, MessageSquarePlus, SendHorizonal } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { Button } from '@/components/ui/button';
import {
    Select,
    SelectContent,
    SelectItem,
    SelectTrigger,
    SelectValue,
} from '@/components/ui/select';
import { Spinner } from '@/components/ui/spinner';
import { Textarea } from '@/components/ui/textarea';
import { localTime, rigParam, sendJson } from '@/lib/http';
import { cn } from '@/lib/utils';
import { clear, store } from '@/routes/rigs/chat';
import type { ChatMessage, Rig } from '@/types/portal';

const ANY_PLC = '__any__';

const SPEEDS = [
    { value: 'non_responsive', label: 'Faster' },
    { value: 'responsive', label: 'Responsive' },
] as const;

const ANSWER_TYPES = [
    { value: 'Technician', label: 'Tech' },
    { value: 'Driller', label: 'Driller' },
    { value: 'Management', label: 'Management' },
] as const;

const TEXT_SIZES = ['Small', 'Medium', 'Large', 'Extra large'] as const;

const TEXT_SCALE: Record<(typeof TEXT_SIZES)[number], string> = {
    Small: '0.85rem',
    Medium: '1rem',
    Large: '1.15rem',
    'Extra large': '1.3rem',
};

type Speed = (typeof SPEEDS)[number]['value'];
type AnswerType = (typeof ANSWER_TYPES)[number]['value'];
type TextSize = (typeof TEXT_SIZES)[number];

function storedChoice<T extends string>(
    key: string,
    fallback: T,
    allowed: readonly T[],
): T {
    if (typeof window === 'undefined') {
        return fallback;
    }

    const value = window.localStorage.getItem(key);

    return allowed.includes(value as T) ? (value as T) : fallback;
}

const MARKDOWN =
    'leading-relaxed [&_a]:underline [&_code]:rounded [&_code]:bg-muted [&_code]:px-1 [&_h1]:font-semibold [&_h2]:font-semibold [&_h3]:font-semibold [&_li]:my-0.5 [&_ol]:list-decimal [&_ol]:pl-5 [&_p]:my-2 [&_pre]:overflow-x-auto [&_pre]:rounded-md [&_pre]:bg-muted [&_pre]:p-3 [&_table]:my-2 [&_table]:w-full [&_td]:border [&_td]:px-2 [&_td]:py-1 [&_th]:border [&_th]:px-2 [&_th]:py-1 [&_th]:text-left [&_ul]:list-disc [&_ul]:pl-5 [&>*:first-child]:mt-0 [&>*:last-child]:mb-0';

function Answer({ m, fontSize }: { m: ChatMessage; fontSize: string }) {
    if (m.status === 'pending') {
        return (
            <p className="flex items-center gap-2 text-sm text-muted-foreground">
                <Spinner /> SlicBot is reading the PLC and thinking…
            </p>
        );
    }

    return (
        <div className="space-y-2" style={{ fontSize }}>
            <div className={MARKDOWN}>
                <Markdown remarkPlugins={[remarkGfm]}>
                    {m.answer ?? ''}
                </Markdown>
            </div>
            {m.tech_notes && (
                <details className="rounded-md border px-3 py-2">
                    <summary className="cursor-pointer text-muted-foreground">
                        Technician notes
                    </summary>
                    <div className={`${MARKDOWN} mt-2`}>
                        <Markdown remarkPlugins={[remarkGfm]}>
                            {m.tech_notes}
                        </Markdown>
                    </div>
                </details>
            )}
            <p className="text-xs text-muted-foreground">
                {[
                    m.status === 'error' ? 'Error' : null,
                    m.status === 'answered' ? m.model : null,
                    m.latency_ms
                        ? `${(m.latency_ms / 1000).toFixed(1)}s`
                        : null,
                    m.live_time
                        ? `PLC values from ${localTime(m.live_time)}`
                        : null,
                ]
                    .filter(Boolean)
                    .join(' · ')}
            </p>
        </div>
    );
}

export function SlicbotChat({
    rig,
    initialMessages,
    initialConversationId,
    viewingName = null,
    onConversationChange,
    className,
}: {
    rig: Rig;
    initialMessages: ChatMessage[];
    initialConversationId: string | null;
    /** Set when an Admin opened another user's conversation: shown read-only. */
    viewingName?: string | null;
    onConversationChange?: (id: string | null) => void;
    className?: string;
}) {
    const user = usePage().props.auth.user;
    const userId = user.id;
    const [messages, setMessages] = useState(initialMessages);
    const [viewing, setViewing] = useState(viewingName);
    // A ref, so the websocket listener always compares with the current conversation.
    const conversationRef = useRef(initialConversationId);
    const setConversationId = (id: string | null) => {
        conversationRef.current = id;
        onConversationChange?.(id);
    };
    const [question, setQuestion] = useState('');
    const [plcId, setPlcId] = useState(ANY_PLC);
    const [speed, setSpeed] = useState<Speed>(() =>
        storedChoice(
            'slic.chat.speed',
            'non_responsive',
            SPEEDS.map((s) => s.value),
        ),
    );
    const [answerType, setAnswerType] = useState<AnswerType>(() =>
        storedChoice(
            'slic.chat.answerType',
            'Technician',
            ANSWER_TYPES.map((t) => t.value),
        ),
    );
    const [textSize, setTextSize] = useState<TextSize>(() =>
        storedChoice('slic.chat.textSize', 'Medium', TEXT_SIZES),
    );
    const [sending, setSending] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const bottom = useRef<HTMLDivElement>(null);

    const upsert = (m: ChatMessage) =>
        setMessages((cur) =>
            cur.some((x) => x.id === m.id)
                ? cur.map((x) => (x.id === m.id ? m : x))
                : [...cur, m],
        );

    useEcho<{ message: ChatMessage }>(
        `App.Models.User.${userId}`,
        '.chat.message',
        ({ message }) => {
            if (
                message.rig_id === rig.id &&
                message.conversation_id === conversationRef.current
            ) {
                upsert(message);
            }
        },
        [rig.id],
    );

    useEffect(() => {
        bottom.current?.scrollIntoView({ block: 'end' });
    }, [messages]);

    const pending = messages.some((m) => m.status === 'pending');
    const fontSize = TEXT_SCALE[textSize];

    useEffect(() => {
        window.localStorage.setItem('slic.chat.speed', speed);
        window.localStorage.setItem('slic.chat.answerType', answerType);
        window.localStorage.setItem('slic.chat.textSize', textSize);
    }, [speed, answerType, textSize]);

    async function send() {
        const q = question.trim();

        if (!q || sending) {
            return;
        }

        setSending(true);
        setError(null);

        try {
            // Another user's conversation is read-only: a question starts a new one.
            const target = viewing
                ? await startConversation()
                : conversationRef.current;
            const res = await sendJson<{ message: ChatMessage }>(
                'POST',
                store.url(rigParam(rig.id)),
                {
                    question: q,
                    plc_id: plcId === ANY_PLC ? null : plcId,
                    role: answerType,
                    response_mode: speed,
                    conversation_id: target,
                },
            );
            if (res.message.conversation_id !== conversationRef.current) {
                setConversationId(res.message.conversation_id);
            }
            upsert(res.message);
            setQuestion('');
        } catch (e) {
            setError(e instanceof Error ? e.message : String(e));
        } finally {
            setSending(false);
        }
    }

    /** A fresh conversation id; earlier conversations stay in the history. */
    async function startConversation(): Promise<string> {
        const res = await sendJson<{ conversation_id: string }>(
            'DELETE',
            clear.url(rigParam(rig.id)),
        );
        setMessages([]);
        setViewing(null);
        setConversationId(res.conversation_id);

        return res.conversation_id;
    }

    async function newConversation() {
        try {
            await startConversation();
        } catch (e) {
            setError(e instanceof Error ? e.message : String(e));
        }
    }

    return (
        <div
            className={cn(
                'flex min-h-0 flex-1 flex-col overflow-hidden rounded-xl border',
                className,
            )}
        >
            {viewing && (
                <div className="flex shrink-0 items-center gap-2 border-b bg-muted/50 px-4 py-2 text-sm text-muted-foreground">
                    <Eye className="size-4 shrink-0" />
                    Viewing {viewing}&apos;s conversation. Asking a question
                    starts a new conversation of your own.
                </div>
            )}
            <div className="min-h-0 flex-1 space-y-6 overflow-y-auto p-4">
                {!messages.length && (
                    <div className="flex flex-col items-center gap-2 py-16 text-center text-muted-foreground">
                        <Bot className="size-8" />
                        <p className="text-sm">
                            Ask SlicBot about {rig.name}. It reads the PLCs the
                            question is about, and the rig's manuals, before
                            answering.
                        </p>
                    </div>
                )}
                {messages.map((m) => (
                    <div key={m.id} className="space-y-3">
                        <div className="flex items-end justify-end gap-3">
                            <div
                                className="w-fit max-w-[85%] rounded-2xl rounded-br-sm bg-primary px-4 py-2 whitespace-pre-wrap text-primary-foreground"
                                style={{ fontSize }}
                            >
                                {m.question}
                            </div>
                            <UserAvatar
                                user={user}
                                className="size-7 shrink-0 text-xs"
                            />
                        </div>
                        <div className="flex max-w-[95%] gap-3">
                            <div className="flex size-7 shrink-0 items-center justify-center rounded-full bg-muted">
                                <Bot className="size-4" />
                            </div>
                            <div className="min-w-0 flex-1">
                                <Answer m={m} fontSize={fontSize} />
                            </div>
                        </div>
                    </div>
                ))}
                <div ref={bottom} />
            </div>

            <form
                className="shrink-0 space-y-2 border-t bg-background p-3"
                onSubmit={(e) => {
                    e.preventDefault();
                    void send();
                }}
            >
                <Textarea
                    value={question}
                    onChange={(e) => setQuestion(e.target.value)}
                    onKeyDown={(e) => {
                        if (e.key === 'Enter' && !e.shiftKey) {
                            e.preventDefault();
                            void send();
                        }
                    }}
                    placeholder="Ask about alarms, values or procedures…"
                    className="max-h-48 resize-none md:text-[1em]"
                    style={{ fontSize }}
                    maxLength={4000}
                />
                {error && <p className="text-sm text-destructive">{error}</p>}
                <div className="flex flex-wrap items-center gap-2">
                    <Select value={plcId} onValueChange={setPlcId}>
                        <SelectTrigger size="sm" className="w-48">
                            <SelectValue />
                        </SelectTrigger>
                        <SelectContent side="top" align="start">
                            <SelectItem value={ANY_PLC}>
                                All PLCs — SlicBot chooses
                            </SelectItem>
                            {rig.plcs.map((p) => (
                                <SelectItem
                                    key={p.id}
                                    value={p.id}
                                    disabled={!p.online}
                                >
                                    {p.name}
                                    {p.online ? '' : ' (offline)'}
                                </SelectItem>
                            ))}
                        </SelectContent>
                    </Select>
                    <Select
                        value={speed}
                        onValueChange={(value) => setSpeed(value as Speed)}
                    >
                        <SelectTrigger
                            size="sm"
                            className="w-44"
                            aria-label="Response speed"
                        >
                            <span className="text-muted-foreground">Speed</span>
                            <SelectValue />
                        </SelectTrigger>
                        <SelectContent side="top" align="start">
                            {SPEEDS.map((s) => (
                                <SelectItem key={s.value} value={s.value}>
                                    {s.label}
                                </SelectItem>
                            ))}
                        </SelectContent>
                    </Select>
                    <Select
                        value={textSize}
                        onValueChange={(value) =>
                            setTextSize(value as TextSize)
                        }
                    >
                        <SelectTrigger
                            size="sm"
                            className="w-44"
                            aria-label="Text size"
                        >
                            <span className="text-muted-foreground">Text</span>
                            <SelectValue />
                        </SelectTrigger>
                        <SelectContent side="top" align="start">
                            {TEXT_SIZES.map((size) => (
                                <SelectItem key={size} value={size}>
                                    {size}
                                </SelectItem>
                            ))}
                        </SelectContent>
                    </Select>
                    <Select
                        value={answerType}
                        onValueChange={(value) =>
                            setAnswerType(value as AnswerType)
                        }
                    >
                        <SelectTrigger
                            size="sm"
                            className="w-40"
                            aria-label="Answer type"
                        >
                            <span className="text-muted-foreground">
                                Answer
                            </span>
                            <SelectValue />
                        </SelectTrigger>
                        <SelectContent side="top" align="start">
                            {ANSWER_TYPES.map((t) => (
                                <SelectItem key={t.value} value={t.value}>
                                    {t.label}
                                </SelectItem>
                            ))}
                        </SelectContent>
                    </Select>
                    <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={newConversation}
                        disabled={!messages.length || pending}
                    >
                        <MessageSquarePlus />
                        New conversation
                    </Button>
                    <Button
                        type="submit"
                        size="sm"
                        className="ml-auto"
                        disabled={!question.trim() || sending}
                    >
                        {sending ? <Spinner /> : <SendHorizonal />}
                        Ask SlicBot
                    </Button>
                </div>
            </form>
        </div>
    );
}
