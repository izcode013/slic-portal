import { describe, expect, it } from 'vitest';
import { isTagHistoryHref } from '@/lib/chat-links';

describe('isTagHistoryHref', () => {
    it('accepts relative /rigs/.../tag-history links with a query string', () => {
        expect(
            isTagHistoryHref(
                '/rigs/PH%2001/plcs/plc-1/tag-history?tags=M1.0,M2.0&range=6h&view=graph',
            ),
        ).toBe(true);
        expect(
            isTagHistoryHref(
                '/rigs/Akita%2028/plcs/37ae4746-d84f-4179-a806-8d46d191db1e/tag-history?tags=M200.3&range=24h&view=table',
            ),
        ).toBe(true);
    });

    it('rejects javascript:, data:, external, and protocol-relative URLs', () => {
        expect(isTagHistoryHref('javascript:alert(1)')).toBe(false);
        expect(isTagHistoryHref('JAVASCRIPT:alert(1)')).toBe(false);
        expect(
            isTagHistoryHref('data:text/html,<script>alert(1)</script>'),
        ).toBe(false);
        expect(
            isTagHistoryHref(
                'https://example.com/rigs/PH%2001/plcs/plc-1/tag-history?tags=M1.0',
            ),
        ).toBe(false);
        expect(
            isTagHistoryHref(
                '//evil.example/rigs/PH%2001/plcs/plc-1/tag-history?tags=M1.0',
            ),
        ).toBe(false);
    });

    it('rejects missing query strings, other paths, and path traversal', () => {
        expect(isTagHistoryHref('/rigs/PH%2001/plcs/plc-1/tag-history')).toBe(
            false,
        );
        expect(isTagHistoryHref('/rigs/PH%2001/plcs/plc-1/tag-history?')).toBe(
            false,
        );
        expect(
            isTagHistoryHref('/rigs/PH%2001/plcs/plc-1/ladder?block=OB1'),
        ).toBe(false);
        expect(isTagHistoryHref('/admin/users?page=1')).toBe(false);
        expect(
            isTagHistoryHref('/rigs/../plcs/plc-1/tag-history?tags=M1.0'),
        ).toBe(false);
        expect(isTagHistoryHref('')).toBe(false);
        expect(isTagHistoryHref(undefined)).toBe(false);
        expect(isTagHistoryHref(null)).toBe(false);
    });
});
