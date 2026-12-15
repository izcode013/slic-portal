<?php

namespace App\Http\Controllers;

use App\Console\Commands\WatchRigs;
use App\Events\PlcLiveUpdated;
use App\Models\ChatConversation;
use App\Models\ChatMessage;
use App\Services\SlicApi;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Symfony\Component\HttpFoundation\Response as SymfonyResponse;
use Inertia\Inertia;
use Inertia\Response;

class RigController extends Controller
{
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

    /** Tags from the PLC's active uploaded program. */
    public function programTags(string $rig, string $plc): JsonResponse
    {
        $data = $this->api->rig($rig);
        abort_if($data === null, 404);
        abort_unless(collect($data['plcs'])->contains('id', $plc), 404);

        return response()->json($this->api->plcProgramTags($plc));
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

    /** Rebuild logic from the PLC's stored program. Admin and Technician only. */
    public function refreshProgram(Request $request, string $rig, string $plc): JsonResponse
    {
        abort_unless(in_array($request->user()?->role, ['Admin', 'Technician'], true), 403);
        $data = $this->api->rig($rig);
        abort_if($data === null, 404);
        abort_unless(collect($data['plcs'])->contains('id', $plc), 404);

        try {
            return response()->json($this->api->refreshProgram($plc));
        } catch (\RuntimeException $e) {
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
            // readable = SLIC template; grid = vendor cells. Claude adds support on the API.
            'view' => ['nullable', 'string', 'in:readable,grid'],
        ]);
        $data = $this->api->rig($rig);
        abort_if($data === null, 404);
        abort_unless(collect($data['plcs'])->contains('id', $plc), 404);

        return response()->json($this->api->plcLadder(
            $plc,
            (string) ($input['block'] ?? ''),
            $request->boolean('dark'),
            (string) ($input['view'] ?? 'readable'),
        ));
    }

    /** Page heartbeat: keep live values flowing while the rig is open. */
    public function watch(string $rig): JsonResponse
    {
        WatchRigs::markWatched($rig);

        return response()->json(['ok' => true]);
    }
}
