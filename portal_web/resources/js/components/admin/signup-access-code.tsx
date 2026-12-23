import { Check, Copy, Eye, EyeOff, KeyRound, Lock, Save } from 'lucide-react';
import { type FormEvent, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Spinner } from '@/components/ui/spinner';
import { sendJson } from '@/lib/http';

export function SignupAccessCode({ initialCode }: { initialCode: string }) {
    const [savedCode, setSavedCode] = useState(initialCode);
    const [value, setValue] = useState(initialCode);
    const [visible, setVisible] = useState(false);
    const [saving, setSaving] = useState(false);
    const [copied, setCopied] = useState(false);
    const [message, setMessage] = useState<string | null>(null);
    const [error, setError] = useState<string | null>(null);

    const open = savedCode !== '';
    const trimmed = value.trim();
    const dirty = trimmed !== savedCode;

    async function persist(nextCode: string, okText: string) {
        setSaving(true);
        setError(null);
        setMessage(null);
        try {
            const res = await sendJson<{ access_code: string }>(
                'PUT',
                '/admin/signup-access-code',
                { access_code: nextCode },
            );
            setSavedCode(res.access_code);
            setValue(res.access_code);
            setMessage(okText);
        } catch (e) {
            setError(e instanceof Error ? e.message : String(e));
        } finally {
            setSaving(false);
        }
    }

    function handleSubmit(e: FormEvent) {
        e.preventDefault();
        void persist(
            trimmed,
            trimmed !== ''
                ? 'Access code saved. New users can sign up with it.'
                : 'Sign-ups are now closed.',
        );
    }

    async function copyCode() {
        if (!savedCode) {
            return;
        }
        try {
            await navigator.clipboard.writeText(savedCode);
            setCopied(true);
            window.setTimeout(() => setCopied(false), 2000);
        } catch {
            setError('Could not copy to clipboard.');
        }
    }

    return (
        <form
            onSubmit={handleSubmit}
            className="space-y-4 rounded-lg border p-4"
        >
            <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="space-y-1">
                    <h3 className="flex items-center gap-2 font-medium">
                        <KeyRound className="size-4" />
                        Sign-up access code
                    </h3>
                    <p className="text-sm text-muted-foreground">
                        People creating a new account must enter this code on
                        the sign-up page. Leave it empty to close sign-ups.
                    </p>
                </div>
                <span
                    className={
                        open
                            ? 'rounded-full bg-emerald-500/15 px-2.5 py-0.5 text-xs font-medium text-emerald-700 dark:bg-success/20 dark:text-success'
                            : 'rounded-full bg-muted px-2.5 py-0.5 text-xs font-medium text-muted-foreground'
                    }
                >
                    {open ? 'Sign-ups open' : 'Sign-ups closed'}
                </span>
            </div>

            <div className="space-y-2">
                <Label htmlFor="signup-access-code">Access code</Label>
                <div className="flex flex-wrap items-center gap-2">
                    <div className="relative min-w-60 flex-1">
                        <Input
                            id="signup-access-code"
                            type={visible ? 'text' : 'password'}
                            value={value}
                            onChange={(e) => {
                                setValue(e.target.value);
                                setMessage(null);
                            }}
                            placeholder="Enter an access code for new sign-ups"
                            maxLength={128}
                            autoComplete="off"
                            className="pr-10 font-mono"
                        />
                        <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            className="absolute top-0 right-0 h-full px-3"
                            onClick={() => setVisible((v) => !v)}
                            title={
                                visible
                                    ? 'Hide access code'
                                    : 'Show access code'
                            }
                        >
                            {visible ? (
                                <EyeOff className="size-4" />
                            ) : (
                                <Eye className="size-4" />
                            )}
                            <span className="sr-only">
                                {visible
                                    ? 'Hide access code'
                                    : 'Show access code'}
                            </span>
                        </Button>
                    </div>
                    {open && (
                        <Button
                            type="button"
                            variant="outline"
                            onClick={() => void copyCode()}
                        >
                            {copied ? <Check /> : <Copy />}
                            {copied ? 'Copied' : 'Copy'}
                        </Button>
                    )}
                </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
                <Button type="submit" disabled={saving || !dirty}>
                    {saving ? <Spinner /> : <Save />}
                    Save access code
                </Button>
                {open && (
                    <Button
                        type="button"
                        variant="outline"
                        disabled={saving}
                        onClick={() =>
                            void persist('', 'Sign-ups are now closed.')
                        }
                    >
                        <Lock />
                        Close sign-ups
                    </Button>
                )}
            </div>

            {message && (
                <p className="text-sm text-emerald-700 dark:text-success">
                    {message}
                </p>
            )}
            {error && <p className="text-sm text-destructive-text">{error}</p>}
        </form>
    );
}
