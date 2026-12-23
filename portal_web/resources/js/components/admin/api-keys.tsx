import { router, useForm } from '@inertiajs/react';
import { KeyRound } from 'lucide-react';
import { type FormEvent, useEffect, useState } from 'react';
import InputError from '@/components/input-error';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Spinner } from '@/components/ui/spinner';
import { sendJson } from '@/lib/http';

type UsageWindow = {
    calls: number;
    tokens_in: number;
    tokens_out: number;
    cost_usd: number;
    by_kind: Record<string, { calls: number; tokens: number }>;
};

export type ApiKey = {
    name: string;
    label: string;
    help: string;
    set: boolean;
    masked: string;
    usage?: null | {
        days: number;
        today: UsageWindow;
        week: UsageWindow;
        period: UsageWindow;
    };
};

const compact = new Intl.NumberFormat(undefined, {
    notation: 'compact',
    maximumFractionDigits: 1,
});

function money(usd: number): string {
    return usd > 0 && usd < 0.01 ? '<$0.01' : `$${usd.toFixed(2)}`;
}

type Totals = { usd: number; tokens_in: number; tokens_out: number };

type XaiUsage = {
    source: 'xai';
    scope: 'key' | 'team';
    key_name: string;
    days: number;
    daily: ({ date: string } & Totals)[];
    today: Totals;
    week: Totals;
    period: Totals;
    incomplete: boolean;
};

type Shown = {
    days: number;
    period: Totals;
    today: Totals;
    week: Totals;
    exact: boolean;
    note: string;
    extra?: string;
    daily?: XaiUsage['daily'];
};

function fromPortal(usage: NonNullable<ApiKey['usage']>): Shown {
    const t = (w: UsageWindow): Totals => ({
        usd: w.cost_usd,
        tokens_in: w.tokens_in,
        tokens_out: w.tokens_out,
    });
    const screenshot = usage.period.by_kind.screenshot?.calls ?? 0;

    return {
        days: usage.days,
        period: t(usage.period),
        today: t(usage.today),
        week: t(usage.week),
        exact: false,
        note: 'Estimate from SLIC Portal’s own log.',
        extra: `${usage.period.calls} calls${screenshot > 0 ? ` (${screenshot} screenshot)` : ''}`,
    };
}

function fromXai(u: XaiUsage): Shown {
    return {
        days: u.days,
        period: u.period,
        today: u.today,
        week: u.week,
        exact: true,
        note:
            u.scope === 'key'
                ? `From xAI, for the “${u.key_name}” key this portal uses.`
                : 'From xAI, for the whole team (xAI did not split it by key).',
        extra: u.incomplete ? 'xAI returned partial data.' : undefined,
        daily: u.daily,
    };
}

const sum = (t: Totals) => t.tokens_in + t.tokens_out;

function UsageBar({ shown }: { shown: Shown }) {
    const p = shown.period;
    const total = sum(p);
    const inPct = total > 0 ? (p.tokens_in / total) * 100 : 0;
    const peak = Math.max(...(shown.daily ?? []).map((d) => d.usd), 0);

    return (
        <div className="space-y-1.5 border-t pt-2">
            <div className="flex flex-wrap items-baseline justify-between gap-x-3 text-xs">
                <span className="font-medium">
                    Last {shown.days} days: {compact.format(total)} tokens ·{' '}
                    {shown.exact ? '' : '~'}
                    {money(p.usd)}
                </span>
                <span className="text-muted-foreground">
                    Today {compact.format(sum(shown.today))} ·{' '}
                    {money(shown.today.usd)} · 7 days{' '}
                    {compact.format(sum(shown.week))} · {money(shown.week.usd)}
                </span>
            </div>
            {shown.daily && peak > 0 && (
                <div
                    className="flex h-8 items-end gap-px"
                    role="img"
                    aria-label="Daily spend"
                >
                    {shown.daily.map((d) => (
                        <div
                            key={d.date}
                            title={`${d.date}: ${money(d.usd)} · ${compact.format(sum(d))} tokens`}
                            className="flex-1 rounded-sm bg-primary/70"
                            style={{
                                height: `${Math.max((d.usd / peak) * 100, d.usd > 0 ? 6 : 2)}%`,
                            }}
                        />
                    ))}
                </div>
            )}
            <div
                className="flex h-2 overflow-hidden rounded-full bg-muted"
                role="img"
                aria-label={`${compact.format(p.tokens_in)} input and ${compact.format(p.tokens_out)} output tokens`}
            >
                <div className="bg-primary" style={{ width: `${inPct}%` }} />
                <div
                    className="bg-primary/40"
                    style={{ width: `${total > 0 ? 100 - inPct : 0}%` }}
                />
            </div>
            <div className="flex flex-wrap gap-x-4 text-xs text-muted-foreground">
                <span className="flex items-center gap-1.5">
                    <span className="size-2 rounded-full bg-primary" />
                    Input {compact.format(p.tokens_in)}
                </span>
                <span className="flex items-center gap-1.5">
                    <span className="size-2 rounded-full bg-primary/40" />
                    Output {compact.format(p.tokens_out)}
                </span>
                {shown.extra && <span>{shown.extra}</span>}
            </div>
            <p className="text-xs text-muted-foreground">{shown.note}</p>
        </div>
    );
}

