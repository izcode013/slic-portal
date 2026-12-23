import { FlaskConical } from 'lucide-react';
import { useState } from 'react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Spinner } from '@/components/ui/spinner';
import { Textarea } from '@/components/ui/textarea';
import { sendJson } from '@/lib/http';

type RecentAnswer = {
    id: number;
    asked_at: string;
    user: string;
    role: string;
    question: string;
    answer: string;
    tech_notes: string;
    model: string;
    status: string;
    sentences: number;
    leaked: string[];
    fallback: 'empty' | 'safe' | null;
    raw_logged: boolean;
};

export type AnswerFilterData = {
    error?: string;
    prompt_version?: string;
    technical_roles?: string[];
    rules?: { label: string; pattern: string }[];
    retry_note?: string;
    safe_answer?: string;
    empty_answer?: string;
    recent?: RecentAnswer[];
};

type TestResult = {
    answer: string;
    tech_notes: string;
    violations: string[];
    result: string;
    sentences: number;
};

const SAMPLE =
    'Pump 1 is waiting for the tank. TP1_CNTRL Network 8 keeps the latch off because the level is below the set point.';

function Section({
    title,
    children,
}: {
    title: string;
    children: React.ReactNode;
}) {
    return (
        <section className="space-y-2 rounded-lg border p-4">
            <h3 className="font-medium">{title}</h3>
            {children}
        </section>
    );
}

function Tester() {
    const [text, setText] = useState(SAMPLE);
    const [result, setResult] = useState<TestResult | null>(null);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState<string | null>(null);

    async function run() {
        setBusy(true);
        setError(null);
        try {
            setResult(
                await sendJson<TestResult>(
                    'POST',
                    '/admin/answer-filter/test',
                    { text },
                ),
            );
        } catch (e) {
            setError((e as Error).message);
        } finally {
            setBusy(false);
        }
    }

    return (
        <Section title="Try the filter">
            <p className="text-sm text-muted-foreground">
                Paste an answer to see what the filter catches and what the
                Driller would see after technical sentences are removed. You can
                include the <code>[DRILLER_ANSWER]</code> and{' '}
                <code>[TECH_NOTES]</code> markers the AI uses. No AI call is
                made.
            </p>
            <Textarea
                value={text}
                onChange={(e) => setText(e.target.value)}
                rows={4}
                maxLength={8000}
            />
            <Button
                type="button"
                size="sm"
                onClick={run}
                disabled={busy || !text.trim()}
            >
                {busy ? <Spinner /> : <FlaskConical />}
                Check
            </Button>
            {error && <p className="text-sm text-destructive-text">{error}</p>}
            {result && (
                <div className="space-y-2 text-sm">
                    <div className="flex flex-wrap items-center gap-1">
                        <span className="text-muted-foreground">Caught:</span>
                        {result.violations.length ? (
                            result.violations.map((v) => (
                                <Badge
                                    key={v}
                                    variant="destructive"
                                    className="font-mono"
                                >
                                    {v}
                                </Badge>
                            ))
                        ) : (
                            <span className="text-emerald-600 dark:text-success">
                                nothing, the answer is clean
                            </span>
                        )}
                    </div>
                    <div className="rounded-md bg-muted p-3">
                        <p className="mb-1 text-xs text-muted-foreground">
                            Driller sees ({result.sentences} sentence
                            {result.sentences === 1 ? '' : 's'})
                        </p>
                        <p>{result.result}</p>
                    </div>
                    {result.tech_notes && (
                        <div className="rounded-md border p-3">
                            <p className="mb-1 text-xs text-muted-foreground">
                                Moved to technician notes
                            </p>
                            <p className="whitespace-pre-wrap">
                                {result.tech_notes}
                            </p>
                        </div>
                    )}
                </div>
            )}
        </Section>
    );
}

