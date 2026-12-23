<?php

namespace App\Http\Controllers;

use App\Console\Commands\WatchRigs;
use App\Events\PlcLiveUpdated;
use App\Models\ChatConversation;
use App\Models\ChatMessage;
use App\Services\Audit;
use App\Services\SlicApi;
use Illuminate\Http\Client\ConnectionException;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\RedirectResponse;
use Illuminate\Http\Request;
use Illuminate\Validation\ValidationException;
use Inertia\Inertia;
use Inertia\Response;
use Symfony\Component\HttpFoundation\Response as SymfonyResponse;

class RigController extends Controller
{
    public const HISTORY_MAX_TAGS = 12;

    public const HISTORY_MAX_DAYS = 31;

    /** auto, raw, or a bucket size in seconds (1 s … 1 h). */
    public const HISTORY_STEPS = ['auto', 'raw', '1', '5', '10', '30', '60', '300', '600', '1800', '3600'];

    /** Relative ranges the History page can keep in its address instead of from/to. */
    public const HISTORY_RANGES = ['15m', '1h', '6h', '24h', '7d'];

    private const HISTORY_TAG_PATTERN = '/^[A-Za-z0-9%._:\[\] \-]+$/';

    public function __construct(private SlicApi $api) {}

    /** Rigs page: every rig with its PLCs and online state. */
    public function index(): Response
    {
        $status = $this->api->rigs();

        return Inertia::render('rigs/index', [
            'summary' => $status['summary'] ?? [],
            'apiError' => $status['error'] ?? null,
        ]);
    }

    /** One rig: Overview, PLCs, or SlicBot tab. */
    public function show(Request $request, string $rig, string $tab = 'overview'): Response
    {
        abort_unless(in_array($tab, ['overview', 'plcs', 'chat'], true), 404);
        $data = $this->api->rig($rig);
        abort_if($data === null, 404, 'Rig not found.');
        WatchRigs::markWatched($rig);

        $user = $request->user();
        $conversationId = $tab === 'chat' ? ChatConversation::currentId($user, $rig) : null;
        if ($conversationId) {
            ChatMessage::expireStale($user->id, $rig);
        }
        $messages = $conversationId
            ? ChatMessage::query()
                ->where('user_id', $user->id)
                ->where('rig_id', $rig)
                ->where('conversation_id', $conversationId)
                ->latest('id')
                ->limit(50)
                ->get()
                ->reverse()
                ->values()
                ->map->toClient($user)
            : [];

        return Inertia::render('rigs/show', [
            'rig' => $data,
            'tab' => $tab,
            'channel' => 'rig.'.SlicApi::channelKey($rig),
            'messages' => $messages,
            'conversationId' => $conversationId,
            'docs' => Inertia::defer(fn () => $this->api->knowledge($rig)),
        ]);
    }

    /**
     * Read every online PLC on the rig now. Answers over the rig channel too, so other
     * viewers get the same values; also keeps the rig on the poller's watch list.
     */
    public function live(string $rig): JsonResponse
    {
        $data = $this->api->rig($rig);
        abort_if($data === null, 404);
        WatchRigs::markWatched($rig);

        $out = [];
        foreach ($data['plcs'] as $plc) {
            if (empty($plc['online'])) {
                $out[] = ['plc_id' => $plc['id'], 'online' => false, 'error' => 'PLC did not answer the last ping.'];

                continue;
            }
            $snap = $this->api->plcSnapshot($plc['id']);
            PlcLiveUpdated::dispatch($rig, $snap);
            $out[] = $snap;
        }

        return response()->json(['snapshots' => $out]);
    }

    /** Tags from the PLC's active uploaded program; with ?live=1 each tag also carries its live value. */
    public function programTags(Request $request, string $rig, string $plc): SymfonyResponse
    {
        $data = $this->api->rig($rig);
        abort_if($data === null, 404);
        abort_unless(collect($data['plcs'])->contains('id', $plc), 404);

        // Only forward live=1 — never other query text.
        $live = $request->query('live') === '1';

        try {
            $res = $this->api->plcProgramTagsRaw($plc, $live);
        } catch (ConnectionException) {
            return response()->json([
                'plc_id' => $plc,
                'error' => 'SLICBOT API is not reachable.',
                'message' => 'SLICBOT API is not reachable.',
                'tags' => [],
                'count' => 0,
            ], 502);
        }

        if (! $res->successful()) {
            $detail = $res->json('detail');
            $message = is_string($detail) && $detail !== ''
                ? $detail
                : 'The program tag list could not be loaded.';

            return response()->json([
                'plc_id' => $plc,
                'error' => $message,
                'message' => $message,
                'tags' => [],
                'count' => 0,
            ], $res->status() >= 400 ? $res->status() : 502);
        }

        // Pass the API's JSON bytes straight through without decoding/re-encoding.
        return response($res->body(), $res->status(), [
            'Content-Type' => 'application/json; charset=utf-8',
        ]);
    }

