<?php

namespace App\Http\Controllers;

use App\Services\Audit;
use App\Services\SlicApi;
use Illuminate\Http\Client\ConnectionException;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;

/**
 * Portal notes and units on PLC tags. Everyone signed in reads them; only
 * User::TAG_NOTE_ROLES change them. Notes live in the SLICBOT API (SlicBot reads
 * them); they are never written to a PLC.
 */
class TagNoteController extends Controller
{
    public const NOTE_MAX = 300;

    public const UNITS_MAX = 16;

    public function __construct(private SlicApi $api) {}

    public function index(string $rig, string $plc): JsonResponse
    {
        $this->assertPlcOnRig($rig, $plc);

        try {
            $res = $this->api->plcTagNotes($plc);
        } catch (ConnectionException) {
            return response()->json(['message' => 'SLICBOT API is not reachable.'], 502);
        }
        if (! $res->successful()) {
            return $this->apiError($res->json('detail'), $res->status(), 'Tag notes could not be read.');
        }

        return response()->json(['notes' => $res->json('notes') ?? (object) []]);
    }

    public function update(Request $request, string $rig, string $plc): JsonResponse
    {
        abort_unless($request->user()?->canEditTagNotes(), 403, 'Only an Admin can change tag notes.');
        $input = $request->validate([
            'address' => ['required', 'string', 'max:120', 'not_regex:/[\x00-\x1F\x7F]/'],
            // Plain text; line breaks are allowed in a note, no other control characters.
            'note' => ['nullable', 'string', 'max:'.self::NOTE_MAX, 'not_regex:/[\x00-\x09\x0B-\x1F\x7F]/'],
            'units' => ['nullable', 'string', 'max:'.self::UNITS_MAX, 'not_regex:/[\x00-\x1F\x7F]/'],
        ]);
        $this->assertPlcOnRig($rig, $plc);

        $address = trim($input['address']);
        $note = trim((string) ($input['note'] ?? ''));
        $units = trim((string) ($input['units'] ?? ''));
        $old = $this->currentNote($plc, $address);
        $details = [
            'rig' => $rig,
            'plc' => $plc,
            'address' => $address,
            'change' => $note === '' && $units === '' ? 'deleted' : 'saved',
            'old_note' => $old['note'],
            'new_note' => $note,
            'old_units' => $old['units'],
            'new_units' => $units,
        ];

        try {
            $res = $this->api->savePlcTagNote($plc, [
                'address' => $address,
                'note' => $note,
                'units' => $units,
                'user' => (string) $request->user()->username,
            ]);
        } catch (ConnectionException) {
            Audit::record('tag_note_changed', $plc, $details, 'failed');

            return response()->json(['message' => 'SLICBOT API is not reachable.'], 502);
        }
        if (! $res->successful()) {
            Audit::record('tag_note_changed', $plc, $details, 'failed');

            return $this->apiError($res->json('detail'), $res->status(), 'The tag note could not be saved.');
        }
        Audit::record('tag_note_changed', $plc, $details);

        return response()->json($res->json() ?? ['ok' => true]);
    }

    /** @return array{note: string, units: string} */
    private function currentNote(string $plc, string $address): array
    {
        try {
            $res = $this->api->plcTagNotes($plc);
        } catch (ConnectionException) {
            return ['note' => '', 'units' => ''];
        }
        $notes = $res->successful() ? $res->json('notes') : null;
        if (! is_array($notes)) {
            return ['note' => '', 'units' => ''];
        }
        $key = self::norm($address);
        foreach ($notes as $addr => $row) {
            if (is_array($row) && self::norm((string) $addr) === $key) {
                return ['note' => (string) ($row['note'] ?? ''), 'units' => (string) ($row['units'] ?? '')];
            }
        }

        return ['note' => '', 'units' => ''];
    }

    private static function norm(string $address): string
    {
        return strtoupper((string) preg_replace('/\s+/', '', $address));
    }

    /** A 400 from the API carries a plain message for people; show it as is. */
    private function apiError(mixed $detail, int $status, string $fallback): JsonResponse
    {
        $message = is_string($detail) && $detail !== '' ? $detail : $fallback;

        return response()->json(['message' => $message], $status === 400 ? 422 : ($status >= 400 ? $status : 502));
    }

    private function assertPlcOnRig(string $rig, string $plc): void
    {
        $data = $this->api->rig($rig);
        abort_if($data === null, 404);
        abort_unless(collect($data['plcs'])->contains('id', $plc), 404);
    }
}
