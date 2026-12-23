import { Head, Link, router, useForm } from '@inertiajs/react';
import { FileCode, ImageUp, Pencil, Plus, Trash2 } from 'lucide-react';
import { type FormEvent, useRef, useState } from 'react';
import { ActivityLog } from '@/components/admin/activity-log';
import { type ApiKey, ApiKeys } from '@/components/admin/api-keys';
import {
    AnswerFilter,
    type AnswerFilterData,
} from '@/components/admin/answer-filter';
import { HardReset } from '@/components/admin/hard-reset';
import { SignupAccessCode } from '@/components/admin/signup-access-code';
import {
    ProgramVersions,
    type ProgramResult,
    type ProgramsData,
} from '@/components/admin/program-versions';
import { RigDocuments } from '@/components/admin/rig-documents';
import Heading from '@/components/heading';
import InputError from '@/components/input-error';
import { StatusDot } from '@/components/status-dot';
import { Button } from '@/components/ui/button';
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogFooter,
    DialogHeader,
    DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Separator } from '@/components/ui/separator';
import { Spinner } from '@/components/ui/spinner';
import { Textarea } from '@/components/ui/textarea';
import { useRigs } from '@/hooks/use-rigs';
import { sendJson } from '@/lib/http';
import { cn } from '@/lib/utils';
import { PlcDetails } from '@/components/rig/plc-details';
import type { KbDoc, Plc, Rig } from '@/types/portal';

const DETAILS = [
    { key: 'equipment', label: 'Equipment', placeholder: 'Mud pumps' },
    { key: 'location', label: 'Location', placeholder: 'MCC room, cabinet 3' },
    { key: 'manufacturer', label: 'Manufacturer', placeholder: 'Siemens' },
    {
        key: 'model',
        label: 'Model / CPU',
        placeholder: 'S7-1500 CPU 1516-3 PN/DP',
    },
    {
        key: 'part_number',
        label: 'Part number',
        placeholder: '6ES7 516-3AN02-0AB0',
    },
    {
        key: 'serial_number',
        label: 'Serial number',
        placeholder: 'S C-X4U12345',
    },
    { key: 'firmware', label: 'Firmware', placeholder: 'V2.9' },
] as const;

type DetailKey = (typeof DETAILS)[number]['key'];

type Fields = {
    rig_id: string;
    name: string;
    host: string;
    opc_url: string;
    notes: string;
} & Record<DetailKey, string>;

type Identified = { fields: Partial<Record<string, string>>; model: string };

type Mode =
    | { kind: 'add-rig' }
    | { kind: 'edit-rig'; rig: Rig }
    | { kind: 'add-plc'; rigId: string }
    | { kind: 'edit-plc'; plc: Plc };

const EMPTY: Fields = {
    rig_id: '',
    name: '',
    host: '',
    opc_url: '',
    notes: '',
    equipment: '',
    manufacturer: '',
    model: '',
    part_number: '',
    serial_number: '',
    firmware: '',
    location: '',
};

function detailsOf(plc: Plc): Record<DetailKey, string> {
    return Object.fromEntries(
        DETAILS.map(({ key }) => [key, plc[key] ?? '']),
    ) as Record<DetailKey, string>;
}

/** The server accepts images up to 3 MB; bigger photos and screenshots are scaled down first. */
const IMAGE_MAX_BYTES = 3 * 1024 * 1024;

async function shrinkImage(file: File): Promise<Blob> {
    if (file.size <= IMAGE_MAX_BYTES) {
        return file;
    }
    const maxSide = 2400;
    const maxBytes = IMAGE_MAX_BYTES * 0.95;
    const bitmap = await createImageBitmap(file);
    const scale = Math.min(1, maxSide / Math.max(bitmap.width, bitmap.height));
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(bitmap.width * scale);
    canvas.height = Math.round(bitmap.height * scale);
    const ctx = canvas.getContext('2d')!;
    ctx.fillStyle = '#fff';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    bitmap.close();
    for (const quality of [0.9, 0.8, 0.7, 0.6]) {
        const blob = await new Promise<Blob | null>((resolve) =>
            canvas.toBlob(resolve, 'image/jpeg', quality),
        );
        if (blob && (blob.size <= maxBytes || quality === 0.6)) {
            return blob;
        }
    }

    throw new Error('Could not prepare that image. Try a smaller one.');
}

