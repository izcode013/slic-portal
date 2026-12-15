import { sendJson } from '@/lib/http';

/** Matches the server: 3 MB pieces, 40 MB per file. */
export const CHUNK_BYTES = 3 * 1024 * 1024;
export const MAX_UPLOAD_BYTES = 40 * 1024 * 1024;

/** crypto.randomUUID needs HTTPS; colleagues open the portal over plain HTTP on the LAN. */
export function uploadId(): string {
    const b = crypto.getRandomValues(new Uint8Array(16));
    b[6] = (b[6] & 0x0f) | 0x40;
    b[8] = (b[8] & 0x3f) | 0x80;
    const hex = Array.from(b, (x) => x.toString(16).padStart(2, '0')).join('');

    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

function toBase64(blob: Blob): Promise<string> {
    return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () =>
            resolve((reader.result as string).replace(/^data:[^,]*,/, ''));
        reader.onerror = () => reject(new Error('Could not read that file.'));
        reader.readAsDataURL(blob);
    });
}

/** Send a file to the server in pieces; returns the upload id to finish it with. */
export async function sendInChunks(
    file: File,
    kind: 'document' | 'program',
    onProgress: (fraction: number) => void,
): Promise<string> {
    const id = uploadId();
    for (let offset = 0; offset < file.size; offset += CHUNK_BYTES) {
        const data = await toBase64(file.slice(offset, offset + CHUNK_BYTES));
        await sendJson('POST', '/admin/documents/chunks', {
            upload_id: id,
            offset,
            data,
            kind,
        });
        onProgress(Math.min(1, (offset + CHUNK_BYTES) / file.size));
    }

    return id;
}
