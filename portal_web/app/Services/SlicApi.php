<?php

namespace App\Services;

use GuzzleHttp\Psr7\Utils;
use Illuminate\Http\Client\ConnectionException;
use Illuminate\Http\Client\PendingRequest;
use Illuminate\Http\Client\Response;
use Illuminate\Support\Facades\Cache;
use Illuminate\Support\Facades\Http;
use Illuminate\Validation\ValidationException;
use RuntimeException;

/** Client for the internal Python service (slicbot_api.py). */
class SlicApi
{
    public const RIGS_CACHE_KEY = 'slic:rigs';

    private function http(int $timeout = 20): PendingRequest
    {
        return Http::baseUrl(rtrim((string) config('services.slic.url'), '/'))
            ->withHeaders(['X-Slic-Token' => (string) config('services.slic.token')])
            ->acceptJson()
            ->timeout($timeout);
    }

    /** @return array<string, mixed> */
    private function json(Response $response): array
    {
        if (! $response->successful()) {
            $detail = $response->json('detail') ?? $response->body();
            throw new RuntimeException('SLICBOT API error ('.$response->status().'): '.$detail);
        }

        return $response->json() ?? [];
    }

    /**
     * Read-only /health ping against the internal Python API.
     * Used by the TEMPORARY dev-only Restart API poller.
     */
    public function health(): bool
    {
        try {
            $response = Http::baseUrl(rtrim((string) config('services.slic.url'), '/'))
                ->acceptJson()
                ->timeout(2)
                ->get('/health');

            return $response->successful() && (bool) $response->json('ok', false);
        } catch (ConnectionException|RuntimeException) {
            return false;
        }
    }

    /**
     * Rigs status (rigs + PLC ping results). The websocket poller refreshes the cache,
     * so pages normally read the last sweep instead of waiting for a new one.
     *
     * @return array{rigs: list<array<string, mixed>>, summary: array<string, int>, checked_at?: string}
     */
    public function rigs(bool $fresh = false): array
    {
        if (! $fresh && ($cached = Cache::get(self::RIGS_CACHE_KEY))) {
            return $cached;
        }
        try {
            $data = $this->json($this->http(30)->get('/rigs', ['force' => $fresh ? 'true' : 'false']));
        } catch (ConnectionException|RuntimeException $e) {
            report($e);

            return Cache::get(self::RIGS_CACHE_KEY) ?? ['rigs' => [], 'summary' => [], 'error' => 'SLICBOT API is not reachable.'];
        }
        Cache::put(self::RIGS_CACHE_KEY, $data, now()->addMinutes(5));

        return $data;
    }

    /** @return array<string, mixed>|null */
    public function rig(string $rigId): ?array
    {
        foreach ($this->rigs()['rigs'] ?? [] as $rig) {
            if (($rig['id'] ?? null) === $rigId) {
                return $rig;
            }
        }

        return null;
    }

    /** @return array<string, mixed> */
    public function plcSnapshot(string $plcId): array
    {
        try {
            // PLC_TIMEOUT on the Python side is 30 s; allow for its retry.
            return $this->json($this->http(75)->get('/plcs/'.rawurlencode($plcId).'/snapshot'));
        } catch (ConnectionException|RuntimeException $e) {
            return ['plc_id' => $plcId, 'error' => $e->getMessage()];
        }
    }

    /**
     * Raw HTTP response for /plcs/{id}/program-tags — never decodes the JSON body
     * (a large PLC can have ~60k tags / ~9 MB, which would exhaust PHP's 128 MB limit).
     */
    public function plcProgramTagsRaw(string $plcId, bool $live = false): Response
    {
        return $this->http(60)->get(
            '/plcs/'.rawurlencode($plcId).'/program-tags',
            $live ? ['live' => 1] : [],
        );
    }