    /** Symbol search + where-used for the PLC's active uploaded program (read-only). */
    public function programSearch(Request $request, string $rig, string $plc): JsonResponse
    {
        $data = $this->api->rig($rig);
        abort_if($data === null, 404);
        abort_unless(collect($data['plcs'])->contains('id', $plc), 404);

        $q = trim((string) $request->query('q', ''));
        if (mb_strlen($q) < 2) {
            return response()->json(['message' => 'Type at least 2 characters.'], 422);
        }
        if (mb_strlen($q) > 120) {
            return response()->json(['message' => 'Search query is too long.'], 422);
        }

        try {
            $res = $this->api->plcProgramSearch($plc, $q);
        } catch (ConnectionException) {
            return response()->json(['message' => 'SLICBOT API is not reachable.'], 502);
        }

        if (! $res->successful()) {
            $message = $res->json('detail') ?: 'Symbol search failed.';

            return response()->json(['message' => $message], $res->status() >= 400 ? $res->status() : 502);
        }

        return response()->json($res->json() ?? []);
    }

    /** Live contact/coil values for the ladder view (read-only proxy). */
    public function liveValues(Request $request, string $rig, string $plc): JsonResponse
    {
        $data = $this->api->rig($rig);
        abort_if($data === null, 404);
        abort_unless(collect($data['plcs'])->contains('id', $plc), 404);

        // Only forward integer 0 or 1 — never other query text.
        $items = $request->query('items') === '1' || $request->query('items') === 1 ? 1 : 0;

        try {
            $res = $this->api->plcLiveValues($plc, $items);
        } catch (ConnectionException) {
            return response()->json(['message' => 'SLICBOT API is not reachable.'], 502);
        }

        if (! $res->successful()) {
            $message = $res->json('detail') ?: 'Live values failed.';

            return response()->json(['message' => $message], $res->status() >= 400 ? $res->status() : 502);
        }

        return response()->json($res->json() ?? []);
    }

    /** CSV of the active program tags, for software that reads those tags from the PLC. */
    public function programTagsCsv(string $rig, string $plc): SymfonyResponse
    {
        $data = $this->api->rig($rig);
        abort_if($data === null, 404);
        abort_unless(collect($data['plcs'])->contains('id', $plc), 404);
        $res = $this->api->plcProgramTagsCsv($plc);
        if (! $res->successful()) {
            $message = $res->json('detail') ?: 'The program tag CSV could not be created.';

            return response()->json(['message' => $message], $res->status() >= 400 ? $res->status() : 502);
        }
        $name = 'program-tags.csv';
        if (preg_match('/filename="?([^";]+)"?/i', (string) $res->header('Content-Disposition'), $m)) {
            $name = basename($m[1]);
        }

        return response($res->body(), 200, [
            'Content-Type' => 'text/csv; charset=utf-8',
            'Content-Disposition' => 'attachment; filename="'.addcslashes($name, '"\\').'"',
            'X-Content-Type-Options' => 'nosniff',
        ]);
    }

    /** Logged values of up to 12 tags over a time range, for the graph (read-only proxy). */
    public function history(Request $request, string $rig, string $plc): JsonResponse
    {
        $this->assertPlcOnRig($rig, $plc);
        $params = $this->historyParams($request);

        try {
            $res = $this->api->plcHistory($plc, $params);
        } catch (ConnectionException) {
            $this->recordHistory('history_graph', $plc, $params, 'failed');

            return response()->json(['message' => 'SLICBOT API is not reachable.'], 502);
        }
        if (! $res->successful()) {
            $this->recordHistory('history_graph', $plc, $params, 'failed');

            return response()->json(
                ['message' => $res->json('detail') ?: 'Tag history failed.'],
                $res->status() >= 400 ? $res->status() : 502,
            );
        }
        $this->recordHistory('history_graph', $plc, $params);

        return response()->json($res->json() ?? []);
    }