function RecentRow({ r }: { r: RecentAnswer }) {
    const problems = [
        r.leaked.length ? `leaked: ${r.leaked.join(', ')}` : null,
        r.sentences > 3 ? `${r.sentences} sentences` : null,
        r.fallback === 'empty' ? 'blank, fallback shown' : null,
        r.fallback === 'safe' ? 'all stripped, safe answer shown' : null,
    ].filter(Boolean) as string[];

    return (
        <li className="space-y-1 border-t py-3 first:border-t-0 first:pt-0">
            <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                <span>{new Date(r.asked_at).toLocaleString()}</span>
                <span>{r.user}</span>
                <span>{r.model}</span>
                {problems.length ? (
                    problems.map((p) => (
                        <Badge key={p} variant="destructive">
                            {p}
                        </Badge>
                    ))
                ) : (
                    <Badge variant="secondary">passed</Badge>
                )}
            </div>
            <p className="text-sm font-medium">{r.question}</p>
            <p className="text-sm">{r.answer}</p>
            {r.tech_notes && (
                <details className="text-xs">
                    <summary className="cursor-pointer text-muted-foreground">
                        Technician notes
                        {r.raw_logged ? ' (includes the raw AI reply)' : ''}
                    </summary>
                    <p className="mt-1 whitespace-pre-wrap text-muted-foreground">
                        {r.tech_notes}
                    </p>
                </details>
            )}
        </li>
    );
}

/** Temporary view of the Driller answer filter, for checking it after the move to Laravel. */
export function AnswerFilter({ data }: { data: AnswerFilterData | null }) {
    if (!data || data.error) {
        return (
            <p className="text-sm text-destructive-text">
                {data?.error ?? 'The answer filter could not be loaded.'}
            </p>
        );
    }

    const recent = data.recent ?? [];
    const flagged = recent.filter(
        (r) => r.leaked.length || r.sentences > 3 || r.fallback,
    ).length;

    return (
        <div className="space-y-4">
            <Section title="How it works">
                <ol className="list-decimal space-y-1 pl-5 text-sm">
                    <li>
                        Roles {data.technical_roles?.join(', ')} get the
                        technical answer, with no filter. Every other role,
                        including Driller, gets the plain answer.
                    </li>
                    <li>
                        The AI replies in two parts: the plain answer and the
                        technician notes. The notes never reach the Driller.
                    </li>
                    <li>
                        If the plain part matches any rule below, the AI is
                        asked once more with this note:
                        <blockquote className="mt-1 border-l-2 pl-3 text-muted-foreground">
                            {data.retry_note}
                        </blockquote>
                    </li>
                    <li>
                        If it still matches, each sentence that matches is
                        removed. If nothing is left, the Driller sees:{' '}
                        <em>{data.safe_answer}</em>
                    </li>
                    <li>
                        If the reply is blank, it is retried once, then the
                        Driller sees: <em>{data.empty_answer}</em> The raw reply
                        is saved in the technician notes.
                    </li>
                </ol>
                <p className="text-xs text-muted-foreground">
                    Prompt version {data.prompt_version}. The 3-sentence limit
                    is part of the AI instructions and is not enforced by the
                    filter.
                </p>
            </Section>

            <Section title={`Rules (${data.rules?.length ?? 0})`}>
                <ul className="divide-y text-sm">
                    {data.rules?.map((rule) => (
                        <li
                            key={rule.pattern}
                            className="flex flex-col gap-0.5 py-1.5 sm:flex-row sm:items-baseline sm:gap-3"
                        >
                            <span className="sm:w-64 sm:shrink-0">
                                {rule.label}
                            </span>
                            <code className="text-xs break-all text-muted-foreground">
                                {rule.pattern}
                            </code>
                        </li>
                    ))}
                </ul>
            </Section>

            <Tester />

            <Section
                title={`Recent Driller answers (${recent.length}${recent.length ? `, ${flagged} flagged` : ''})`}
            >
                {recent.length ? (
                    <ul className="text-sm">
                        {recent.map((r) => (
                            <RecentRow key={r.id} r={r} />
                        ))}
                    </ul>
                ) : (
                    <p className="text-sm text-muted-foreground">
                        No Driller answers logged yet. Pick Driller under Answer
                        type in a rig's SlicBot chat to create some.
                    </p>
                )}
            </Section>
        </div>
    );
}