    /**
     * @param  bool  $live  true adds live/value/extra on each tag and a `live` summary (slicbot_api ?live=1)
     * @return array<string, mixed>
     */
    public function plcProgramTags(string $plcId, bool $live = false): array
    {
        try {
            return $this->json($this->http(60)->get(
                '/plcs/'.rawurlencode($plcId).'/program-tags',
                $live ? ['live' => 1] : [],
            ));
        } catch (ConnectionException|RuntimeException $e) {
            return ['plc_id' => $plcId, 'error' => $e->getMessage(), 'tags' => [], 'count' => 0];
        }
    }

    /**
     * Logged values of chosen tags over a time range (read-only). Pass validated params only.
     *
     * @param  array{tags: string, from_ms: int, to_ms: int, step: string}  $params
     */
    public function plcHistory(string $plcId, array $params): Response
    {
        return $this->http(60)->get('/plcs/'.rawurlencode($plcId).'/history', $params);
    }

    /**
     * The same history as a CSV file; tz is an IANA zone for the local-time column.
     *
     * @param  array{tags: string, from_ms: int, to_ms: int, step: string, tz: string}  $params
     */
    public function plcHistoryCsv(string $plcId, array $params): Response
    {
        return $this->http(90)->get('/plcs/'.rawurlencode($plcId).'/history.csv', $params);
    }

    public function plcProgramTagsCsv(string $plcId): Response
    {
        return $this->http(60)->get('/plcs/'.rawurlencode($plcId).'/program-tags.csv');
    }

    /** Portal notes and units per tag address: { notes: { address: { note, units, updated_by, updated_at } } }. */
    public function plcTagNotes(string $plcId): Response
    {
        return $this->http(15)->get('/plcs/'.rawurlencode($plcId).'/tag-notes');
    }

    /**
     * Save one tag note; an empty note and empty units deletes it. Pass validated fields only.
     *
     * @param  array{address: string, note: string, units: string, user: string}  $body
     */
    public function savePlcTagNote(string $plcId, array $body): Response
    {
        return $this->http(15)->put('/plcs/'.rawurlencode($plcId).'/tag-notes', $body);
    }

    /** Symbol search and where-used for the PLC's active uploaded program (read-only). */
    public function plcProgramSearch(string $plcId, string $query): Response
    {
        return $this->http(30)->get('/plcs/'.rawurlencode($plcId).'/program/search', [
            'q' => $query,
        ]);
    }

    /**
     * Live contact/coil values for STEP 7 ladder (read-only).
     *
     * @param  int  $items  0 = values only; 1 = include describe rows (slower). Never pass other values.
     */
    public function plcLiveValues(string $plcId, int $items = 0): Response
    {
        $items = $items === 1 ? 1 : 0;

        return $this->http($items === 1 ? 30 : 15)->get(
            '/plcs/'.rawurlencode($plcId).'/live-values',
            ['items' => $items],
        );
    }

    /** @return array<string, mixed> */
    public function plcLadder(string $plcId, string $block, bool $dark): array
    {
        try {
            return $this->json($this->http(75)->get('/plcs/'.rawurlencode($plcId).'/ladder', [
                'block' => $block,
                'dark' => $dark ? 'true' : 'false',
                'view' => 'readable',
            ]));
        } catch (ConnectionException|RuntimeException $e) {
            return ['plc_id' => $plcId, 'error' => $e->getMessage()];
        }
    }

    /**
     * Active program import report (block list + summary). Returns null if no report exists.
     *
     * @return array<string, mixed>|null
     */
    public function plcImportReport(string $plcId): ?array
    {
        try {
            $response = $this->http(30)->get('/plcs/'.rawurlencode($plcId).'/import-report');
            if ($response->status() === 404) {
                return null;
            }

            return $this->json($response);
        } catch (ConnectionException|RuntimeException) {
            return null;
        }
    }

    /** @return list<array<string, mixed>> */
    public function knowledge(?string $rigId = null): array
    {
        try {
            return $this->json($this->http()->get('/knowledge', array_filter(['rig_id' => $rigId])))['docs'] ?? [];
        } catch (ConnectionException|RuntimeException $e) {
            report($e);

            return [];
        }
    }

