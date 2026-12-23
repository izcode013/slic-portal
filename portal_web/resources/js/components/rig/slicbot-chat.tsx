import { Link, usePage } from '@inertiajs/react';
import { UserAvatar } from '@/components/user-avatar';
import { useEcho } from '@laravel/echo-react';
import {
    Bot,
    Eye,
    MessageSquarePlus,
    Paperclip,
    SendHorizonal,
    Square,
    X,
} from 'lucide-react';
import { type ReactNode, useEffect, useRef, useState } from 'react';
import Markdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {
    AnswerProgress,
    newRequestId,
    RetryButton,
    TOO_SLOW_MESSAGE,
} from '@/components/rig/answer-progress';
import { Button, buttonVariants } from '@/components/ui/button';
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog';
import {
    Select,
    SelectContent,
    SelectItem,
    SelectTrigger,
    SelectValue,
} from '@/components/ui/select';
import { Spinner } from '@/components/ui/spinner';
import { Textarea } from '@/components/ui/textarea';
import { isTagHistoryHref } from '@/lib/chat-links';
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

const IMAGE_TYPES = ['image/png', 'image/jpeg', 'image/webp'];
const IMAGE_MAX_SIDE = 1600;
const IMAGE_MAX_BYTES = 4 * 1024 * 1024;

type Attachment = { blob: Blob; url: string };

/** Shrink to IMAGE_MAX_SIDE; JPEG unless the PNG really uses transparency. */
async function prepareImage(file: File): Promise<Blob> {
    if (!IMAGE_TYPES.includes(file.type)) {
        throw new Error('Only PNG, JPEG or WebP pictures can be sent.');
    }

    let bitmap: ImageBitmap;
    try {
        bitmap = await createImageBitmap(file);
    } catch {
        throw new Error('That picture could not be read.');
    }

    const scale = Math.min(
        1,
        IMAGE_MAX_SIDE / Math.max(bitmap.width, bitmap.height),
    );
    const canvas = document.createElement('canvas');
    canvas.width = Math.max(1, Math.round(bitmap.width * scale));
    canvas.height = Math.max(1, Math.round(bitmap.height * scale));
    const ctx = canvas.getContext('2d');
    if (!ctx) {
        bitmap.close();
        throw new Error('That picture could not be read.');
    }
    ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    bitmap.close();

    const keepPng = file.type === 'image/png' && hasTransparency(ctx, canvas);
    if (!keepPng) {
        // JPEG has no alpha; flatten onto white instead of black.
        ctx.globalCompositeOperation = 'destination-over';
        ctx.fillStyle = '#fff';
        ctx.fillRect(0, 0, canvas.width, canvas.height);
    }

    const blob = await new Promise<Blob | null>((resolve) =>
        canvas.toBlob(
            resolve,
            keepPng ? 'image/png' : 'image/jpeg',
            keepPng ? undefined : 0.85,
        ),
    );
    if (!blob) {
        throw new Error('That picture could not be read.');
    }
    if (blob.size > IMAGE_MAX_BYTES) {
        throw new Error('Image too large');
    }

    return blob;
}

function hasTransparency(
    ctx: CanvasRenderingContext2D,
    canvas: HTMLCanvasElement,
): boolean {
    const { data } = ctx.getImageData(0, 0, canvas.width, canvas.height);
    for (let i = 3; i < data.length; i += 4) {
        if (data[i] < 255) {
            return true;
        }
    }

    return false;
}

/** Raw base64, without the data: prefix. */
function blobToBase64(blob: Blob): Promise<string> {
    return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => {
            const result =
                typeof reader.result === 'string' ? reader.result : '';
            resolve(result.slice(result.indexOf(',') + 1));
        };
        reader.onerror = () =>
            reject(new Error('That picture could not be read.'));
        reader.readAsDataURL(blob);
    });
}

