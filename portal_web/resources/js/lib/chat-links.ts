/**
 * Only relative History page links (`/rigs/<rig>/plcs/<plc>/tag-history?<query>`)
 * are clickable in SlicBot answers ("Open graph" / "Open table"). Everything else —
 * external URLs, `javascript:`, `data:`, protocol-relative `//…`, or other portal
 * paths — renders as plain text.
 */
const TAG_HISTORY_HREF =
    /^\/rigs\/[^/?#\s\\]+\/plcs\/[^/?#\s\\]+\/tag-history\?[^#\s]+$/;

export function isTagHistoryHref(href?: string | null): href is string {
    if (typeof href !== 'string' || !TAG_HISTORY_HREF.test(href)) {
        return false;
    }
    const path = href.slice(0, href.indexOf('?'));
    const segments = path.split('/').filter(Boolean);

    return !segments.some((s) => s === '.' || s === '..');
}
