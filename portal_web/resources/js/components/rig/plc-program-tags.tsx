import { ArrowDown, ArrowUp, Download } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import { Button } from '@/components/ui/button';
import {
    Select,
    SelectContent,
    SelectItem,
    SelectTrigger,
    SelectValue,
} from '@/components/ui/select';
import { Spinner } from '@/components/ui/spinner';
import { rigParam } from '@/lib/http';

type ProgramTag = {
    name: string;
    address?: string;
    datatype?: string;
    table?: string;
    comment?: string;
    plc?: string;
};

type TagList = {
    has_program?: boolean;
    vendor?: string;
    plc?: string;
    count?: number;
    tags?: ProgramTag[];
    error?: string | null;
    message?: string;
};

type SortKey = 'plc' | 'name' | 'address' | 'datatype' | 'table' | 'comment';

const SORT_OPTIONS: { key: SortKey; label: string }[] = [
    { key: 'plc', label: 'PLC' },
    { key: 'name', label: 'Name' },
    { key: 'address', label: 'Address' },
    { key: 'datatype', label: 'Type' },
    { key: 'table', label: 'Table' },
    { key: 'comment', label: 'Comment' },
];

function tagsUrl(rigId: string, plcId: string, csv = false): string {
    const base = `/rigs/${rigParam(rigId)}/plcs/${encodeURIComponent(plcId)}/program-tags`;

    return csv ? `${base}.csv` : base;
}

function fieldValue(tag: ProgramTag, key: SortKey, plcName: string): string {
    if (key === 'plc') {
        return tag.plc || plcName || '';
    }
    if (key === 'datatype') {
        return tag.datatype || '';
    }

    return String(tag[key] || '');
}

function compareText(a: string, b: string): number {
    return a.localeCompare(b, undefined, { numeric: true, sensitivity: 'base' });
}

