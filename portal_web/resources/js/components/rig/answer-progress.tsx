import { Check, RotateCcw } from 'lucide-react';
import { memo, useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import type { ChatMessage } from '@/types/portal';

export type ProgressStep = { t: number; text: string };

type Progress = {
    known: boolean;
    done: boolean;
    elapsed_s: number;
    steps: ProgressStep[];
    /** Sent once the question is no longer pending (answered, failed, or too slow). */
    message?: ChatMessage;
};

/** Same limit and text as the server's safety net (ChatMessage::STALE_AFTER_SECONDS). */
export const STALE_AFTER_MS = 360_000;
export const TOO_SLOW_MESSAGE =
    'SlicBot took too long to answer. Please try again.';

const FIRST_POLL_MS = 500;
const POLL_MS = 2000;
const SLOW_POLL_MS = 4000;
const SLOW_AFTER_MS = 60_000;
const MAX_DETAIL_STEPS = 8;

/** Request ids being polled in this tab, so one question never has two pollers. */
const polling = new Set<string>();

/** A v4 UUID; crypto.randomUUID only exists on https or localhost. */
export function newRequestId(): string {
    if (typeof crypto.randomUUID === 'function') {
        return crypto.randomUUID();
    }
    const b = crypto.getRandomValues(new Uint8Array(16));
    b[6] = (b[6] & 0x0f) | 0x40;
    b[8] = (b[8] & 0x3f) | 0x80;
    const h = Array.from(b, (x) => x.toString(16).padStart(2, '0')).join('');

    return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

/**
 * Polls /chat/progress while mounted: first after 0.5 s, then every 2 s, every 4 s after
 * the first minute. Skips while a poll is in flight, pauses while the tab is hidden, and
 * stops when the API says done or the component unmounts (answer, error, stop, leaving).
 */
function useProgressSteps(
    requestId: string | null,
    onMessage: (m: ChatMessage) => void,
): ProgressStep[] {
    const [steps, setSteps] = useState<ProgressStep[]>([]);
    const messageRef = useRef(onMessage);
    useEffect(() => {
        messageRef.current = onMessage;
    });

    useEffect(() => {
        if (!requestId || polling.has(requestId)) {
            return;
        }
        polling.add(requestId);
        const started = Date.now();
        let timer: ReturnType<typeof setTimeout> | null = null;
        let inflight: AbortController | null = null;
        let stopped = false;

        const schedule = (ms: number) => {
            if (timer) {
                clearTimeout(timer);
            }
            timer = setTimeout(poll, ms);
        };
        const nextDelay = () =>
            Date.now() - started > SLOW_AFTER_MS ? SLOW_POLL_MS : POLL_MS;

        async function poll() {
            timer = null;
            if (stopped || document.visibilityState === 'hidden') {
                return;
            }
            if (inflight) {
                schedule(nextDelay());

                return;
            }
            const ctrl = new AbortController();
            inflight = ctrl;
            try {
                const res = await fetch(
                    `/chat/progress/${encodeURIComponent(requestId!)}`,
                    {
                        headers: { Accept: 'application/json' },
                        signal: ctrl.signal,
                    },
                );
                const body = res.ok
                    ? ((await res.json()) as Partial<Progress>)
                    : null;
                if (stopped) {
                    return;
                }
                if (body && Array.isArray(body.steps)) {
                    const next = body.steps.filter(
                        (s): s is ProgressStep =>
                            typeof s?.text === 'string' && s.text !== '',
                    );
                    setSteps((cur) =>
                        cur.length === next.length &&
                        cur.every((s, i) => s.text === next[i].text)
                            ? cur
                            : next,
                    );
                }
                if (body?.done) {
                    stopped = true;
                    if (body.message) {
                        messageRef.current(body.message);
                    }

                    return;
                }
            } catch {
                // A missed poll just keeps the last line; the next one tries again.
            } finally {
                if (inflight === ctrl) {
                    inflight = null;
                }
            }
            if (!stopped) {
                schedule(nextDelay());
            }
        }

        const onVisibility = () => {
            if (document.visibilityState === 'hidden') {
                if (timer) {
                    clearTimeout(timer);
                    timer = null;
                }
            } else if (!stopped && !timer && !inflight) {
                schedule(FIRST_POLL_MS);
            }
        };

        schedule(FIRST_POLL_MS);
        document.addEventListener('visibilitychange', onVisibility);

        return () => {
            stopped = true;
            polling.delete(requestId);
            if (timer) {
                clearTimeout(timer);
            }
            inflight?.abort();
            document.removeEventListener('visibilitychange', onVisibility);
        };
    }, [requestId]);

    return steps;
}

export function RetryButton({ onRetry }: { onRetry: () => void }) {
    return (
        <Button type="button" size="sm" variant="outline" onClick={onRetry}>
            <RotateCcw />
            Try again
        </Button>
    );
}

/** "12 s", "1 min 05 s". Ticks on its own so the chat list does not re-render. */
const Elapsed = memo(function Elapsed({ since }: { since: number }) {
    const [now, setNow] = useState(() => Date.now());
    useEffect(() => {
        const id = setInterval(() => setNow(Date.now()), 1000);

        return () => clearInterval(id);
    }, []);
    const s = Math.max(0, Math.floor((now - since) / 1000));
    const text =
        s < 60
            ? `${s} s`
            : `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, '0')} s`;

    return (
        <span
            className="shrink-0 text-xs text-muted-foreground tabular-nums"
            aria-hidden
        >
            {text}
        </span>
    );
});

/** The current line, cross-fading from the previous one (opacity only). */
function StatusLine({ text }: { text: string }) {
    const [lines, setLines] = useState<{
        cur: string;
        prev: string | null;
        n: number;
    }>({ cur: text, prev: null, n: 0 });
    if (lines.cur !== text) {
        setLines({ cur: text, prev: lines.cur, n: lines.n + 1 });
    }

    return (
        <div className="grid min-w-0" aria-hidden>
            {lines.prev !== null && (
                <span
                    key={`prev-${lines.n}`}
                    className="col-start-1 row-start-1 animate-fade-out truncate motion-reduce:hidden"
                >
                    {lines.prev}
                </span>
            )}
            <span
                key={`cur-${lines.n}`}
                className={cn(
                    'col-start-1 row-start-1 truncate',
                    lines.n > 0 && 'animate-fade-in motion-reduce:animate-none',
                )}
                title={lines.cur}
            >
                {lines.cur}
            </span>
        </div>
    );
}

/**
 * Shown in place of a pending answer: the API's current step, a thin indeterminate bar,
 * the time so far, and the earlier steps under "Show details".
 */
export function AnswerProgress({
    requestId,
    createdAt,
    fontSize,
    onMessage,
    onStale,
}: {
    requestId: string | null;
    createdAt: string | null;
    fontSize: string;
    /** The final message from the progress poll (answer or failure). */
    onMessage: (m: ChatMessage) => void;
    /** Past the server's limit: the parent shows the "took too long" failure instead. */
    onStale: () => void;
}) {
    const [open, setOpen] = useState(false);
    const since = useRef<number>(0);
    if (since.current === 0) {
        const created = createdAt ? Date.parse(createdAt) : NaN;
        since.current =
            Number.isFinite(created) && created <= Date.now()
                ? created
                : Date.now();
    }
    // Never count for minutes: past the server's limit the card gives up on its own.
    const staleRef = useRef(onStale);
    useEffect(() => {
        staleRef.current = onStale;
    });
    useEffect(() => {
        const id = setTimeout(
            () => {
                staleRef.current();
                // One last poll lets the server mark it failed too (its own safety net).
                if (requestId) {
                    void fetch(
                        `/chat/progress/${encodeURIComponent(requestId)}`,
                        { headers: { Accept: 'application/json' } },
                    ).catch(() => undefined);
                }
            },
            Math.max(0, since.current + STALE_AFTER_MS - Date.now()),
        );

        return () => clearTimeout(id);
        // Armed once per card; the question's start time does not change.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, []);
    const steps = useProgressSteps(requestId, onMessage);

    const current = steps.length
        ? steps[steps.length - 1].text
        : 'SlicBot is thinking…';
    const shown = steps.slice(-MAX_DETAIL_STEPS);

    return (
        <div
            role="group"
            aria-label="SlicBot is working on the answer"
            className="max-w-xl rounded-lg border bg-card px-3 py-2"
            style={{ fontSize }}
        >
            <div className="flex items-baseline gap-3">
                <div className="min-w-0 flex-1">
                    <StatusLine text={current} />
                    <span className="sr-only" aria-live="polite">
                        {current}
                    </span>
                </div>
                <Elapsed since={since.current} />
            </div>
            <div
                className="mt-2 h-0.5 overflow-hidden rounded-full bg-primary/15"
                aria-hidden
            >
                <div className="h-full w-2/5 animate-progress-sweep rounded-full bg-primary motion-reduce:w-full motion-reduce:animate-none motion-reduce:opacity-60" />
            </div>
            {steps.length > 1 && (
                <div className="mt-1.5">
                    <button
                        type="button"
                        className="text-xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
                        aria-expanded={open}
                        onClick={() => setOpen((v) => !v)}
                    >
                        {open ? 'Hide details' : 'Show details'}
                    </button>
                    {open && (
                        <ol className="mt-1 space-y-0.5 text-xs text-muted-foreground">
                            {shown.map((s, i) => {
                                const isCurrent = i === shown.length - 1;

                                return (
                                    <li
                                        key={`${i}-${s.text}`}
                                        className="flex items-start gap-1.5"
                                    >
                                        {isCurrent ? (
                                            <span
                                                className="mt-1.5 ml-0.5 size-1.5 shrink-0 animate-soft-pulse rounded-full bg-primary motion-reduce:animate-none"
                                                aria-label="In progress"
                                            />
                                        ) : (
                                            <Check
                                                className="mt-0.5 size-3 shrink-0 text-success"
                                                aria-label="Done"
                                            />
                                        )}
                                        <span
                                            className={cn(
                                                isCurrent && 'text-foreground',
                                            )}
                                        >
                                            {s.text}
                                        </span>
                                    </li>
                                );
                            })}
                        </ol>
                    )}
                </div>
            )}
        </div>
    );
}