function Usage({
    apiKey,
    fromXaiApi,
}: {
    apiKey: ApiKey;
    fromXaiApi: boolean;
}) {
    const [xai, setXai] = useState<XaiUsage | null>(null);
    const [error, setError] = useState<string | null>(null);

    useEffect(() => {
        if (!fromXaiApi) {
            return;
        }
        let cancelled = false;
        fetch('/admin/ai-usage/grok', {
            credentials: 'same-origin',
            headers: {
                Accept: 'application/json',
                'X-Requested-With': 'XMLHttpRequest',
            },
        })
            .then(async (res) => {
                const data = await res.json().catch(() => ({}));
                if (!res.ok) {
                    throw new Error(
                        (data as { message?: string }).message ??
                            `Request failed (${res.status})`,
                    );
                }

                return data as XaiUsage;
            })
            .then((u) => !cancelled && setXai(u))
            .catch((e: Error) => !cancelled && setError(e.message));

        return () => {
            cancelled = true;
        };
    }, [fromXaiApi]);

    if (xai) {
        return <UsageBar shown={fromXai(xai)} />;
    }
    if (!apiKey.usage) {
        return null;
    }
    const local = fromPortal(apiKey.usage);
    if (fromXaiApi && !error) {
        local.note = 'Loading usage from xAI…';
    } else if (error) {
        local.note = `${local.note} Could not read usage from xAI: ${error}`;
    } else if (apiKey.name === 'XAI_API_KEY') {
        local.note = `${local.note} Add an xAI management key below to see xAI’s own numbers.`;
    }

    return <UsageBar shown={local} />;
}

function ApiKeyRow({
    apiKey,
    fromXaiApi = false,
}: {
    apiKey: ApiKey;
    fromXaiApi?: boolean;
}) {
    const [editing, setEditing] = useState(!apiKey.set);
    const [testing, setTesting] = useState(false);
    const [result, setResult] = useState<{ ok: boolean; text: string } | null>(
        null,
    );
    const form = useForm({ value: '' });
    const url = `/admin/api-keys/${apiKey.name}`;

    function save(event: FormEvent) {
        event.preventDefault();
        setResult(null);
        form.put(url, {
            preserveScroll: true,
            onSuccess: () => {
                form.reset();
                setEditing(false);
                void test();
            },
        });
    }

    async function test() {
        setTesting(true);
        setResult(null);
        try {
            const r = await sendJson<{ ok: boolean; detail: string }>(
                'POST',
                `${url}/test`,
            );
            setResult({ ok: r.ok, text: r.detail });
        } catch (e) {
            setResult({ ok: false, text: (e as Error).message });
        } finally {
            setTesting(false);
        }
    }

    function remove() {
        if (!window.confirm(`Remove the ${apiKey.label} key?`)) {
            return;
        }
        setResult(null);
        router.delete(url, {
            preserveScroll: true,
            onSuccess: () => setEditing(true),
        });
    }

    return (
        <div className="space-y-2 rounded-md border p-3">
            <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium">{apiKey.label}</span>
                {apiKey.set ? (
                    <Badge variant="secondary" className="font-mono">
                        {apiKey.masked}
                    </Badge>
                ) : (
                    <Badge variant="outline">Not set</Badge>
                )}
                {apiKey.set && !editing && (
                    <div className="ml-auto flex gap-1">
                        <Button
                            type="button"
                            size="sm"
                            variant="ghost"
                            disabled={testing}
                            onClick={() => void test()}
                        >
                            {testing && <Spinner />}
                            Test
                        </Button>
                        <Button
                            type="button"
                            size="sm"
                            variant="ghost"
                            onClick={() => setEditing(true)}
                        >
                            Replace
                        </Button>
                        <Button
                            type="button"
                            size="sm"
                            variant="ghost"
                            onClick={remove}
                        >
                            Remove
                        </Button>
                    </div>
                )}
            </div>
            <p className="text-xs text-muted-foreground">{apiKey.help}</p>
            {apiKey.set && <Usage apiKey={apiKey} fromXaiApi={fromXaiApi} />}

            {editing && (
                <form onSubmit={save} className="space-y-1">
                    <div className="flex gap-2">
                        <Input
                            type="password"
                            autoComplete="off"
                            spellCheck={false}
                            placeholder={`Paste the ${apiKey.label} key`}
                            value={form.data.value}
                            onChange={(e) =>
                                form.setData('value', e.target.value.trim())
                            }
                            maxLength={300}
                            aria-label={`${apiKey.label} key`}
                        />
                        <Button
                            type="submit"
                            disabled={form.processing || !form.data.value}
                        >
                            {form.processing && <Spinner />}
                            Save
                        </Button>
                        {apiKey.set && (
                            <Button
                                type="button"
                                variant="outline"
                                onClick={() => {
                                    form.reset();
                                    form.clearErrors();
                                    setEditing(false);
                                }}
                            >
                                Cancel
                            </Button>
                        )}
                    </div>
                    <InputError message={form.errors.value} />
                </form>
            )}

            {result && (
                <p
                    className={`text-xs ${result.ok ? 'text-green-600 dark:text-success' : 'text-destructive-text'}`}
                >
                    {result.text}
                </p>
            )}
        </div>
    );
}

export function ApiKeys({ keys }: { keys: ApiKey[] }) {
    const management = keys.some(
        (k) => k.name === 'XAI_MANAGEMENT_KEY' && k.set,
    );

    return (
        <section className="space-y-3">
            <div className="flex items-center gap-2">
                <KeyRound className="size-4 text-muted-foreground" />
                <h2 className="font-medium">API keys</h2>
            </div>
            <p className="text-sm text-muted-foreground">
                Keys are saved in the server&apos;s .env file and take effect
                right away. Only the first and last few characters are shown.
                With an xAI management key saved, Grok usage and spend come
                straight from xAI.
            </p>
            {keys.length === 0 ? (
                <p className="text-sm text-destructive-text">
                    The SLICBOT API is not reachable, so keys cannot be shown.
                </p>
            ) : (
                keys.map((k) => (
                    <ApiKeyRow
                        key={k.name}
                        apiKey={k}
                        fromXaiApi={k.name === 'XAI_API_KEY' && management}
                    />
                ))
            )}
        </section>
    );
}