function firstImageFile(list: DataTransferItemList | FileList): File | null {
    const files: (File | null)[] =
        list instanceof FileList
            ? Array.from(list)
            : Array.from(list)
                  .filter((item) => item.kind === 'file')
                  .map((item) => item.getAsFile());

    return files.find((f) => f?.type.startsWith('image/')) ?? null;
}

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
    'leading-relaxed [&_code]:rounded [&_code]:bg-muted [&_code]:px-1 [&_h1]:font-semibold [&_h2]:font-semibold [&_h3]:font-semibold [&_li]:my-0.5 [&_ol]:list-decimal [&_ol]:pl-5 [&_p]:my-2 [&_pre]:overflow-x-auto [&_pre]:rounded-md [&_pre]:bg-muted [&_pre]:p-3 [&_table]:my-2 [&_table]:w-full [&_td]:border [&_td]:px-2 [&_td]:py-1 [&_th]:border [&_th]:px-2 [&_th]:py-1 [&_th]:text-left [&_ul]:list-disc [&_ul]:pl-5 [&>*:first-child]:mt-0 [&>*:last-child]:mb-0';

/** Render "Open graph" / "Open table" History page links as Inertia buttons; all other links as plain text. */
function AnswerLink({
    href,
    children,
}: {
    href?: string;
    children?: ReactNode;
}) {
    if (isTagHistoryHref(href)) {
        return (
            <Link
                href={href}
                className={cn(
                    buttonVariants({ variant: 'outline', size: 'sm' }),
                    'my-1 mr-2 inline-flex no-underline',
                )}
            >
                {children}
            </Link>
        );
    }

    return <span>{children}</span>;
}

const ANSWER_COMPONENTS: Components = {
    a: AnswerLink,
};

