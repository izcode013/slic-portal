/** Same rule the API uses for file names: unsafe runs become "_", no leading or trailing "_". */
export function fileStem(name: string | null | undefined): string {
    return (
        (name || '')
            .replace(/[^A-Za-z0-9._-]+/g, '_')
            .replace(/^_+|_+$/g, '') || 'plc'
    );
}

/** The browser's IANA time zone, e.g. "America/Regina". */
export function browserTimeZone(): string {
    try {
        return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
    } catch {
        return 'UTC';
    }
}

/** "20261218-1405" for a moment in UTC, as in the API's history file names. */
export function utcStamp(ms: number): string {
    const d = new Date(ms);
    const p = (n: number) => String(n).padStart(2, '0');

    return `${d.getUTCFullYear()}${p(d.getUTCMonth() + 1)}${p(d.getUTCDate())}-${p(d.getUTCHours())}${p(d.getUTCMinutes())}`;
}

/** Local date and time for messages ("18 Dec 2026, 14:05"). */
export function localDateTime(ms: number): string {
    return new Date(ms).toLocaleString(undefined, {
        dateStyle: 'medium',
        timeStyle: 'short',
    });
}

/** Message from a failed portal response: "message", else the first validation error. */
export async function responseError(res: Response): Promise<string> {
    const body = (await res.json().catch(() => ({}))) as {
        message?: string;
        errors?: Record<string, string[]>;
    };
    const first = body.errors ? Object.values(body.errors)[0]?.[0] : undefined;

    return first || body.message || `Request failed (${res.status})`;
}

/**
 * Fetches a file from a portal route and saves it with the server's file name
 * (or the fallback). Throws with the server's message when it fails.
 */
export async function downloadFile(
    url: string,
    fallbackName: string,
): Promise<string> {
    const res = await fetch(url, {
        credentials: 'same-origin',
        headers: { Accept: 'text/csv, application/json' },
    });
    if (!res.ok) {
        throw new Error(await responseError(res));
    }
    const blob = await res.blob();
    const header = res.headers.get('Content-Disposition') || '';
    const name = header.match(/filename="?([^";]+)"?/i)?.[1] || fallbackName;
    saveBlob(blob, name);

    return name;
}

/** Saves a file made in the browser. */
export function saveBlob(blob: Blob, name: string): void {
    const href = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = href;
    link.download = name;
    link.click();
    setTimeout(() => URL.revokeObjectURL(href), 0);
}
