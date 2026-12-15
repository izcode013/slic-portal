<?php

namespace App\Http\Controllers;

use App\Services\SlicApi;
use finfo;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\RedirectResponse;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\Artisan;
use Illuminate\Validation\Rule;
use Illuminate\Validation\ValidationException;
use Inertia\Inertia;
use Inertia\Response;
use RuntimeException;
use Symfony\Component\HttpFoundation\Response as SymfonyResponse;

/** AI keys, rigs, and PLCs. Admin accounts only. */
class AdminController extends Controller
{
    /** Optional hardware details stored with each PLC (see slicportal/fleet.py DETAIL_FIELDS). */
    private const DETAILS = ['equipment', 'manufacturer', 'model', 'part_number', 'serial_number', 'firmware', 'location'];

    private const IMAGE_MAX_BYTES = 3 * 1024 * 1024;

    private const CHUNK_MAX_BYTES = 3 * 1024 * 1024;

    /** Matches the knowledge base limit in slicportal/knowledge.py. */
    private const DOCUMENT_MAX_BYTES = 40 * 1024 * 1024;

    public function edit(Request $request, SlicApi $api): Response
    {
        $this->admin($request);
        $tab = in_array($request->query('tab'), ['rigs', 'programs', 'filter', 'system'], true) ? $request->query('tab') : 'ai';

        return Inertia::render('admin', [
            'tab' => $tab,
            'apiKeys' => $tab === 'ai' ? $api->apiKeys() : [],
            'docs' => $tab === 'rigs' ? $api->knowledge() : [],
            'answerFilter' => $tab === 'filter' ? $this->answerFilter($api) : null,
            'programRig' => $tab === 'programs' ? $request->query('rig') : null,
            'programPlc' => $tab === 'programs' ? $request->query('plc') : null,
            'programs' => $tab === 'programs' ? $this->programs($api, $request->query('plc')) : null,
            'programResult' => $tab === 'programs' ? $request->session()->get('programResult') : null,
        ]);
    }

    /** @return array<string, mixed> */
    private function answerFilter(SlicApi $api): array
    {
        try {
            return $api->write('GET', '/admin/answer-filter', [], 'filter');
        } catch (ValidationException|RuntimeException $e) {
            return ['error' => $e->getMessage()];
        }
    }

    /** Run pasted text through the Driller wording filter. */
    public function testAnswerFilter(Request $request, SlicApi $api): JsonResponse
    {
        $this->admin($request);
        $data = $request->validate(['text' => ['required', 'string', 'max:8000']]);

        return response()->json($api->write('POST', '/admin/answer-filter/test', $data, 'text'));
    }

    /**
     * One piece of an upload (a PDF manual or a program), base64 in a JSON body. PHP here takes
     * 2 MB uploads and 8 MB request bodies, so the browser sends files in 3 MB pieces, in order.
     */
    public function uploadDocumentChunk(Request $request): JsonResponse
    {
        $this->admin($request);
        $data = $request->validate([
            'upload_id' => ['required', 'uuid'],
            'offset' => ['required', 'integer', 'min:0'],
            'data' => ['required', 'string', 'max:'.(int) ceil(self::CHUNK_MAX_BYTES * 4 / 3) + 4],
            'kind' => ['nullable', Rule::in(['document', 'program'])],
        ]);
        $kind = $data['kind'] ?? 'document';
        $bytes = base64_decode($data['data'], true);
        if ($bytes === false || $bytes === '' || strlen($bytes) > self::CHUNK_MAX_BYTES) {
            throw ValidationException::withMessages([$kind => 'Part of the file could not be read. Try again.']);
        }
        $path = $this->uploadPath($data['upload_id']);
        $offset = (int) $data['offset'];

        if ($offset === 0) {
            $this->pruneUploads();
            if ($kind === 'document' && ! str_starts_with($bytes, '%PDF')) {
                throw ValidationException::withMessages(['document' => 'That file does not look like a PDF.']);
            }
            @mkdir(dirname($path), 0775, true);
            file_put_contents($path, '');
        }
        clearstatcache(true, $path);
        if (! is_file($path) || filesize($path) !== $offset) {
            throw ValidationException::withMessages([$kind => 'The upload got out of step. Start it again.']);
        }
        if ($offset + strlen($bytes) > self::DOCUMENT_MAX_BYTES) {
            @unlink($path);
            throw ValidationException::withMessages([$kind => $kind === 'document' ? 'PDFs can be up to 40 MB.' : 'Programs can be up to 40 MB.']);
        }
        file_put_contents($path, $bytes, FILE_APPEND | LOCK_EX);

        return response()->json(['received' => $offset + strlen($bytes)]);
    }