function Answer({
    m,
    fontSize,
    onMessage,
    onRetry,
}: {
    m: ChatMessage;
    fontSize: string;
    onMessage: (m: ChatMessage) => void;
    /** Resend the same question; absent when it cannot be resent here. */
    onRetry?: () => void;
}) {
    if (m.status === 'pending') {
        return (
            <AnswerProgress
                requestId={m.request_id ?? null}
                createdAt={m.created_at}
                fontSize={fontSize}
                onMessage={onMessage}
                onStale={() =>
                    onMessage({
                        ...m,
                        status: 'error',
                        answer: TOO_SLOW_MESSAGE,
                        request_id: null,
                    })
                }
            />
        );
    }

    if (m.status === 'cancelled') {
        return (
            <p className="text-sm text-muted-foreground" style={{ fontSize }}>
                Stopped.
            </p>
        );
    }

    return (
        <div className="space-y-2" style={{ fontSize }}>
            <div className={MARKDOWN}>
                <Markdown
                    remarkPlugins={[remarkGfm]}
                    components={ANSWER_COMPONENTS}
                >
                    {m.answer ?? ''}
                </Markdown>
            </div>
            {m.tech_notes && (
                <details className="rounded-md border px-3 py-2">
                    <summary className="cursor-pointer text-muted-foreground">
                        Technician notes
                    </summary>
                    <div className={`${MARKDOWN} mt-2`}>
                        <Markdown
                            remarkPlugins={[remarkGfm]}
                            components={ANSWER_COMPONENTS}
                        >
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
            {m.status === 'error' && onRetry && (
                <RetryButton onRetry={onRetry} />
            )}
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
    const [stopping, setStopping] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const [attachment, setAttachment] = useState<Attachment | null>(null);
    const [preparing, setPreparing] = useState(false);
    const [dragging, setDragging] = useState(false);
    const [enlarged, setEnlarged] = useState<string | null>(null);
    const bottom = useRef<HTMLDivElement>(null);
    const fileInput = useRef<HTMLInputElement>(null);

    useEffect(
        () => () => {
            if (attachment) {
                URL.revokeObjectURL(attachment.url);
            }
        },
        [attachment],
    );

    async function attach(file: File) {
        setError(null);
        setPreparing(true);
        try {
            const blob = await prepareImage(file);
            setAttachment({ blob, url: URL.createObjectURL(blob) });
        } catch (e) {
            setError(e instanceof Error ? e.message : String(e));
        } finally {
            setPreparing(false);
        }
    }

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
    const lastId = messages.length ? messages[messages.length - 1].id : null;
    const fontSize = TEXT_SCALE[textSize];

    useEffect(() => {
        window.localStorage.setItem('slic.chat.speed', speed);
        window.localStorage.setItem('slic.chat.answerType', answerType);
        window.localStorage.setItem('slic.chat.textSize', textSize);
    }, [speed, answerType, textSize]);

    /** Queue one question; true when the server accepted it. */
    async function submit(body: {
        question: string;
        image?: string;
        plc_id: string | null;
        role: string | null;
        response_mode: string | null;
    }): Promise<boolean> {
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
                    ...body,
                    conversation_id: target,
                    request_id: newRequestId(),
                },
            );
            if (res.message.conversation_id !== conversationRef.current) {
                setConversationId(res.message.conversation_id);
            }
            upsert(res.message);

            return true;
        } catch (e) {
            setError(e instanceof Error ? e.message : String(e));

            return false;
        } finally {
            setSending(false);
        }
    }

    async function send() {
        const q = question.trim();

        if ((!q && !attachment) || sending || preparing) {
            return;
        }

        let image: string | undefined;
        try {
            image = attachment
                ? await blobToBase64(attachment.blob)
                : undefined;
        } catch (e) {
            setError(e instanceof Error ? e.message : String(e));

            return;
        }
        const ok = await submit({
            question: q,
            image,
            plc_id: plcId === ANY_PLC ? null : plcId,
            role: answerType,
            response_mode: speed,
        });
        if (ok) {
            setQuestion('');
            setAttachment(null);
        }
    }

    /** "Try again": the same question, PLC, answer type, speed and picture. */
    async function retry(m: ChatMessage) {
        if (sending || pending) {
            return;
        }
        let image: string | undefined;
        if (m.image_url) {
            try {
                const res = await fetch(m.image_url);
                if (!res.ok) {
                    throw new Error('The picture could not be loaded again.');
                }
                image = await blobToBase64(await res.blob());
            } catch (e) {
                setError(e instanceof Error ? e.message : String(e));

                return;
            }
        }
        await submit({
            question: m.question,
            image,
            plc_id: m.plc_id,
            role: m.answer_role,
            response_mode: m.response_mode,
        });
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

    async function stopPending() {
        const pendingMsg = [...messages]
            .reverse()
            .find((m) => m.status === 'pending');
        if (!pendingMsg || stopping) {
            return;
        }
        setStopping(true);
        setError(null);
        try {
            const res = await sendJson<{ message: ChatMessage }>(
                'POST',
                `/rigs/${rigParam(rig.id)}/chat/messages/${pendingMsg.id}/stop`,
            );
            upsert(res.message);
        } catch (e) {
            setError(e instanceof Error ? e.message : String(e));
        } finally {
            setStopping(false);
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
                            Ask SlicBot about {rig.name}. It checks the stored
                            PLC programs, logged live values, and the rig's
                            manuals before answering.
                        </p>
                    </div>
                )}
                {messages.map((m) => (
                    <div key={m.id} className="space-y-3">
                        <div className="flex items-end justify-end gap-3">
                            <div className="flex max-w-[85%] flex-col items-end gap-1">
                                {m.image_url && (
                                    <button
                                        type="button"
                                        className="overflow-hidden rounded-xl border"
                                        title="Open picture"
                                        onClick={() =>
                                            setEnlarged(m.image_url ?? null)
                                        }
                                    >
                                        <img
                                            src={m.image_url}
                                            alt="Attached picture"
                                            className="max-h-40 max-w-60 object-contain"
                                        />
                                    </button>
                                )}
                                {m.question && (
                                    <div
                                        className="w-fit rounded-2xl rounded-br-sm bg-primary px-4 py-2 whitespace-pre-wrap text-primary-foreground"
                                        style={{ fontSize }}
                                    >
                                        {m.question}
                                    </div>
                                )}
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
                                <Answer
                                    m={m}
                                    fontSize={fontSize}
                                    onMessage={upsert}
                                    onRetry={
                                        (m.question || m.image_url) &&
                                        m.id === lastId
                                            ? () => void retry(m)
                                            : undefined
                                    }
                                />
                            </div>
                        </div>
                    </div>
                ))}
                <div ref={bottom} />
            </div>

            <Dialog
                open={enlarged !== null}
                onOpenChange={(open) => !open && setEnlarged(null)}
            >
                <DialogContent className="sm:max-w-4xl">
                    <DialogTitle>Attached picture</DialogTitle>
                    {enlarged && (
                        <img
                            src={enlarged}
                            alt="Attached picture"
                            className="max-h-[75vh] w-full object-contain"
                        />
                    )}
                </DialogContent>
            </Dialog>

            <form
                className={cn(
                    'shrink-0 space-y-2 border-t bg-background p-3',
                    dragging && 'bg-muted ring-2 ring-primary ring-inset',
                )}
                onSubmit={(e) => {
                    e.preventDefault();
                    void send();
                }}
                onDragOver={(e) => {
                    if (e.dataTransfer.types.includes('Files')) {
                        e.preventDefault();
                        setDragging(true);
                    }
                }}
                onDragLeave={(e) => {
                    if (!e.currentTarget.contains(e.relatedTarget as Node)) {
                        setDragging(false);
                    }
                }}
                onDrop={(e) => {
                    const file = firstImageFile(e.dataTransfer.files);
                    setDragging(false);
                    if (file) {
                        e.preventDefault();
                        void attach(file);
                    }
                }}
            >
                {(attachment || preparing) && (
                    <div className="flex items-start gap-2">
                        {attachment ? (
                            <div className="relative">
                                <img
                                    src={attachment.url}
                                    alt="Picture to send"
                                    className="h-16 max-w-32 rounded-md border object-cover"
                                />
                                <button
                                    type="button"
                                    className="absolute -top-2 -right-2 flex size-5 items-center justify-center rounded-full bg-foreground text-background"
                                    title="Remove picture"
                                    onClick={() => setAttachment(null)}
                                >
                                    <X className="size-3" />
                                    <span className="sr-only">
                                        Remove picture
                                    </span>
                                </button>
                            </div>
                        ) : (
                            <div className="flex h-16 w-20 items-center justify-center rounded-md border">
                                <Spinner />
                            </div>
                        )}
                    </div>
                )}
                <input
                    ref={fileInput}
                    type="file"
                    accept={IMAGE_TYPES.join(',')}
                    className="hidden"
                    onChange={(e) => {
                        const file = e.target.files?.[0];
                        e.target.value = '';
                        if (file) {
                            void attach(file);
                        }
                    }}
                />
                <Textarea
                    value={question}
                    onPaste={(e) => {
                        // Excel and Word put a picture next to the text; text wins.
                        if (e.clipboardData.types.includes('text/plain')) {
                            return;
                        }
                        const file = firstImageFile(e.clipboardData.items);
                        if (file) {
                            e.preventDefault();
                            void attach(file);
                        }
                    }}
                    onChange={(e) => setQuestion(e.target.value)}
                    onKeyDown={(e) => {
                        if (e.key === 'Enter' && !e.shiftKey) {
                            e.preventDefault();
                            void send();
                        }
                    }}
                    placeholder="Ask about alarms, values or procedures… (you can paste a picture)"
                    className="max-h-48 resize-none md:text-[1em]"
                    style={{ fontSize }}
                    maxLength={4000}
                />
                {error && (
                    <p className="text-sm text-destructive-text">{error}</p>
                )}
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
                        type="button"
                        variant="ghost"
                        size="sm"
                        title="Attach picture"
                        onClick={() => fileInput.current?.click()}
                        disabled={preparing || sending}
                    >
                        <Paperclip />
                        Attach picture
                    </Button>
                    {pending ? (
                        <Button
                            type="button"
                            size="sm"
                            variant="destructive"
                            className="ml-auto"
                            disabled={stopping}
                            title="Stop SlicBot"
                            onClick={() => void stopPending()}
                        >
                            {stopping ? (
                                <Spinner />
                            ) : (
                                <Square className="size-3.5 fill-current" />
                            )}
                            Stop
                        </Button>
                    ) : (
                        <Button
                            type="submit"
                            size="sm"
                            className="ml-auto"
                            disabled={
                                (!question.trim() && !attachment) ||
                                sending ||
                                preparing
                            }
                        >
                            {sending ? <Spinner /> : <SendHorizonal />}
                            Ask SlicBot
                        </Button>
                    )}
                </div>
            </form>
        </div>
    );
}