    public function knowledgeFile(string $docId): Response
    {
        return $this->http(60)->get('/knowledge/'.rawurlencode($docId).'/file');
    }

    /**
     * Drop the PLC session, reload the Python code, clear its caches, and re-check every PLC.
     * The rigs check pings every PLC, so this can take a while with many offline.
     *
     * @return array<string, mixed>
     */
    public function hardReset(): array
    {
        try {
            $data = $this->json($this->http(120)->post('/admin/hard-reset'));
        } catch (ConnectionException $e) {
            report($e);
            throw ValidationException::withMessages(['reset' => 'The SLICBOT API is not reachable. Make sure it is running, then try again.']);
        } catch (RuntimeException $e) {
            throw ValidationException::withMessages(['reset' => $e->getMessage()]);
        }
        Cache::forget(self::RIGS_CACHE_KEY);

        return $data;
    }

    /**
     * Add a PDF to the knowledge base. The file is streamed from disk as the request body,
     * and closed straight after so the caller can delete it (Windows keeps open files).
     *
     * @param  array{file_name: string, title?: string, rig_id?: string, notes?: string, uploaded_by?: string}  $meta
     * @return array<string, mixed>
     */
    public function addKnowledge(string $path, array $meta): array
    {
        return $this->upload('/knowledge?'.http_build_query($meta), $path, 'application/pdf', 'document')['doc'] ?? [];
    }

    /**
     * Keep an uploaded program (.zip/.rar of the TIA export, one .xml, or a pack .md) as a new
     * version for one PLC, and switch that PLC to it unless activate is 0.
     *
     * @param  array{file_name: string, notes?: string, uploaded_by?: string, activate?: int}  $meta
     * @return array<string, mixed>
     */
    public function addProgram(string $plcId, string $path, array $meta): array
    {
        return $this->upload('/plcs/'.rawurlencode($plcId).'/programs?'.http_build_query($meta), $path, 'application/octet-stream', 'program');
    }

    /** Rebuild logic for the PLC's active stored program. */
    public function refreshProgram(string $plcId): array
    {
        return $this->json($this->http(120)->post('/plcs/'.rawurlencode($plcId).'/program/refresh'));
    }

    /**
     * TEMPORARY: move all stored programs, tag list and tag notes for one PLC to a deleted folder.
     *
     * @return array<string, mixed>
     */
    public function deleteAllPrograms(string $plcId, string $username): array
    {
        return $this->write('POST', '/plcs/'.rawurlencode($plcId).'/programs/delete-all', [
            'confirm' => 'DELETE ALL',
            'user' => $username,
        ], 'program');
    }

    /** A PLC's stored program version as a zip. */
    public function programFile(string $plcId, string $versionId): Response
    {
        return $this->http(60)->get('/plcs/'.rawurlencode($plcId).'/programs/'.rawurlencode($versionId).'/download');
    }

    /** Starter zip to upload as a PLC's first program (not used live). */
    public function programTemplate(string $plcId): Response
    {
        return $this->http(60)->get('/plcs/'.rawurlencode($plcId).'/programs/template/download');
    }

    /** @return array<string, mixed> */
    private function upload(string $url, string $path, string $contentType, string $errorKey): array
    {
        $handle = fopen($path, 'rb');
        if ($handle === false) {
            throw ValidationException::withMessages([$errorKey => 'The uploaded file could not be read.']);
        }
        $body = Utils::streamFor($handle);
        try {
            $response = $this->http(120)->withBody($body, $contentType)->post($url);
        } catch (ConnectionException $e) {
            report($e);
            throw ValidationException::withMessages([$errorKey => 'The SLICBOT API is not reachable. Make sure it is running, then try again.']);
        } finally {
            $body->close();
        }
        if (! $response->successful()) {
            throw ValidationException::withMessages([$errorKey => $this->errorDetail($response)]);
        }

        return $response->json() ?? [];
    }