    /** Finish an upload: hand the assembled PDF to the knowledge base and remove the temp file. */
    public function storeDocument(Request $request, SlicApi $api): RedirectResponse
    {
        $this->admin($request);
        $data = $request->validate([
            'upload_id' => ['required', 'uuid'],
            'file_name' => ['required', 'string', 'max:200', 'regex:/\.pdf$/i'],
            'title' => ['nullable', 'string', 'max:200'],
            'rig_id' => ['required', 'string', 'max:64'],
            'notes' => ['nullable', 'string', 'max:2000'],
        ], [
            'file_name.regex' => 'Only PDF files can be uploaded.',
        ]);
        if ($api->rig($data['rig_id']) === null) {
            throw ValidationException::withMessages(['rig_id' => 'That rig no longer exists.']);
        }
        $path = $this->uploadPath($data['upload_id']);
        if (! is_file($path)) {
            throw ValidationException::withMessages(['document' => 'The upload was not found. Start it again.']);
        }

        try {
            $api->addKnowledge($path, [
                'file_name' => $data['file_name'],
                'title' => $data['title'] ?? '',
                'rig_id' => $data['rig_id'],
                'notes' => $data['notes'] ?? '',
                'uploaded_by' => (string) ($request->user()->username ?? $request->user()->name),
            ]);
        } finally {
            @unlink($path);
        }

        return to_route('admin.edit', ['tab' => 'rigs']);
    }

    public function destroyDocument(Request $request, SlicApi $api, string $doc): RedirectResponse
    {
        $this->admin($request);
        $api->write('DELETE', '/knowledge/'.rawurlencode($doc));

        return to_route('admin.edit', ['tab' => 'rigs']);
    }

    /** Finish a program upload: kept as a new version for the PLC, and (by default) used straight away. */
    public function storeProgram(Request $request, SlicApi $api, string $plc): RedirectResponse
    {
        $this->admin($request);
        $data = $request->validate([
            'upload_id' => ['required', 'uuid'],
            'file_name' => ['required', 'string', 'max:200', 'regex:/\.(zip|rar|xml|md|swxcf|swx|l5x|plcopen)$/i'],
            'notes' => ['nullable', 'string', 'max:2000'],
            'activate' => ['boolean'],
        ], [
            'file_name.regex' => 'Upload a .zip/.rar, .SwxCF, .L5X, PLCopen/.xml, or the pack .md file.',
        ]);
        $path = $this->uploadPath($data['upload_id']);
        if (! is_file($path)) {
            throw ValidationException::withMessages(['program' => 'The upload was not found. Start it again.']);
        }

        try {
            $result = $api->addProgram($plc, $path, [
                'file_name' => $data['file_name'],
                'notes' => $data['notes'] ?? '',
                'uploaded_by' => $this->by($request),
                'activate' => ($data['activate'] ?? true) ? 1 : 0,
            ]);
        } finally {
            @unlink($path);
        }

        return $this->backToPrograms($plc, $result);
    }

    /** Use a stored program version for the PLC; also how a revert is done. */
    public function activateProgram(Request $request, SlicApi $api, string $plc, string $version): RedirectResponse
    {
        $this->admin($request);
        $result = $api->write('POST', '/plcs/'.rawurlencode($plc).'/programs/'.rawurlencode($version).'/activate?'.http_build_query(['by' => $this->by($request)]), [], 'program');

        return $this->backToPrograms($plc, ['activated' => $result]);
    }

    /** @param  array<string, mixed>  $result */
    private function backToPrograms(string $plc, array $result): RedirectResponse
    {
        $params = ['tab' => 'programs', 'plc' => $plc];
        $rig = request()->query('rig') ?? request()->input('rig') ?? ($result['rig_id'] ?? null);

        if (is_string($rig) && $rig !== '') {
            $params['rig'] = $rig;
        }

        return to_route('admin.edit', $params)->with('programResult', $result);
    }