function toBase64(blob: Blob): Promise<string> {
    return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () =>
            resolve((reader.result as string).replace(/^data:[^,]*,/, ''));
        reader.onerror = () => reject(new Error('Could not read that image.'));
        reader.readAsDataURL(blob);
    });
}

async function identifyImage(file: File): Promise<Identified> {
    const image = await toBase64(await shrinkImage(file));

    return sendJson<Identified>('POST', '/admin/plcs/identify', {
        image,
    });
}

function fieldsFor(mode: Mode): Fields {
    if (mode.kind === 'edit-rig') {
        return { ...EMPTY, rig_id: mode.rig.id };
    }
    if (mode.kind === 'add-plc') {
        return { ...EMPTY, rig_id: mode.rigId, name: `${mode.rigId} · ` };
    }
    if (mode.kind === 'edit-plc') {
        return {
            ...EMPTY,
            rig_id: mode.plc.rig_id,
            name: mode.plc.name,
            host: mode.plc.host,
            opc_url: mode.plc.opc_url,
            notes: mode.plc.notes,
            ...detailsOf(mode.plc),
        };
    }

    return EMPTY;
}

const TABS = [
    { id: 'ai', label: 'AI settings' },
    { id: 'rigs', label: 'Rig Management' },
    { id: 'programs', label: 'Programs' },
    { id: 'filter', label: 'Answer filter' },
    { id: 'system', label: 'System' },
] as const;

type Tab = (typeof TABS)[number]['id'];