    /**
     * @param  array<string, mixed>  $payload
     * @return array<string, mixed>
     */
    public function ask(array $payload): array
    {
        if (isset($payload['image_base64'])) {
            $payload['image_base64'] = preg_replace('/^data:[^,]*,/', '', (string) $payload['image_base64']);
            $mime = strtolower((string) ($payload['image_mime'] ?? ''));
            $payload['image_mime'] = $mime === 'image/jpg' ? 'image/jpeg' : $mime;
        }

        // The API ends an AI call at 300 s; this must stay under AskSlicbot::$timeout (330 s).
        return $this->json($this->http(320)->post('/chat/ask', $payload));
    }

    /**
     * Progress steps for one question. Null when the API does not answer or answers badly,
     * so the chat simply keeps showing "SlicBot is thinking…".
     *
     * @return array<string, mixed>|null
     */
    public function progress(string $requestId): ?array
    {
        try {
            $response = $this->http(3)->get('/chat/progress/'.rawurlencode($requestId));
        } catch (ConnectionException) {
            return null;
        }
        $body = $response->successful() ? $response->json() : null;

        return is_array($body) ? $body : null;
    }

    /**
     * Create, rename, or remove a rig or PLC. A 400 from the store becomes a form error.
     *
     * @param  array<string, mixed>  $body
     */
    public function writeRigs(string $method, string $path, array $body = []): void
    {
        $this->write($method, $path, $body);
        Cache::forget(self::RIGS_CACHE_KEY);
    }

    /**
     * Send a change to the Python service. A 400/422 becomes a form error under $errorKey.
     *
     * @param  array<string, mixed>  $body
     * @return array<string, mixed>
     */
    public function write(string $method, string $path, array $body = [], string $errorKey = 'form'): array
    {
        try {
            $response = $this->http(30)->send($method, $path, $body === [] ? [] : ['json' => $body]);
        } catch (ConnectionException $e) {
            report($e);
            throw ValidationException::withMessages([$errorKey => 'The SLICBOT API is not reachable. Make sure it is running, then try again.']);
        }
        if (in_array($response->status(), [400, 422], true)) {
            throw ValidationException::withMessages([$errorKey => $this->errorDetail($response)]);
        }

        return $this->json($response);
    }

    /**
     * Which AI keys are saved (masked, never the full key).
     *
     * @return list<array{name: string, label: string, help: string, set: bool, masked: string}>
     */
    public function apiKeys(): array
    {
        try {
            return $this->json($this->http()->get('/settings/api-keys'))['keys'] ?? [];
        } catch (ConnectionException|RuntimeException $e) {
            report($e);

            return [];
        }
    }

    /**
     * Ask Grok (through the Python service) to read PLC details from an image.
     *
     * @return array{fields: array<string, string>, model: string}
     */
    public function identifyPlc(string $imageBase64, string $mime): array
    {
        try {
            $response = $this->http(120)->post('/plcs/identify', [
                'image_base64' => $imageBase64,
                'mime' => $mime === 'image/jpg' ? 'image/jpeg' : $mime,
            ]);
        } catch (ConnectionException) {
            throw ValidationException::withMessages(['image' => 'SLICBOT API is not reachable.']);
        }
        if (! $response->successful()) {
            throw ValidationException::withMessages(['image' => $this->errorDetail($response)]);
        }

        return $response->json();
    }

    private function errorDetail(Response $response): string
    {
        $detail = $response->json('detail');
        if (is_string($detail) && $detail !== '') {
            return $detail;
        }
        if (is_array($detail)) {
            $messages = [];
            foreach ($detail as $row) {
                if (is_array($row) && isset($row['msg'])) {
                    $messages[] = (string) $row['msg'];
                }
            }
            if ($messages !== []) {
                return implode(' ', $messages);
            }
        }

        return 'Could not save that change.';
    }

    /** Broadcast channel names only allow a small character set; rig ids can contain spaces. */
    public static function channelKey(string $rigId): string
    {
        return preg_replace('/[^A-Za-z0-9_-]/', '_', $rigId) ?? $rigId;
    }
}