    /** A PLC's stored program version as a zip. */
    public function downloadProgram(Request $request, SlicApi $api, string $plc, string $version): SymfonyResponse
    {
        $this->admin($request);
        $res = $api->programFile($plc, $version);

        return $this->programZip($res);
    }

    /** Starter zip (docs/samples + pack) to upload as this PLC's first program. Not used live. */
    public function downloadProgramTemplate(Request $request, SlicApi $api, string $plc): SymfonyResponse
    {
        $this->admin($request);
        $res = $api->programTemplate($plc);

        return $this->programZip($res);
    }

    private function programZip(\Illuminate\Http\Client\Response $res): SymfonyResponse
    {
        abort_unless($res->successful(), $res->status() === 404 ? 404 : 502);
        $name = 'program.zip';
        if (preg_match('/filename="?([^";]+)"?/i', (string) $res->header('Content-Disposition'), $m)) {
            $name = basename($m[1]);
        }

        return response($res->body(), 200, [
            'Content-Type' => 'application/zip',
            'Content-Disposition' => 'attachment; filename="'.addcslashes($name, '"\\').'"',
            'X-Content-Type-Options' => 'nosniff',
        ]);
    }

    /** @return array<string, mixed>|null */
    private function programs(SlicApi $api, mixed $plc): ?array
    {
        if (! is_string($plc) || $plc === '') {
            return null;
        }
        try {
            return $api->write('GET', '/plcs/'.rawurlencode($plc).'/programs', [], 'program');
        } catch (ValidationException|RuntimeException $e) {
            return ['error' => $e->getMessage()];
        }
    }

    private function by(Request $request): string
    {
        return (string) ($request->user()->username ?? $request->user()->name);
    }

    private function uploadPath(string $uploadId): string
    {
        return storage_path('app/private/kb-uploads/'.strtolower($uploadId).'.part');
    }

    /** Uploads abandoned part-way are removed after an hour. */
    private function pruneUploads(): void
    {
        foreach (glob(storage_path('app/private/kb-uploads/*.part')) ?: [] as $file) {
            if (filemtime($file) < time() - 3600) {
                @unlink($file);
            }
        }
    }

    public function updateApiKey(Request $request, SlicApi $api, string $key): RedirectResponse
    {
        $this->admin($request);
        $data = $request->validate([
            'value' => ['required', 'string', 'min:8', 'max:300', 'regex:/^[A-Za-z0-9._:\-]+$/'],
        ], [
            'value.regex' => 'Paste only the key, with no spaces.',
        ]);
        $api->write('PUT', '/settings/api-keys/'.rawurlencode($key), $data, 'value');

        return to_route('admin.edit', ['tab' => 'ai']);
    }

    public function destroyApiKey(Request $request, SlicApi $api, string $key): RedirectResponse
    {
        $this->admin($request);
        $api->write('DELETE', '/settings/api-keys/'.rawurlencode($key));

        return to_route('admin.edit', ['tab' => 'ai']);
    }

    /** Grok usage and spend as reported by xAI (needs the management key). */
    public function grokUsage(Request $request, SlicApi $api): JsonResponse
    {
        $this->admin($request);

        return response()->json($api->write('GET', '/settings/ai-usage/grok', [], 'usage'));
    }

    /** Hard reset: PLC session, Python code and caches, Laravel caches; then a fresh rigs check. */
    public function hardReset(Request $request, SlicApi $api): JsonResponse
    {
        $this->admin($request);
        $result = $api->hardReset();
        Artisan::call('view:clear');
        $api->rigs(fresh: true);

        return response()->json($result);
    }

    public function testApiKey(Request $request, SlicApi $api, string $key): JsonResponse
    {
        $this->admin($request);

        return response()->json($api->write('POST', '/settings/api-keys/'.rawurlencode($key).'/test'));
    }

    public function storeRig(Request $request, SlicApi $api): RedirectResponse
    {
        $this->admin($request);
        $data = $request->validate([
            'rig_id' => ['required', 'string', 'max:64'],
        ]);
        $api->writeRigs('POST', '/rigs', $data);

        return to_route('admin.edit', ['tab' => 'rigs']);
    }

