function escapeRegExp(value: string): string {
    return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function findNetworkElement(
    doc: Document,
    network: number | string,
): HTMLElement | null {
    const token = String(network).trim();
    if (!token) {
        return null;
    }

    // 1. Readable / vendor grid renderers attach data-rung="<number>".
    const escaped =
        typeof CSS !== 'undefined' && typeof CSS.escape === 'function'
            ? CSS.escape(token)
            : token.replace(/["\\]/g, '\\$&');
    const byData = doc.querySelector(
        `[data-rung="${escaped}"]`,
    ) as HTMLElement | null;
    if (byData) {
        return byData;
    }

    // 2. STEP 7 STL / TIA _rung_html renderers put "Network N" or "Rung N" in .nethead.
    const pattern = new RegExp(
        `^(?:Network|Rung)\\s+${escapeRegExp(token)}(?:\\s|:|$)`,
        'i',
    );
    const heads = doc.querySelectorAll('.nethead');
    for (const head of heads) {
        const text = (head.textContent || '').trim();
        if (pattern.test(text)) {
            return (
                (head.closest('.network, section') as HTMLElement | null) ??
                (head as HTMLElement)
            );
        }
    }

    return null;
}

/** Remove all network jump/match highlights from a ladder iframe document. */
export function clearIframeNetworkHighlights(
    iframe: HTMLIFrameElement | null,
): void {
    const doc = iframe?.contentDocument;
    if (!doc) {
        return;
    }
    for (const prev of doc.querySelectorAll('[data-slic-jump-highlight]')) {
        const el = prev as HTMLElement;
        el.style.outline = '';
        el.style.outlineOffset = '';
        el.style.borderRadius = '';
        el.style.boxShadow = '';
        el.removeAttribute('data-slic-jump-highlight');
    }
}

/**
 * Bring el near the top. With a scroller, the iframe is drawn at full height inside
 * it (Programs page); without one, the ladder page scrolls inside its own iframe.
 */
function scrollFrameTo(
    doc: Document,
    el: Element,
    scroller: HTMLElement | null = null,
    zoom = 1,
): void {
    const win = doc.defaultView;
    if (scroller) {
        const top = el.getBoundingClientRect().top + (win?.scrollY ?? 0);
        scroller.scrollTo({
            top: Math.max(0, Math.round(top * zoom) - 12),
            behavior: 'smooth',
        });

        return;
    }
    if (!win) {
        return;
    }
    const rect = el.getBoundingClientRect();
    win.scrollTo({
        top: Math.max(0, rect.top + win.scrollY - 12),
        left: Math.max(0, rect.left + win.scrollX - 12),
        behavior: 'smooth',
    });
}

/**
 * Highlight every matching network in a rendered ladder iframe and optionally
 * scroll to a specific network (see scrollFrameTo for scroller and zoom).
 */
export function highlightIframeNetworks(
    iframe: HTMLIFrameElement | null,
    networks: ReadonlyArray<number | string | null | undefined>,
    scrollTo?: number | string | null,
    scroller: HTMLElement | null = null,
    zoom = 1,
): boolean {
    if (!iframe) {
        return false;
    }

    const doc = iframe.contentDocument;
    if (!doc) {
        return false;
    }

    clearIframeNetworkHighlights(iframe);

    const clean = networks.filter(
        (n): n is number | string => n != null && String(n).trim() !== '',
    );
    const highlighted: { network: string; el: HTMLElement }[] = [];

    for (const net of clean) {
        const el = findNetworkElement(doc, net);
        if (!el) {
            continue;
        }
        el.setAttribute('data-slic-jump-highlight', '1');
        el.style.outline = '2px solid #f59e0b';
        el.style.outlineOffset = '2px';
        el.style.borderRadius = '4px';
        el.style.boxShadow = '0 0 0 4px rgba(245, 158, 11, 0.14)';
        highlighted.push({ network: String(net).trim(), el });
    }

    const wantScroll =
        scrollTo != null && String(scrollTo).trim() !== ''
            ? String(scrollTo).trim()
            : null;
    const scrollTarget =
        (wantScroll
            ? (highlighted.find((h) => h.network === wantScroll)?.el ??
              findNetworkElement(doc, wantScroll))
            : null) ?? null;

    if (scrollTarget) {
        scrollFrameTo(doc, scrollTarget, scroller, zoom);
    }

    return highlighted.length > 0 || scrollTarget !== null;
}

/**
 * Scroll a rendered ladder iframe to a specific network / rung number and apply
 * a subtle highlight to that network. Pass scroller null when the iframe scrolls itself.
 */
export function scrollIframeToNetwork(
    iframe: HTMLIFrameElement | null,
    scroller: HTMLElement | null,
    network: number | string | null | undefined,
    zoom = 1,
): boolean {
    if (network == null || network === '') {
        return false;
    }

    return highlightIframeNetworks(iframe, [network], network, scroller, zoom);
}

/* ---------- Messages the ladder page understands ---------- */

export const LADDER_ZOOM_MIN = 0.35;
export const LADDER_ZOOM_MAX = 3;

export function clampLadderZoom(zoom: number): number {
    return Math.min(
        LADDER_ZOOM_MAX,
        Math.max(LADDER_ZOOM_MIN, Math.round(zoom * 100) / 100),
    );
}

/** 1 = the drawings fitted to the panel width; the page scales and scrolls itself. */
export function postLadderZoom(
    iframe: HTMLIFrameElement | null | undefined,
    zoom: number,
): void {
    iframe?.contentWindow?.postMessage(
        { type: 'slic-zoom', zoom: clampLadderZoom(zoom) },
        '*',
    );
}

export type LadderFind = { addresses: string[]; names: string[] };

export const NO_LADDER_FIND: LadderFind = { addresses: [], names: [] };

/** PLC addresses as typed in the search box: M200.3, %I0.1, DB30.DBX0.0, IW64, %Q00012 … */
const ADDRESS_RE =
    /^%?(?:[A-Za-z]{1,3}\d+(?:\.\d+)?|DB\d+\.DB[XBWD]?\d+(?:\.\d+)?)$/i;

const squash = (s: string) => s.replace(/\s+/g, '').toLowerCase();

type SymbolLike = { address?: string; name?: string };

export type LadderFindPlan = { find: LadderFind; fallback: LadderFind | null };

/**
 * What to box on the ladder for the search: the chosen symbol, any symbol result
 * whose address or name is exactly the query, or the query itself if it is an address.
 * Names also match pin labels on bigger boxes (a flip-flop wired to that symbol), so
 * they are only sent when no address is known, or as a fallback when the address finds nothing.
 */
export function ladderFindFor(
    query: string,
    chosen: SymbolLike | null,
    search: { query: string; results: SymbolLike[] } | null,
    minChars = 2,
): LadderFindPlan {
    const q = query.trim();
    if (q.length < minChars) {
        return { find: NO_LADDER_FIND, fallback: null };
    }
    const addresses = new Set<string>();
    const names = new Set<string>();
    const add = (e: SymbolLike | null) => {
        if (e?.address?.trim()) {
            addresses.add(e.address.trim());
        }
        if (e?.name?.trim()) {
            names.add(e.name.trim());
        }
    };
    add(chosen);
    if (search && search.query === q) {
        for (const r of search.results) {
            if (
                squash(r.address || '') === squash(q) ||
                (r.name || '').trim().toLowerCase() === q.toLowerCase()
            ) {
                add(r);
            }
        }
    }
    if (ADDRESS_RE.test(q)) {
        addresses.add(q);
    }
    const byName: LadderFind = { addresses: [], names: [...names] };
    if (addresses.size === 0) {
        return { find: byName, fallback: null };
    }

    return {
        find: { addresses: [...addresses], names: [] },
        fallback: names.size > 0 ? byName : null,
    };
}

/**
 * Yellow box on every contact/coil/pin that uses one of the addresses (or whose
 * label equals a name). Empty lists clear it. The page answers slic-find-result.
 */
export function postLadderFind(
    iframe: HTMLIFrameElement | null | undefined,
    find: LadderFind,
    scroll: boolean,
): void {
    iframe?.contentWindow?.postMessage(
        {
            type: 'slic-find',
            addresses: find.addresses,
            names: find.names,
            scroll,
        },
        '*',
    );
}

/** The page's yellow find boxes, in drawing order. */
function findBoxes(iframe: HTMLIFrameElement | null): SVGElement[] {
    const doc = iframe?.contentDocument;

    return doc
        ? Array.from(doc.querySelectorAll<SVGElement>('rect.lt-find-box'))
        : [];
}

/**
 * Centre the n-th find box and draw it thicker than the others. The page has no
 * "focus" message, so this works on its (same-origin) document directly.
 */
export function focusLadderFindHit(
    iframe: HTMLIFrameElement | null,
    index: number,
): void {
    const boxes = findBoxes(iframe);
    if (boxes.length === 0) {
        return;
    }
    const n = ((index % boxes.length) + boxes.length) % boxes.length;
    boxes.forEach((box, i) => {
        box.style.strokeWidth = i === n ? '5' : '';
    });
    boxes[n].scrollIntoView({
        block: 'center',
        inline: 'center',
        behavior: 'smooth',
    });
}

/** Index of the first find box inside a network, or -1. */
export function findHitInNetwork(
    iframe: HTMLIFrameElement | null,
    network: number | string,
): number {
    const doc = iframe?.contentDocument;
    const net = doc ? findNetworkElement(doc, network) : null;
    if (!net) {
        return -1;
    }

    return findBoxes(iframe).findIndex((box) => net.contains(box));
}