export default function AdminTools({
    tab,
    apiKeys,
    docs,
    answerFilter,
    programs,
    programRig,
    programPlc,
    programResult,
    signupAccessCode,
}: {
    tab: Tab;
    apiKeys: ApiKey[];
    docs: KbDoc[];
    answerFilter: AnswerFilterData | null;
    programs: ProgramsData | null;
    programRig: string | null;
    programPlc: string | null;
    programResult: ProgramResult;
    signupAccessCode: string | null;
}) {
    const { rigs, error: rigsError } = useRigs();
    const [mode, setMode] = useState<Mode | null>(null);
    const form = useForm<Fields>(EMPTY);
    const plcForm = mode?.kind === 'add-plc' || mode?.kind === 'edit-plc';
    const [reading, setReading] = useState(false);
    const [readNote, setReadNote] = useState<{
        ok: boolean;
        text: string;
    } | null>(null);
    const fileInput = useRef<HTMLInputElement>(null);

    function open(next: Mode) {
        form.clearErrors();
        form.setData(fieldsFor(next));
        setReadNote(null);
        setMode(next);
    }

    async function readImage(file: File) {
        if (!file.type.startsWith('image/')) {
            setReadNote({
                ok: false,
                text: 'Choose a PNG, JPG, or WebP image.',
            });

            return;
        }
        setReading(true);
        setReadNote(null);
        try {
            const { fields, model } = await identifyImage(file);
            const found = Object.entries(fields).filter(([, v]) => v);
            form.setData((data) => {
                const next = { ...data };
                for (const [key, value] of found) {
                    if (key === 'name') {
                        const prefix = `${data.rig_id} · `;
                        next.name = value!.startsWith(prefix)
                            ? value!
                            : prefix + value;
                    } else if (key in next) {
                        next[key as keyof Fields] = value!;
                    }
                }

                return next;
            });
            setReadNote(
                found.length
                    ? {
                          ok: true,
                          text: `Filled ${found.length} field${found.length === 1 ? '' : 's'} with ${model}. Check them before saving.`,
                      }
                    : {
                          ok: false,
                          text: 'No PLC details were readable in that image.',
                      },
            );
        } catch (e) {
            setReadNote({ ok: false, text: (e as Error).message });
        } finally {
            setReading(false);
        }
    }

    function submit(event: FormEvent) {
        event.preventDefault();
        if (!mode) {
            return;
        }

        const options = {
            preserveScroll: true,
            preserveState: true,
            onSuccess: () => setMode(null),
        };

        form.transform((data) => {
            if (mode.kind === 'add-rig' || mode.kind === 'edit-rig') {
                return { rig_id: data.rig_id };
            }
            // Host / OPC optional for now so a PLC can be saved just to hold a program.
            const host = data.host.trim() || '0.0.0.0';
            const opc = data.opc_url.trim() || `opc.tcp://${host}:4840`;
            return {
                rig_id: data.rig_id,
                name: data.name,
                host,
                opc_url: opc,
                notes: data.notes,
                ...Object.fromEntries(
                    DETAILS.map(({ key }) => [key, data[key]]),
                ),
            };
        });

        if (mode.kind === 'add-rig') {
            form.post('/admin/rigs', options);
        } else if (mode.kind === 'edit-rig') {
            form.patch(
                `/admin/rigs/${encodeURIComponent(mode.rig.id)}`,
                options,
            );
        } else if (mode.kind === 'add-plc') {
            form.post('/admin/plcs', options);
        } else {
            form.patch(
                `/admin/plcs/${encodeURIComponent(mode.plc.id)}`,
                options,
            );
        }
    }

    function removeRig(rig: Rig) {
        const msg =
            rig.plc_total === 0
                ? `Remove ${rig.name}?`
                : `Remove ${rig.name} and ${
                      rig.plc_total === 1
                          ? 'its PLC'
                          : `its ${rig.plc_total} PLCs`
                  }?`;
        if (!window.confirm(msg)) {
            return;
        }
        router.delete(`/admin/rigs/${encodeURIComponent(rig.id)}`, {
            preserveScroll: true,
        });
    }

    function removePlc(plc: Plc) {
        if (!window.confirm(`Remove ${plc.name}?`)) {
            return;
        }
        router.delete(`/admin/plcs/${encodeURIComponent(plc.id)}`, {
            preserveScroll: true,
        });
    }

    const title =
        mode?.kind === 'add-rig'
            ? 'Add a rig'
            : mode?.kind === 'edit-rig'
              ? 'Rename rig'
              : mode?.kind === 'add-plc'
                ? 'Add a PLC'
                : 'Edit PLC';

    return (
        <>
            <Head title="Admin tools" />

            <div className="flex flex-col px-4 py-6 lg:flex-row lg:space-x-12">
                <aside className="w-full max-w-xl lg:w-48">
                    <nav
                        className="flex flex-col space-y-1 space-x-0"
                        aria-label="Admin tools"
                    >
                        {TABS.map((t) => (
                            <Button
                                key={t.id}
                                size="sm"
                                variant="ghost"
                                asChild
                                className={cn('w-full justify-start', {
                                    'bg-muted': tab === t.id,
                                })}
                            >
                                <Link href={`/admin?tab=${t.id}`} prefetch>
                                    {t.label}
                                </Link>
                            </Button>
                        ))}
                    </nav>
                </aside>

                <Separator className="my-6 lg:hidden" />

                <div className="min-w-0 flex-1 space-y-6 md:max-w-3xl">
                    {tab === 'ai' && (
                        <>
                            <Heading
                                variant="small"
                                title="AI settings"
                                description="Keys for the Grok and Claude answer services."
                            />
                            <ApiKeys keys={apiKeys ?? []} />
                        </>
                    )}

                    {tab === 'programs' && (
                        <>
                            <Heading
                                variant="small"
                                title="Programs"
                                description="Search for a rig or PLC, see the program in use, add versions, and pick which one chat and ladder use. Nothing is sent to the PLC."
                            />
                            <ProgramVersions
                                rigs={rigs}
                                rigId={programRig}
                                plcId={programPlc}
                                data={programs}
                                result={programResult}
                            />
                        </>
                    )}

                    {tab === 'filter' && (
                        <>
                            <Heading
                                variant="small"
                                title="Answer filter"
                                description="Temporary: how the Driller answer filter works, a tester, and how recent Driller answers did."
                            />
                            <AnswerFilter data={answerFilter} />
                        </>
                    )}

                    {tab === 'system' && (
                        <>
                            <Heading
                                variant="small"
                                title="System"
                                description="Maintenance and sign-up settings for the portal."
                            />
                            <SignupAccessCode
                                initialCode={signupAccessCode ?? ''}
                            />
                            <ActivityLog />
                            <HardReset />
                        </>
                    )}

                    {tab === 'rigs' && (
                        <>
                            <div className="flex items-start justify-between gap-4">
                                <Heading
                                    variant="small"
                                    title="Rig Management"
                                    description="Add, rename, and remove rigs, their PLCs, and their documents."
                                />
                                <Button
                                    type="button"
                                    onClick={() => open({ kind: 'add-rig' })}
                                >
                                    <Plus />
                                    Add rig
                                </Button>
                            </div>

                            {rigsError && (
                                <p className="text-sm text-destructive-text">
                                    {rigsError}
                                </p>
                            )}

                            <div className="space-y-3">
                                {rigs.map((rig) => (
                                    <section
                                        key={rig.id}
                                        className="rounded-lg border p-3"
                                    >
                                        <div className="flex items-center gap-2">
                                            <StatusDot
                                                online={rig.plc_online > 0}
                                            />
                                            <h2 className="font-medium">
                                                {rig.name}
                                            </h2>
                                            <span className="text-xs text-muted-foreground">
                                                {rig.plc_online}/{rig.plc_total}
                                            </span>
                                            <div className="ml-auto flex gap-1">
                                                <Button
                                                    type="button"
                                                    size="sm"
                                                    variant="ghost"
                                                    onClick={() =>
                                                        open({
                                                            kind: 'edit-rig',
                                                            rig,
                                                        })
                                                    }
                                                >
                                                    <Pencil />
                                                    Rename
                                                </Button>
                                                <Button
                                                    type="button"
                                                    size="sm"
                                                    variant="ghost"
                                                    onClick={() =>
                                                        removeRig(rig)
                                                    }
                                                >
                                                    <Trash2 />
                                                    Remove
                                                </Button>
                                            </div>
                                        </div>
                                        <ul className="mt-2 space-y-1">
                                            {rig.plcs.map((plc) => (
                                                <li
                                                    key={plc.id}
                                                    className="flex items-start gap-2 rounded-md px-2 py-1.5 text-sm"
                                                >
                                                    <StatusDot
                                                        online={plc.online}
                                                        className="mt-1.5"
                                                    />
                                                    <div className="min-w-0 flex-1 space-y-2">
                                                        <p className="truncate">
                                                            <span className="font-medium">
                                                                {plc.name}
                                                            </span>
                                                            <span className="ml-2 font-mono text-xs text-muted-foreground">
                                                                {plc.host}
                                                            </span>
                                                        </p>
                                                        <PlcDetails plc={plc} />
                                                    </div>
                                                    <Button
                                                        size="icon"
                                                        variant="ghost"
                                                        aria-label={`Program for ${plc.name}`}
                                                        title="Program"
                                                        asChild
                                                    >
                                                        <Link
                                                            href={`/admin?tab=programs&rig=${encodeURIComponent(rig.id)}&plc=${encodeURIComponent(plc.id)}`}
                                                        >
                                                            <FileCode />
                                                        </Link>
                                                    </Button>
                                                    <Button
                                                        type="button"
                                                        size="icon"
                                                        variant="ghost"
                                                        aria-label={`Edit ${plc.name}`}
                                                        onClick={() =>
                                                            open({
                                                                kind: 'edit-plc',
                                                                plc,
                                                            })
                                                        }
                                                    >
                                                        <Pencil />
                                                    </Button>
                                                    <Button
                                                        type="button"
                                                        size="icon"
                                                        variant="ghost"
                                                        aria-label={`Remove ${plc.name}`}
                                                        onClick={() =>
                                                            removePlc(plc)
                                                        }
                                                    >
                                                        <Trash2 />
                                                    </Button>
                                                </li>
                                            ))}
                                        </ul>
                                        <Button
                                            type="button"
                                            size="sm"
                                            variant="outline"
                                            className="mt-2"
                                            onClick={() =>
                                                open({
                                                    kind: 'add-plc',
                                                    rigId: rig.id,
                                                })
                                            }
                                        >
                                            <Plus />
                                            Add PLC
                                        </Button>
                                        <RigDocuments
                                            rigId={rig.id}
                                            docs={(docs ?? []).filter(
                                                (d) => d.rig_id === rig.id,
                                            )}
                                        />
                                    </section>
                                ))}
                                {rigs.length === 0 && !rigsError && (
                                    <p className="text-sm text-muted-foreground">
                                        No rigs yet.
                                    </p>
                                )}
                            </div>
                        </>
                    )}
                </div>
            </div>

            <Dialog
                open={mode !== null}
                onOpenChange={(open) => {
                    if (!open && !form.processing) {
                        setMode(null);
                    }
                }}
            >
                <DialogContent
                    className="max-h-[90vh] overflow-y-auto sm:max-w-xl"
                    onPaste={(e) => {
                        const file = Array.from(e.clipboardData.files).find(
                            (f) => f.type.startsWith('image/'),
                        );
                        if (file && plcForm && !reading) {
                            e.preventDefault();
                            void readImage(file);
                        }
                    }}
                >
                    <form onSubmit={submit} className="space-y-4">
                        <DialogHeader>
                            <DialogTitle>{title}</DialogTitle>
                            <DialogDescription>
                                {mode?.kind === 'add-rig'
                                    ? 'Name the rig now. Add PLCs from the rig card after.'
                                    : mode?.kind === 'edit-rig'
                                      ? 'PLC names that start with this rig name are updated too.'
                                      : 'Host and OPC URL are optional for now (blank host uses 0.0.0.0). You can add the live link later.'}
                            </DialogDescription>
                        </DialogHeader>

                        {plcForm && (
                            <div className="rounded-md border border-dashed p-3">
                                <div className="flex flex-wrap items-center gap-3">
                                    <Button
                                        type="button"
                                        variant="outline"
                                        size="sm"
                                        disabled={reading}
                                        onClick={() =>
                                            fileInput.current?.click()
                                        }
                                    >
                                        {reading ? <Spinner /> : <ImageUp />}
                                        {reading
                                            ? 'Reading image…'
                                            : 'Fill from screenshot'}
                                    </Button>
                                    <span className="text-xs text-muted-foreground">
                                        Upload or paste (Ctrl+V) a nameplate
                                        photo or a TIA Portal / device page
                                        screenshot. Grok fills in what it can
                                        read.
                                    </span>
                                </div>
                                <input
                                    ref={fileInput}
                                    type="file"
                                    accept="image/png,image/jpeg,image/webp"
                                    className="hidden"
                                    onChange={(e) => {
                                        const file = e.target.files?.[0];
                                        e.target.value = '';
                                        if (file) {
                                            void readImage(file);
                                        }
                                    }}
                                />
                                {readNote && (
                                    <p
                                        className={`mt-2 text-xs ${readNote.ok ? 'text-muted-foreground' : 'text-destructive-text'}`}
                                    >
                                        {readNote.text}
                                    </p>
                                )}
                            </div>
                        )}

                        <div className="grid gap-2">
                            <Label htmlFor="rig_id">Rig name</Label>
                            {plcForm ? (
                                <select
                                    id="rig_id"
                                    className="h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm"
                                    value={form.data.rig_id}
                                    onChange={(e) =>
                                        form.setData('rig_id', e.target.value)
                                    }
                                >
                                    {rigs.map((rig) => (
                                        <option key={rig.id} value={rig.id}>
                                            {rig.name}
                                        </option>
                                    ))}
                                </select>
                            ) : (
                                <Input
                                    id="rig_id"
                                    value={form.data.rig_id}
                                    onChange={(e) =>
                                        form.setData('rig_id', e.target.value)
                                    }
                                    required
                                    maxLength={64}
                                />
                            )}
                            <InputError message={form.errors.rig_id} />
                        </div>

                        {plcForm && (
                            <>
                                <div className="grid gap-2">
                                    <Label htmlFor="name">PLC name</Label>
                                    <Input
                                        id="name"
                                        value={form.data.name}
                                        onChange={(e) =>
                                            form.setData('name', e.target.value)
                                        }
                                        required
                                        maxLength={120}
                                    />
                                    <InputError message={form.errors.name} />
                                </div>
                                <div className="grid gap-2">
                                    <Label htmlFor="host">Host</Label>
                                    <Input
                                        id="host"
                                        value={form.data.host}
                                        onChange={(e) =>
                                            form.setData('host', e.target.value)
                                        }
                                        placeholder="Optional — 192.168.0.2"
                                        maxLength={255}
                                    />
                                    <InputError message={form.errors.host} />
                                </div>
                                <div className="grid gap-2">
                                    <Label htmlFor="opc_url">OPC URL</Label>
                                    <Input
                                        id="opc_url"
                                        value={form.data.opc_url}
                                        onChange={(e) =>
                                            form.setData(
                                                'opc_url',
                                                e.target.value,
                                            )
                                        }
                                        placeholder="Optional — filled from host when blank"
                                        maxLength={300}
                                    />
                                </div>
                                <div className="grid gap-3 sm:grid-cols-2">
                                    {DETAILS.map(
                                        ({ key, label, placeholder }) => (
                                            <div
                                                key={key}
                                                className="grid gap-2"
                                            >
                                                <Label htmlFor={key}>
                                                    {label}
                                                </Label>
                                                <Input
                                                    id={key}
                                                    value={form.data[key]}
                                                    onChange={(e) =>
                                                        form.setData(
                                                            key,
                                                            e.target.value,
                                                        )
                                                    }
                                                    placeholder={placeholder}
                                                    maxLength={120}
                                                />
                                                <InputError
                                                    message={form.errors[key]}
                                                />
                                            </div>
                                        ),
                                    )}
                                </div>
                                <div className="grid gap-2">
                                    <Label htmlFor="notes">Notes</Label>
                                    <Textarea
                                        id="notes"
                                        value={form.data.notes}
                                        onChange={(e) =>
                                            form.setData(
                                                'notes',
                                                e.target.value,
                                            )
                                        }
                                        maxLength={500}
                                    />
                                </div>
                            </>
                        )}

                        <InputError
                            message={(form.errors as { form?: string }).form}
                        />

                        <DialogFooter>
                            <Button
                                type="button"
                                variant="outline"
                                onClick={() => setMode(null)}
                                disabled={form.processing}
                            >
                                Cancel
                            </Button>
                            <Button type="submit" disabled={form.processing}>
                                {form.processing && <Spinner />}
                                Save
                            </Button>
                        </DialogFooter>
                    </form>
                </DialogContent>
            </Dialog>
        </>
    );
}

AdminTools.layout = {
    breadcrumbs: [{ title: 'Admin tools', href: '/admin' }],
};