    public function updateRig(Request $request, SlicApi $api, string $rig): RedirectResponse
    {
        $this->admin($request);
        $data = $request->validate([
            'rig_id' => ['required', 'string', 'max:64'],
        ]);
        $api->writeRigs('PATCH', '/rigs/'.rawurlencode($rig), $data);

        return to_route('admin.edit', ['tab' => 'rigs']);
    }

    public function destroyRig(Request $request, SlicApi $api, string $rig): RedirectResponse
    {
        $this->admin($request);
        $api->writeRigs('DELETE', '/rigs/'.rawurlencode($rig));

        return to_route('admin.edit', ['tab' => 'rigs']);
    }

    public function storePlc(Request $request, SlicApi $api): RedirectResponse
    {
        $this->admin($request);
        $api->writeRigs('POST', '/plcs', $this->plc($request));

        return to_route('admin.edit', ['tab' => 'rigs']);
    }

    public function updatePlc(Request $request, SlicApi $api, string $plc): RedirectResponse
    {
        $this->admin($request);
        $api->writeRigs('PATCH', '/plcs/'.rawurlencode($plc), $this->plc($request));

        return to_route('admin.edit', ['tab' => 'rigs']);
    }

    public function destroyPlc(Request $request, SlicApi $api, string $plc): RedirectResponse
    {
        $this->admin($request);
        $api->writeRigs('DELETE', '/plcs/'.rawurlencode($plc));

        return to_route('admin.edit', ['tab' => 'rigs']);
    }

    /** @return array<string, mixed> */
    private function plc(Request $request): array
    {
        $data = $this->blanks($request->validate([
            'rig_id' => ['required', 'string', 'max:64'],
            'name' => ['required', 'string', 'max:120'],
            'host' => ['nullable', 'string', 'max:255'],
            'opc_url' => ['nullable', 'string', 'max:300'],
            'notes' => ['nullable', 'string', 'max:500'],
            ...self::detailRules(),
        ]), ['host', 'opc_url', 'notes', ...self::DETAILS]);
        // Temporary: allow saving a PLC without a live address so programs can be tested.
        if (($data['host'] ?? '') === '') {
            $data['host'] = '0.0.0.0';
        }
        if (($data['opc_url'] ?? '') === '') {
            $data['opc_url'] = 'opc.tcp://'.$data['host'].':4840';
        }

        return $data;
    }

    /**
     * Read PLC details from a photo or screenshot. The image arrives base64-encoded in the
     * JSON body (PHP's file upload limit is 2 MB) and is only held in memory for this request.
     */
    public function identifyPlc(Request $request, SlicApi $api): JsonResponse
    {
        $this->admin($request);
        $data = $request->validate([
            'image' => ['required', 'string', 'max:'.(int) ceil(self::IMAGE_MAX_BYTES * 4 / 3) + 4],
        ]);
        $bytes = base64_decode($data['image'], true);
        if ($bytes === false || $bytes === '') {
            throw ValidationException::withMessages(['image' => 'That image could not be read.']);
        }
        if (strlen($bytes) > self::IMAGE_MAX_BYTES) {
            throw ValidationException::withMessages(['image' => 'Images can be up to 3 MB.']);
        }
        $mime = (new finfo(FILEINFO_MIME_TYPE))->buffer($bytes);
        if (! in_array($mime, ['image/png', 'image/jpeg', 'image/webp'], true)) {
            throw ValidationException::withMessages(['image' => 'Use a PNG, JPG, or WebP image.']);
        }
        unset($bytes);

        return response()->json($api->identifyPlc($data['image'], $mime));
    }

    /** @return array<string, list<string>> */
    private static function detailRules(): array
    {
        return array_fill_keys(self::DETAILS, ['nullable', 'string', 'max:120']);
    }

    /**
     * Empty optional fields arrive as null. The store keeps them as text.
     *
     * @param  array<string, mixed>  $data
     * @param  list<string>  $keys
     * @return array<string, mixed>
     */
    private function blanks(array $data, array $keys): array
    {
        foreach ($keys as $key) {
            $data[$key] = $data[$key] ?? '';
        }

        return $data;
    }

    private function admin(Request $request): void
    {
        abort_unless($request->user()?->isAdmin(), 403);
    }
}