    /** The same history as a CSV file; passes the API's file and filename through. */
    public function historyCsv(Request $request, string $rig, string $plc): SymfonyResponse
    {
        $this->assertPlcOnRig($rig, $plc);
        $params = $this->historyParams($request, withTz: true);

        try {
            $res = $this->api->plcHistoryCsv($plc, $params);
        } catch (ConnectionException) {
            $this->recordHistory('history_export', $plc, $params, 'failed');

            return response()->json(['message' => 'SLICBOT API is not reachable.'], 502);
        }
        if (! $res->successful()) {
            $this->recordHistory('history_export', $plc, $params, 'failed');

            return response()->json(
                ['message' => $res->json('detail') ?: 'The tag history CSV could not be created.'],
                $res->status() >= 400 ? $res->status() : 502,
            );
        }
        $this->recordHistory('history_export', $plc, $params);
        $name = 'history.csv';
        if (preg_match('/filename="?([^";]+)"?/i', (string) $res->header('Content-Disposition'), $m)) {
            $name = basename($m[1]);
        }

        return response($res->body(), 200, [
            'Content-Type' => 'text/csv; charset=utf-8',
            'Content-Disposition' => 'attachment; filename="'.addcslashes($name, '"\\').'"',
            'X-Content-Type-Options' => 'nosniff',
        ]);
    }

    /**
     * History page for one PLC: table and graph of logged values. Read-only.
     * Its state lives in the address; anything unknown or malformed is dropped by
     * redirecting to the cleaned address.
     */
    public function tagHistory(Request $request, string $rig, string $plc): Response|RedirectResponse
    {
        $data = $this->api->rig($rig);
        abort_if($data === null, 404, 'Rig not found.');
        $found = collect($data['plcs'])->firstWhere('id', $plc);
        abort_if($found === null, 404, 'PLC not found.');

        $raw = $request->query();
        $clean = $this->cleanHistoryQuery($raw);
        if ($clean != $raw) {
            return redirect()->route('rigs.tag-history', ['rig' => $rig, 'plc' => $plc, ...$clean]);
        }
        WatchRigs::markWatched($rig);

        return Inertia::render('rigs/history', [
            'rig' => $data,
            'plcId' => $plc,
        ]);
    }

    /** Records a CSV the History page built from its loaded data (no values are sent or kept). */
    public function historyExported(Request $request, string $rig, string $plc): JsonResponse
    {
        $this->assertPlcOnRig($rig, $plc);
        $this->recordHistory('history_export', $plc, $this->historyParams($request));

        return response()->json(['ok' => true]);
    }

    /** Records a printed history graph (no values are sent or kept). */
    public function historyPrinted(Request $request, string $rig, string $plc): JsonResponse
    {
        $this->assertPlcOnRig($rig, $plc);
        $this->recordHistory('history_print', $plc, $this->historyParams($request));

        return response()->json(['ok' => true]);
    }

    /**
     * @param  array<string, mixed>  $query
     * @return array<string, string>
     */
    private function cleanHistoryQuery(array $query): array
    {
        $clean = [];
        if (is_string($query['tags'] ?? null)) {
            $tags = [];
            foreach (explode(',', $query['tags']) as $tag) {
                $tag = trim($tag);
                if ($tag !== '' && strlen($tag) <= 80 && preg_match(self::HISTORY_TAG_PATTERN, $tag) && ! in_array($tag, $tags, true)) {
                    $tags[] = $tag;
                }
            }
            if ($tags) {
                $clean['tags'] = implode(',', array_slice($tags, 0, self::HISTORY_MAX_TAGS));
            }
        }
        $from = $query['from'] ?? null;
        $to = $query['to'] ?? null;
        if (is_string($from) && is_string($to) && ctype_digit($from) && ctype_digit($to)
            && (int) $to > (int) $from && (int) $to - (int) $from <= self::HISTORY_MAX_DAYS * 86_400_000) {
            $clean['from'] = $from;
            $clean['to'] = $to;
        } elseif (in_array($query['range'] ?? null, self::HISTORY_RANGES, true)) {
            $clean['range'] = $query['range'];
        }
        if (in_array($query['step'] ?? null, self::HISTORY_STEPS, true)) {
            $clean['step'] = $query['step'];
        }
        if (in_array($query['view'] ?? null, ['table', 'graph'], true)) {
            $clean['view'] = $query['view'];
        }

        return $clean;
    }

    private function assertPlcOnRig(string $rig, string $plc): void
    {
        $data = $this->api->rig($rig);
        abort_if($data === null, 404);
        abort_unless(collect($data['plcs'])->contains('id', $plc), 404);
    }