function csvCell(value: string): string {
    if (/[",\r\n]/.test(value)) {
        return `"${value.replace(/"/g, '""')}"`;
    }

    return value;
}

/** Tag list from the PLC's active uploaded program, with a CSV download. */
export function PlcProgramTags({
    rigId,
    plcId,
    plcName,
}: {
    rigId: string;
    plcId: string;
    plcName: string;
}) {
    const [list, setList] = useState<TagList | null>(null);
    const [query, setQuery] = useState('');
    const [error, setError] = useState<string | null>(null);
    const [saving, setSaving] = useState(false);
    const [sortKey, setSortKey] = useState<SortKey>('name');
    const [sortDir, setSortDir] = useState<'asc' | 'desc'>('asc');
    const [groupByPlc, setGroupByPlc] = useState(true);

    useEffect(() => {
        const controller = new AbortController();
        setList(null);
        setError(null);

        fetch(tagsUrl(rigId, plcId), {
            headers: { Accept: 'application/json' },
            signal: controller.signal,
        })
            .then(async (res) => {
                const body = (await res.json()) as TagList;
                if (!res.ok) {
                    throw new Error(body.message || body.error || `HTTP ${res.status}`);
                }
                setList(body);
            })
            .catch((e: unknown) => {
                if (!controller.signal.aborted) {
                    setError(e instanceof Error ? e.message : String(e));
                }
            });

        return () => controller.abort();
    }, [rigId, plcId]);

    const rows = useMemo(() => {
        const sourcePlc = list?.plc || plcName;
        const tags = (list?.tags ?? []).map((tag) => ({
            ...tag,
            plc: tag.plc || sourcePlc,
        }));
        const q = query.trim().toLowerCase();
        const filtered = !q
            ? tags
            : tags.filter((tag) =>
                  [tag.plc, tag.name, tag.address, tag.datatype, tag.table, tag.comment]
                      .filter(Boolean)
                      .some((value) => String(value).toLowerCase().includes(q)),
              );
        const direction = sortDir === 'desc' ? -1 : 1;
        const sorted = [...filtered].sort((a, b) => {
            if (groupByPlc) {
                const byPlc = compareText(fieldValue(a, 'plc', plcName), fieldValue(b, 'plc', plcName));
                if (byPlc !== 0) {
                    return byPlc;
                }
            }
            const primary = compareText(
                fieldValue(a, sortKey, plcName),
                fieldValue(b, sortKey, plcName),
            );
            if (primary !== 0) {
                return primary * direction;
            }

            return compareText(a.name, b.name);
        });

        return sorted;
    }, [list, query, sortKey, sortDir, groupByPlc, plcName]);

    const groups = useMemo(() => {
        if (!groupByPlc) {
            return [{ plc: '', tags: rows }];
        }
        const out: { plc: string; tags: ProgramTag[] }[] = [];
        for (const tag of rows) {
            const plc = tag.plc || plcName || 'PLC';
            const last = out[out.length - 1];
            if (!last || last.plc !== plc) {
                out.push({ plc, tags: [tag] });
            } else {
                last.tags.push(tag);
            }
        }

        return out;
    }, [rows, groupByPlc, plcName]);

    const chooseSort = (key: SortKey) => {
        if (sortKey === key) {
            setSortDir((dir) => (dir === 'asc' ? 'desc' : 'asc'));
            return;
        }
        setSortKey(key);
        setSortDir('asc');
    };

    const download = async () => {
        setSaving(true);
        setError(null);
        try {
            const vendor = list?.vendor || '';
            const lines = [
                ['plc', 'name', 'address', 'datatype', 'table', 'comment', 'vendor']
                    .map(csvCell)
                    .join(','),
            ];
            for (const tag of rows) {
                lines.push(
                    [
                        tag.plc || plcName || '',
                        tag.name || '',
                        tag.address || '',
                        tag.datatype || '',
                        tag.table || '',
                        tag.comment || '',
                        vendor,
                    ]
                        .map((value) => csvCell(String(value)))
                        .join(','),
                );
            }
            const blob = new Blob([lines.join('\r\n') + '\r\n'], {
                type: 'text/csv;charset=utf-8',
            });
            const safe = (plcName || 'plc').replace(/[^A-Za-z0-9._-]+/g, '_').replace(/^_|_$/g, '') || 'plc';
            const href = URL.createObjectURL(blob);
            const link = document.createElement('a');
            link.href = href;
            link.download = `${safe}-program-tags.csv`;
            link.click();
            URL.revokeObjectURL(href);
        } catch (e) {
            setError(e instanceof Error ? e.message : String(e));
        } finally {
            setSaving(false);
        }
    };

    const header = (key: SortKey, label: string) => {
        const active = sortKey === key;

        return (
            <th className="px-2 py-1.5 font-medium" aria-sort={active ? (sortDir === 'asc' ? 'ascending' : 'descending') : 'none'}>
                <button
                    type="button"
                    className="inline-flex items-center gap-1 hover:underline"
                    onClick={() => chooseSort(key)}
                >
                    {label}
                    {active ? sortDir === 'asc' ? <ArrowUp className="size-3" /> : <ArrowDown className="size-3" /> : null}
                </button>
            </th>
        );
    };

    return (
        <div className="space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="text-xs text-muted-foreground">
                    {list
                        ? `${list.count ?? rows.length} tags from the active uploaded program${list.vendor ? ` (${list.vendor})` : ''}${plcName ? ` on ${plcName}` : ''}.`
                        : 'Reading the uploaded program tag list…'}
                </p>
                <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={!list?.has_program || saving}
                    onClick={() => void download()}
                >
                    {saving ? <Spinner /> : <Download />}
                    Create CSV
                </Button>
            </div>
            <div className="flex flex-wrap items-center gap-2">
                <input
                    type="search"
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    placeholder="Filter tags"
                    aria-label="Filter program tags"
                    className="h-8 min-w-40 flex-1 rounded-md border bg-background px-2 text-sm"
                />
                <label className="flex items-center gap-1 text-xs text-muted-foreground">
                    Sort
                    <Select
                        value={sortKey}
                        onValueChange={(value) => {
                            setSortKey(value as SortKey);
                            setSortDir('asc');
                        }}
                    >
                        <SelectTrigger size="sm" aria-label="Sort program tags" className="min-w-28">
                            <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                            {SORT_OPTIONS.map((option) => (
                                <SelectItem key={option.key} value={option.key}>
                                    {option.label}
                                </SelectItem>
                            ))}
                        </SelectContent>
                    </Select>
                </label>
                <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    aria-label={sortDir === 'asc' ? 'Sort ascending' : 'Sort descending'}
                    onClick={() => setSortDir((dir) => (dir === 'asc' ? 'desc' : 'asc'))}
                >
                    {sortDir === 'asc' ? <ArrowUp /> : <ArrowDown />}
                    {sortDir === 'asc' ? 'A to Z' : 'Z to A'}
                </Button>
                <Button
                    type="button"
                    size="sm"
                    variant={groupByPlc ? 'default' : 'outline'}
                    aria-pressed={groupByPlc}
                    onClick={() => setGroupByPlc((on) => !on)}
                >
                    Group by PLC
                </Button>
            </div>
            {error && <p className="text-sm text-destructive">{error}</p>}
            {list?.error && <p className="text-sm text-muted-foreground">{list.error}</p>}
            {!list && !error ? (
                <p className="flex items-center gap-2 py-2 text-sm text-muted-foreground">
                    <Spinner /> Reading program tags…
                </p>
            ) : (
                <div className="max-h-[60vh] overflow-auto rounded-md border">
                    <table className="w-full text-left text-xs">
                        <thead className="sticky top-0 bg-muted">
                            <tr>
                                {header('plc', 'PLC')}
                                {header('name', 'Name')}
                                {header('address', 'Address')}
                                {header('datatype', 'Type')}
                                {header('table', 'Table')}
                                {header('comment', 'Comment')}
                            </tr>
                        </thead>
                        <tbody>
                            {groups.map((group) => (
                                <GroupRows
                                    key={group.plc || 'all'}
                                    plc={group.plc}
                                    tags={group.tags}
                                    grouped={groupByPlc}
                                />
                            ))}
                            {list && rows.length === 0 && (
                                <tr>
                                    <td colSpan={6} className="px-2 py-3 text-muted-foreground">
                                        No tags match this filter.
                                    </td>
                                </tr>
                            )}
                        </tbody>
                    </table>
                </div>
            )}
        </div>
    );
}

function GroupRows({
    plc,
    tags,
    grouped,
}: {
    plc: string;
    tags: ProgramTag[];
    grouped: boolean;
}) {
    return (
        <>
            {grouped && (
                <tr className="border-t bg-muted/60">
                    <td colSpan={6} className="px-2 py-1.5 font-medium">
                        {plc} · {tags.length} tags
                    </td>
                </tr>
            )}
            {tags.map((tag) => (
                <tr key={`${tag.plc || ''}:${tag.name}`} className="border-t">
                    <td className="px-2 py-1">{tag.plc || '—'}</td>
                    <td className="px-2 py-1 font-mono">{tag.name}</td>
                    <td className="px-2 py-1 font-mono">{tag.address || '—'}</td>
                    <td className="px-2 py-1">{tag.datatype || '—'}</td>
                    <td className="px-2 py-1">{tag.table || '—'}</td>
                    <td className="px-2 py-1 text-muted-foreground">{tag.comment || '—'}</td>
                </tr>
            ))}
        </>
    );
}
