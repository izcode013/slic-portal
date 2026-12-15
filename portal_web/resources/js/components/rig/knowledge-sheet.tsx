import { Deferred } from '@inertiajs/react';
import {
    BookOpen,
    Columns2,
    Download,
    ExternalLink,
    FileText,
    PencilRuler,
    X,
} from 'lucide-react';
import { useMemo, useState } from 'react';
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
import { file as knowledgeFile } from '@/routes/knowledge';
import type { KbDoc } from '@/types/portal';

const GROUPS = [
    {
        title: 'Manuals',
        icon: BookOpen,
        words: [
            'manual',
            'guide',
            'handbook',
            'procedure',
            'instruction',
            'sop',
        ],
    },
    {
        title: 'Drawings',
        icon: PencilRuler,
        words: [
            'drawing',
            'dwg',
            'schematic',
            'diagram',
            'p&id',
            'pid',
            'wiring',
            'layout',
            'electrical',
        ],
    },
    { title: 'PDFs', icon: FileText, words: [] as string[] },
];

function groupOf(doc: KbDoc): string {
    const text = `${doc.title} ${doc.file_name} ${doc.notes}`.toLowerCase();

    return (
        GROUPS.find((g) => g.words.some((w) => text.includes(w)))?.title ??
        'PDFs'
    );
}

function docUrl(doc: KbDoc, download = false): string {
    return knowledgeFile.url(
        doc.id,
        download ? { query: { download: 1 } } : {},
    );
}

export function DocList({
    docs,
    onSplit,
}: {
    docs: KbDoc[];
    onSplit?: (doc: KbDoc) => void;
}) {
    const [query, setQuery] = useState('');

    const groups = useMemo(() => {
        const q = query.trim().toLowerCase();
        const shown = q
            ? docs.filter((d) =>
                  `${d.title} ${d.file_name}`.toLowerCase().includes(q),
              )
            : docs;

        return GROUPS.map((g) => ({
            ...g,
            docs: shown.filter((d) => groupOf(d) === g.title),
        })).filter((g) => g.docs.length);
    }, [docs, query]);

    if (!docs.length) {
        return (
            <p className="px-4 text-sm text-muted-foreground">
                No documents for this rig yet.
            </p>
        );
    }

    return (
        <div className="flex min-h-0 flex-1 flex-col gap-4 px-4 pb-4">
            <Input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search documents"
            />
            <div className="min-h-0 flex-1 space-y-5 overflow-y-auto">
                {groups.map((g) => (
                    <section key={g.title} className="space-y-1">
                        <h3 className="flex items-center gap-2 text-xs font-medium tracking-wide text-muted-foreground uppercase">
                            <g.icon className="size-3.5" />
                            {g.title}
                        </h3>
                        <ul className="divide-y rounded-lg border">
                            {g.docs.map((d) => (
                                <li
                                    key={d.id}
                                    className="flex items-center gap-2 px-3 py-2"
                                >
                                    <div className="min-w-0 flex-1">
                                        <span className="block truncate text-sm">
                                            {d.title || d.file_name}
                                        </span>
                                        <span className="block text-xs text-muted-foreground">
                                            {d.size_label}
                                            {d.rig_id ? '' : ' · All rigs'}
                                        </span>
                                    </div>
                                    <Button
                                        variant="ghost"
                                        size="icon"
                                        className="size-8"
                                        asChild
                                        title="Open in a new tab"
                                    >
                                        <a
                                            href={docUrl(d)}
                                            target="_blank"
                                            rel="noreferrer"
                                        >
                                            <ExternalLink />
                                            <span className="sr-only">
                                                Open in a new tab
                                            </span>
                                        </a>
                                    </Button>
                                    {onSplit && (
                                        <Button
                                            variant="ghost"
                                            size="icon"
                                            className="size-8"
                                            title="Open beside the chat"
                                            onClick={() => onSplit(d)}
                                        >
                                            <Columns2 />
                                            <span className="sr-only">
                                                Open beside the chat
                                            </span>
                                        </Button>
                                    )}
                                    <Button
                                        variant="ghost"
                                        size="icon"
                                        className="size-8"
                                        asChild
                                        title="Download"
                                    >
                                        <a href={docUrl(d, true)}>
                                            <Download />
                                            <span className="sr-only">
                                                Download
                                            </span>
                                        </a>
                                    </Button>
                                </li>
                            ))}
                        </ul>
                    </section>
                ))}
                {!groups.length && (
                    <p className="text-sm text-muted-foreground">
                        No documents match.
                    </p>
                )}
            </div>
        </div>
    );
}

/** The open manual, shown beside the chat. */
export function KnowledgePane({
    doc,
    onClose,
    className,
}: {
    doc: KbDoc;
    onClose: () => void;
    className?: string;
}) {
    return (
        <div
            className={`flex h-full min-h-0 flex-col overflow-hidden rounded-xl border ${className ?? ''}`}
        >
            <div className="flex items-center gap-1 border-b px-3 py-2">
                <span className="min-w-0 flex-1 truncate text-sm font-medium">
                    {doc.title || doc.file_name}
                </span>
                <Button
                    variant="ghost"
                    size="icon"
                    className="size-8"
                    asChild
                    title="Open in a new tab"
                >
                    <a href={docUrl(doc)} target="_blank" rel="noreferrer">
                        <ExternalLink />
                        <span className="sr-only">Open in a new tab</span>
                    </a>
                </Button>
                <Button
                    variant="ghost"
                    size="icon"
                    className="size-8"
                    asChild
                    title="Download"
                >
                    <a href={docUrl(doc, true)}>
                        <Download />
                        <span className="sr-only">Download</span>
                    </a>
                </Button>
                <Button
                    variant="ghost"
                    size="icon"
                    className="size-8"
                    title="Close the document"
                    onClick={onClose}
                >
                    <X />
                    <span className="sr-only">Close the document</span>
                </Button>
            </div>
            <iframe
                title={doc.title || doc.file_name}
                src={docUrl(doc)}
                className="min-h-0 w-full flex-1 bg-white"
            />
        </div>
    );
}

export function KnowledgeSheet({
    docs,
    onSplit,
}: {
    docs?: KbDoc[];
    onSplit: (doc: KbDoc) => void;
}) {
    const [open, setOpen] = useState(false);

    return (
        <Sheet open={open} onOpenChange={setOpen}>
            <SheetTrigger asChild>
                <Button variant="outline" size="sm">
                    <BookOpen />
                    Knowledge base
                    {docs && (
                        <span className="text-muted-foreground tabular-nums">
                            {docs.length}
                        </span>
                    )}
                </Button>
            </SheetTrigger>
            <SheetContent className="flex w-full flex-col sm:max-w-md">
                <SheetHeader>
                    <SheetTitle>Knowledge base</SheetTitle>
                    <SheetDescription>
                        Manuals and drawings SlicBot reads for this rig.
                    </SheetDescription>
                </SheetHeader>
                <Deferred
                    data="docs"
                    fallback={
                        <div className="space-y-2 px-4">
                            <Skeleton className="h-9" />
                            <Skeleton className="h-14" />
                            <Skeleton className="h-14" />
                        </div>
                    }
                >
                    <DocList
                        docs={docs ?? []}
                        onSplit={(doc) => {
                            setOpen(false);
                            onSplit(doc);
                        }}
                    />
                </Deferred>
            </SheetContent>
        </Sheet>
    );
}
