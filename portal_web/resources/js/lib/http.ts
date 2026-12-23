/** JSON request to a Laravel route with the session's CSRF token (XSRF-TOKEN cookie). */
export async function sendJson<T>(
    method: 'GET' | 'POST' | 'PUT' | 'DELETE',
    url: string,
    body?: unknown,
): Promise<T> {
    const xsrf = document.cookie
        .split('; ')
        .find((c) => c.startsWith('XSRF-TOKEN='))
        ?.slice('XSRF-TOKEN='.length);

    const init: RequestInit = {
        method,
        credentials: 'same-origin',
        headers: {
            Accept: 'application/json',
            'Content-Type': 'application/json',
            'X-Requested-With': 'XMLHttpRequest',
            ...(xsrf ? { 'X-XSRF-TOKEN': decodeURIComponent(xsrf) } : {}),
        },
    };

    if (method !== 'GET' && body !== undefined) {
        init.body = JSON.stringify(body);
    }

    const res = await fetch(url, init);

    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
        const body = data as { message?: string; detail?: string };
        const message =
            body.message ?? body.detail ?? `Request failed (${res.status})`;
        throw new Error(message);
    }

    return data as T;
}

/** PLC read times arrive as ISO strings; show them in the viewer's local time. */
export function localTime(iso?: string | null): string {
    if (!iso) {
        return '';
    }

    const d = new Date(iso);

    return Number.isNaN(d.getTime()) ? iso : d.toLocaleTimeString();
}

/** Rig ids can contain spaces ("PH 01"); route helpers don't encode them. */
export const rigParam = (rigId: string) => encodeURIComponent(rigId);
