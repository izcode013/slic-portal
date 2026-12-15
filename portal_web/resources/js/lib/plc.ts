import type { Plc } from '@/types/portal';

const DETAIL_LABELS = [
    ['equipment', 'Equipment'],
    ['manufacturer', 'Manufacturer'],
    ['model', 'Model / CPU'],
    ['part_number', 'Part number'],
    ['serial_number', 'Serial number'],
    ['firmware', 'Firmware'],
    ['location', 'Location'],
] as const satisfies readonly (readonly [keyof Plc, string])[];

export type PlcDetailKey = (typeof DETAIL_LABELS)[number][0];

/** The hardware details that are filled in, in display order. */
export function plcDetails(
    plc: Plc,
): { key: PlcDetailKey; label: string; value: string }[] {
    return DETAIL_LABELS.map(([key, label]) => ({
        key,
        label,
        value: String(plc[key] ?? '').trim(),
    })).filter((d) => d.value !== '');
}
