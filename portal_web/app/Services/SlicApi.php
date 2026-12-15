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

    /** @return array<string, mixed> */
    public function plcProgramTags(string $plcId): array
    {
        try {
            return $this->json($this->http(60)->get('/plcs/'.rawurlencode($plcId).'/program-tags'));
        } catch (ConnectionException|RuntimeException $e) {
            return ['plc_id' => $plcId, 'error' => $e->getMessage(), 'tags' => [], 'count' => 0];
        }
    }

    public function plcProgramTagsCsv(string $plcId): Response
    {
        return $this->http(60)->get('/plcs/'.rawurlencode($plcId).'/program-tags.csv');
    }

    /** @return array<string, mixed> */
    public function plcLadder(string $plcId, string $block, bool $dark, string $view = 'readable'): array
    {
        try {
            return $this->json($this->http(75)->get('/plcs/'.rawurlencode($plcId).'/ladder', [
                'block' => $block,
                'dark' => $dark ? 'true' : 'false',
                'view' => $view !== '' ? $view : 'readable',
            ]));
        } catch (ConnectionException|RuntimeException $e) {
            return ['plc_id' => $plcId, 'error' => $e->getMessage()];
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
        return $this->json($this->http(180)->post('/chat/ask', $payload));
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