    /**
     * Only these params go to the API, and only in these shapes.
     *
     * @return array{tags: string, from_ms: int, to_ms: int, step: string, tz?: string}
     */
    private function historyParams(Request $request, bool $withTz = false): array
    {
        $allowed = $withTz ? ['tags', 'from_ms', 'to_ms', 'step', 'tz'] : ['tags', 'from_ms', 'to_ms', 'step'];
        $unknown = array_diff(array_keys($request->all()), $allowed);
        if ($unknown) {
            throw ValidationException::withMessages([
                'params' => 'Unknown parameter: '.implode(', ', array_map(fn ($k) => mb_substr((string) $k, 0, 40), $unknown)).'.',
            ]);
        }
        $input = $request->validate([
            'tags' => [
                'required', 'string', 'max:1200',
                // Comma list of PLC addresses (M439.5, DB30.DBX0.0, %I0.1, Local:1:I.Data[0] …).
                'regex:/^[A-Za-z0-9%._:\[\] \-]+(,[A-Za-z0-9%._:\[\] \-]+)*$/',
                function (string $attribute, mixed $value, \Closure $fail): void {
                    if (count(array_filter(explode(',', (string) $value), fn ($t) => trim($t) !== '')) > self::HISTORY_MAX_TAGS) {
                        $fail('Pick at most '.self::HISTORY_MAX_TAGS.' tags.');
                    }
                },
            ],
            'from_ms' => ['required', 'integer', 'min:0'],
            'to_ms' => [
                'required', 'integer', 'gt:from_ms',
                function (string $attribute, mixed $value, \Closure $fail) use ($request): void {
                    if ((int) $value - (int) $request->input('from_ms') > self::HISTORY_MAX_DAYS * 86_400_000) {
                        $fail('Pick a range of at most '.self::HISTORY_MAX_DAYS.' days.');
                    }
                },
            ],
            'step' => ['nullable', 'string', 'in:'.implode(',', self::HISTORY_STEPS)],
            'tz' => $withTz ? ['nullable', 'string', 'max:64', 'timezone:all'] : ['prohibited'],
        ]);

        $tags = implode(',', array_map('trim', array_filter(explode(',', $input['tags']), fn ($t) => trim($t) !== '')));
        $params = [
            'tags' => $tags,
            'from_ms' => (int) $input['from_ms'],
            'to_ms' => (int) $input['to_ms'],
            'step' => (string) ($input['step'] ?? 'auto'),
        ];
        if ($withTz) {
            $params['tz'] = (string) ($input['tz'] ?? 'UTC');
        }

        return $params;
    }

    /** @param array{tags: string, from_ms: int, to_ms: int, step: string} $params */
    private function recordHistory(string $action, string $plc, array $params, string $result = 'ok'): void
    {
        Audit::record($action, $plc, [
            'plc' => $plc,
            'tag_count' => count(explode(',', $params['tags'])),
            'from_ms' => $params['from_ms'],
            'to_ms' => $params['to_ms'],
            'step' => $params['step'],
        ], $result);
    }

    /** Rebuild logic from the PLC's stored program. Admin and Technician only. */
    public function refreshProgram(Request $request, string $rig, string $plc): JsonResponse
    {
        abort_unless(in_array($request->user()?->role, ['Admin', 'Technician'], true), 403);
        $data = $this->api->rig($rig);
        abort_if($data === null, 404);
        abort_unless(collect($data['plcs'])->contains('id', $plc), 404);

        try {
            $result = $this->api->refreshProgram($plc);
            Audit::record('program_refreshed', $plc, ['rig' => $rig, 'plc' => $plc]);

            return response()->json($result);
        } catch (\RuntimeException $e) {
            Audit::record('program_refreshed', $plc, ['rig' => $rig, 'plc' => $plc], 'failed');
            $message = $e->getMessage();
            if (preg_match('/^SLICBOT API error \(\d+\): (.*)$/s', $message, $match)) {
                $message = $match[1];
            }

            return response()->json(['message' => $message], 422);
        }
    }

    /** One program block of a PLC as live ladder (an HTML page drawn by the SLICBOT API). */
    public function ladder(Request $request, string $rig, string $plc): JsonResponse
    {
        $input = $request->validate([
            // Proficy LD block names (e.g. _MAIN, AAMain_Hydraulic) as well as TIA sheets.
            'block' => ['nullable', 'string', 'max:120'],
            'dark' => ['sometimes', 'boolean'],
        ]);
        $data = $this->api->rig($rig);
        abort_if($data === null, 404);
        abort_unless(collect($data['plcs'])->contains('id', $plc), 404);

        return response()->json($this->api->plcLadder(
            $plc,
            (string) ($input['block'] ?? ''),
            $request->boolean('dark'),
        ));
    }

    /** Page heartbeat: keep live values flowing while the rig is open. */
    public function watch(string $rig): JsonResponse
    {
        WatchRigs::markWatched($rig);

        return response()->json(['ok' => true]);
    }
}
