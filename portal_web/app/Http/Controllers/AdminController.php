<?php

namespace App\Http\Controllers;

use App\Models\PortalSetting;
use App\Services\Audit;
use App\Services\SlicApi;
use finfo;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\RedirectResponse;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\Artisan;
use Illuminate\Support\Facades\Hash;
use Illuminate\Support\Facades\RateLimiter;
use Illuminate\Validation\Rule;
use Illuminate\Validation\ValidationException;
use Inertia\Inertia;
use Inertia\Response;
use RuntimeException;
use Symfony\Component\HttpFoundation\Response as SymfonyResponse;
use Throwable;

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
            'programResult' => $tab === 'programs' ? $this->slimProgramResult($request->session()->get('programResult')) : null,
            'signupAccessCode' => $tab === 'system' ? PortalSetting::signupAccessCode() : null,
        ]);
    }

    /** Set or clear the access code required on the sign-up page. */
    public function updateSignupAccessCode(Request $request): JsonResponse
    {
        $this->admin($request);
        $data = $request->validate([
            'access_code' => ['nullable', 'string', 'max:128'],
        ]);

        $wasOpen = PortalSetting::signupAccessCode() !== '';
        PortalSetting::setSignupAccessCode($data['access_code'] ?? '');
        $open = PortalSetting::signupAccessCode() !== '';
        Audit::record(
            $open ? 'signup_code_changed' : 'signup_closed',
            'signup_access_code',
            ['setting' => 'signup_access_code', 'change' => 'changed', 'old_state' => $wasOpen ? 'open' : 'closed', 'new_state' => $open ? 'open' : 'closed'],
        );

        return response()->json([
            'access_code' => PortalSetting::signupAccessCode(),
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

        $size = (int) filesize($path);
        $details = ['file_name' => $data['file_name'], 'size' => $size, 'rig' => $data['rig_id']];
        try {
            $api->addKnowledge($path, [
                'file_name' => $data['file_name'],
                'title' => $data['title'] ?? '',
                'rig_id' => $data['rig_id'],
                'notes' => $data['notes'] ?? '',
                'uploaded_by' => (string) ($request->user()->username ?? $request->user()->name),
            ]);
        } catch (Throwable $e) {
            Audit::record('knowledge_doc_added', $data['file_name'], $details, 'failed');
            throw $e;
        } finally {
            @unlink($path);
        }
        Audit::record('knowledge_doc_added', $data['file_name'], $details);

        return to_route('admin.edit', ['tab' => 'rigs']);
    }

    public function destroyDocument(Request $request, SlicApi $api, string $doc): RedirectResponse
    {
        $this->admin($request);
        $api->write('DELETE', '/knowledge/'.rawurlencode($doc));
        Audit::record('knowledge_doc_removed', $doc);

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

        $details = [
            'file_name' => $data['file_name'],
            'size' => (int) filesize($path),
            'plc' => $plc,
            'activate' => (bool) ($data['activate'] ?? true),
        ];
        try {
            $result = $api->addProgram($plc, $path, [
                'file_name' => $data['file_name'],
                'notes' => $data['notes'] ?? '',
                'uploaded_by' => $this->by($request),
                'activate' => ($data['activate'] ?? true) ? 1 : 0,
            ]);
        } catch (Throwable $e) {
            Audit::record('program_uploaded', $plc, $details, 'failed');
            throw $e;
        } finally {
            @unlink($path);
        }
        $version = $result['version']['id'] ?? $result['version_id'] ?? null;
        Audit::record('program_uploaded', $plc, $details + (is_scalar($version) ? ['version' => (string) $version] : []));

        return $this->backToPrograms($plc, $this->slimProgramResult($result) ?? []);
    }

    /** Load one program block on demand instead of sending all networks with the Programs page. */
    public function programBlock(Request $request, SlicApi $api, string $plc): JsonResponse
    {
        $this->admin($request);
        $input = $request->validate([
            'block' => ['required', 'string', 'max:120'],
            'dark' => ['sometimes', 'boolean'],
        ]);

        $payload = $api->plcLadder(
            $plc,
            (string) $input['block'],
            $request->boolean('dark'),
        );

        // The Programs page already holds the block index; send only the requested block.
        unset($payload['blocks']);

        return response()->json($payload);
    }

    /** Use a stored program version for the PLC; also how a revert is done. */
    public function activateProgram(Request $request, SlicApi $api, string $plc, string $version): RedirectResponse
    {
        $this->admin($request);
        $result = $api->write('POST', '/plcs/'.rawurlencode($plc).'/programs/'.rawurlencode($version).'/activate?'.http_build_query(['by' => $this->by($request)]), [], 'program');
        Audit::record('program_activated', $plc, ['plc' => $plc, 'version' => $version]);

        return $this->backToPrograms($plc, ['activated' => $result]);
    }

    /**
     * TEMPORARY: move all programs, tag list and tag notes for one PLC to a deleted folder.
     * Admins only; requires the signed-in admin's password (locked for 5 min after 5 wrong tries).
     */
    public function deleteAllPrograms(Request $request, SlicApi $api, string $plc): JsonResponse
    {
        $this->admin($request);
        $user = $request->user();
        $throttleKey = 'program-delete-all:'.$user->id;
        if (RateLimiter::tooManyAttempts($throttleKey, 5)) {
            $seconds = RateLimiter::availableIn($throttleKey);
            $minutes = max(1, (int) ceil($seconds / 60));

            return response()->json([
                'message' => "Too many wrong passwords. Try again in {$minutes} ".($minutes === 1 ? 'minute' : 'minutes').'.',
            ], 429);
        }

        $password = (string) $request->input('password', '');
        if ($password === '' || ! Hash::check($password, (string) $user->password)) {
            RateLimiter::hit($throttleKey, 300);

            return response()->json(['message' => 'Wrong password'], 422);
        }

        RateLimiter::clear($throttleKey);
        $result = $api->deleteAllPrograms($plc, (string) $user->username);
        $versions = (int) ($result['versions_moved'] ?? $result['versions'] ?? $result['count'] ?? 0);
        Audit::record('program_delete_all', $plc, ['plc' => $plc, 'versions' => $versions]);

        return response()->json(['ok' => true, 'result' => $result]);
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
        Audit::record('program_downloaded', $plc, ['plc' => $plc, 'version' => $version], $res->successful() ? 'ok' : 'failed');

        return $this->programZip($res);
    }

    /** Starter zip (docs/samples + pack) to upload as this PLC's first program. Not used live. */
    public function downloadProgramTemplate(Request $request, SlicApi $api, string $plc): SymfonyResponse
    {
        $this->admin($request);
        $res = $api->programTemplate($plc);
        Audit::record('program_downloaded', $plc, ['plc' => $plc, 'template' => true], $res->successful() ? 'ok' : 'failed');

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
            $raw = $api->write('GET', '/plcs/'.rawurlencode($plc).'/programs', [], 'program');
        } catch (ValidationException|RuntimeException $e) {
            return ['error' => $e->getMessage()];
        }

        $versions = [];
        foreach (is_array($raw['versions'] ?? null) ? $raw['versions'] : [] as $version) {
            if (is_array($version)) {
                $versions[] = $this->slimProgramVersion($version);
            }
        }

        $blocks = [];
        $reportSummary = null;
        if (! empty($raw['has_program'])) {
            $report = $api->plcImportReport($plc);
            if (is_array($report)) {
                $blocks = $this->slimBlockList($report['blocks'] ?? []);
                $reportSummary = $this->slimReportSummary($report);
            }
        }

        return [
            'plc_id' => $raw['plc_id'] ?? $plc,
            'plc_name' => $raw['plc_name'] ?? null,
            'rig_id' => $raw['rig_id'] ?? null,
            'pack' => $raw['pack'] ?? null,
            'active_id' => $raw['active_id'] ?? null,
            'has_program' => (bool) ($raw['has_program'] ?? false),
            'versions' => $versions,
            'blocks' => $blocks,
            'report_summary' => $reportSummary,
        ];
    }

    /**
     * Keep only lightweight block index fields in page props (no networks, elements, or gates).
     *
     * @return list<array{key: string, name: string, kind: string, layout_source: string, networks: int}>
     */
    private function slimBlockList(mixed $blocks): array
    {
        if (! is_array($blocks)) {
            return [];
        }

        $out = [];
        foreach ($blocks as $block) {
            if (! is_array($block)) {
                continue;
            }
            $key = (string) ($block['key'] ?? $block['name'] ?? '');
            if ($key === '') {
                continue;
            }
            $networks = 0;
            if (isset($block['networks']) && is_numeric($block['networks'])) {
                $networks = (int) $block['networks'];
            } elseif (isset($block['rungs']) && is_numeric($block['rungs'])) {
                $networks = (int) $block['rungs'];
            } elseif (is_array($block['networks'] ?? null)) {
                $networks = count($block['networks']);
            }

            $out[] = [
                'key' => $key,
                'name' => (string) ($block['name'] ?? $key),
                'kind' => (string) ($block['kind'] ?? ''),
                'layout_source' => (string) ($block['layout_source'] ?? ''),
                'networks' => $networks,
            ];
        }

        return $out;
    }

    /**
     * @param  array<string, mixed>  $report
     * @return array<string, mixed>|null
     */
    private function slimReportSummary(array $report): ?array
    {
        $summary = is_array($report['summary'] ?? null) ? $report['summary'] : null;
        if ($summary === null) {
            return null;
        }

        return [
            'blocks' => (int) ($summary['blocks'] ?? 0),
            'ok' => (int) ($summary['ok'] ?? 0),
            'attention' => (int) ($summary['attention'] ?? 0),
            'failed' => (int) ($summary['failed'] ?? 0),
            'rungs' => (int) ($summary['rungs'] ?? 0),
            'status' => isset($report['status']) ? (string) $report['status'] : null,
            'importer_version' => isset($report['importer_version']) ? (string) $report['importer_version'] : null,
        ];
    }

    /**
     * Strip per-block gate_results and any full-program payloads from a version entry
     * before placing it in Inertia props or session flash data.
     *
     * @param  array<string, mixed>  $version
     * @return array<string, mixed>
     */
    private function slimProgramVersion(array $version): array
    {
        $activations = is_array($version['activations'] ?? null)
            ? array_values(array_slice($version['activations'], -5))
            : [];

        $out = [
            'id' => (string) ($version['id'] ?? ''),
            'number' => (int) ($version['number'] ?? 0),
            'source' => (string) ($version['source'] ?? 'upload'),
            'label' => (string) ($version['label'] ?? ''),
            'uploaded_at' => (string) ($version['uploaded_at'] ?? ''),
            'uploaded_by' => (string) ($version['uploaded_by'] ?? ''),
            'file_name' => (string) ($version['file_name'] ?? ''),
            'notes' => (string) ($version['notes'] ?? ''),
            'xml_files' => $this->cappedStringList($version['xml_files'] ?? [], 50),
            'pack_files' => $this->cappedStringList($version['pack_files'] ?? [], 50),
            'project_files' => $this->cappedStringList($version['project_files'] ?? [], 50),
            'size_bytes' => (int) ($version['size_bytes'] ?? 0),
            'changed' => $this->cappedStringList($version['changed'] ?? [], 50),
            'activations' => $activations,
            'active' => (bool) ($version['active'] ?? false),
        ];

        foreach (['vendor', 'format', 'convert_message', 'layout_source', 'importer_version', 'refreshed_at'] as $field) {
            if (isset($version[$field]) && $version[$field] !== null) {
                $out[$field] = (string) $version[$field];
            }
        }
        if (array_key_exists('has_logic_ir', $version)) {
            $out['has_logic_ir'] = (bool) $version['has_logic_ir'];
        }
        if (is_array($version['import_summary'] ?? null)) {
            $out['import_summary'] = $this->slimImportSummary($version['import_summary']);
        }

        return $out;
    }

    /**
     * @param  array<string, mixed>  $summary
     * @return array<string, mixed>
     */
    private function slimImportSummary(array $summary): array
    {
        $unsupported = [];
        if (is_array($summary['unsupported'] ?? null)) {
            foreach (array_slice($summary['unsupported'], 0, 50, true) as $name => $count) {
                $unsupported[(string) $name] = (int) $count;
            }
        }

        $failed = [];
        if (is_array($summary['failed'] ?? null)) {
            foreach (array_slice($summary['failed'], 0, 24) as $item) {
                if (is_array($item) && isset($item['block'])) {
                    $failed[] = [
                        'block' => (string) $item['block'],
                        'checks' => $this->cappedStringList($item['checks'] ?? [], 6),
                    ];
                }
            }
        }

        $warnings = [];
        if (is_array($summary['warnings'] ?? null)) {
            foreach (array_slice($summary['warnings'], 0, 24) as $item) {
                if (is_array($item) && isset($item['block'])) {
                    $warnings[] = [
                        'block' => (string) $item['block'],
                        'warning' => (string) ($item['warning'] ?? ''),
                    ];
                }
            }
        }

        return [
            'blocks' => (int) ($summary['blocks'] ?? 0),
            'exact' => (int) ($summary['exact'] ?? 0),
            'decoded_mc7' => (int) ($summary['decoded_mc7'] ?? 0),
            'approximate' => (int) ($summary['approximate'] ?? 0),
            'unsupported' => $unsupported,
            'changed_blocks' => $this->cappedStringList($summary['changed_blocks'] ?? [], 24),
            'changed_rungs' => $this->cappedStringList($summary['changed_rungs'] ?? [], 24),
            'changed_tags' => $this->cappedStringList($summary['changed_tags'] ?? [], 24),
            'failed' => $failed,
            'warnings' => $warnings,
        ];
    }

    /** @return array<string, mixed>|null */
    private function slimProgramResult(mixed $result): ?array
    {
        if (! is_array($result)) {
            return null;
        }

        $out = [];
        if (is_array($result['version'] ?? null)) {
            $out['version'] = $this->slimProgramVersion($result['version']);
        }
        if (isset($result['skipped'])) {
            $out['skipped'] = $this->cappedStringList($result['skipped'], 25);
        }
        if (array_key_exists('activated', $result)) {
            $out['activated'] = $result['activated'];
        }
        if (is_array($result['detection'] ?? null)) {
            $out['detection'] = [
                'vendor' => (string) ($result['detection']['vendor'] ?? ''),
                'format' => (string) ($result['detection']['format'] ?? ''),
                'label' => (string) ($result['detection']['label'] ?? ''),
                'message' => (string) ($result['detection']['message'] ?? ''),
            ];
        }
        if (isset($result['convert_log']) && is_string($result['convert_log'])) {
            $out['convert_log'] = substr($result['convert_log'], -2000);
        }
        if (isset($result['rig_id']) && is_string($result['rig_id'])) {
            $out['rig_id'] = $result['rig_id'];
        }

        return $out;
    }

    /** @return list<string> */
    private function cappedStringList(mixed $items, int $limit): array
    {
        if (! is_array($items)) {
            return [];
        }

        return array_values(array_map('strval', array_slice($items, 0, $limit)));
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
        Audit::record('ai_settings_changed', $key, ['setting' => $key, 'change' => 'changed']);

        return to_route('admin.edit', ['tab' => 'ai']);
    }

    public function destroyApiKey(Request $request, SlicApi $api, string $key): RedirectResponse
    {
        $this->admin($request);
        $api->write('DELETE', '/settings/api-keys/'.rawurlencode($key));
        Audit::record('ai_settings_changed', $key, ['setting' => $key, 'change' => 'removed']);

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
        try {
            $result = $api->hardReset();
        } catch (Throwable $e) {
            Audit::record('hard_reset', 'slicbot', [], 'failed');
            throw $e;
        }
        Artisan::call('view:clear');
        $api->rigs(fresh: true);
        Audit::record('hard_reset', 'slicbot', [
            'plcs_online' => $result['plcs_online'] ?? null,
            'plcs_total' => $result['plcs_total'] ?? null,
        ], ($result['ok'] ?? false) ? 'ok' : 'failed');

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
        Audit::record('rig_created', $data['rig_id']);

        return to_route('admin.edit', ['tab' => 'rigs']);
    }

    public function updateRig(Request $request, SlicApi $api, string $rig): RedirectResponse
    {
        $this->admin($request);
        $data = $request->validate([
            'rig_id' => ['required', 'string', 'max:64'],
        ]);
        $api->writeRigs('PATCH', '/rigs/'.rawurlencode($rig), $data);
        Audit::record('rig_renamed', $rig, ['old' => $rig, 'new' => $data['rig_id']]);

        return to_route('admin.edit', ['tab' => 'rigs']);
    }

    public function destroyRig(Request $request, SlicApi $api, string $rig): RedirectResponse
    {
        $this->admin($request);
        $api->writeRigs('DELETE', '/rigs/'.rawurlencode($rig));
        Audit::record('rig_removed', $rig);

        return to_route('admin.edit', ['tab' => 'rigs']);
    }

    public function storePlc(Request $request, SlicApi $api): RedirectResponse
    {
        $this->admin($request);
        $data = $this->plc($request);
        $api->writeRigs('POST', '/plcs', $data);
        Audit::record('plc_added', $data['name'], ['rig' => $data['rig_id'], 'name' => $data['name'], 'host' => $data['host']]);

        return to_route('admin.edit', ['tab' => 'rigs']);
    }

    public function updatePlc(Request $request, SlicApi $api, string $plc): RedirectResponse
    {
        $this->admin($request);
        $data = $this->plc($request);
        $api->writeRigs('PATCH', '/plcs/'.rawurlencode($plc), $data);
        // Field names only: notes and OPC URLs can hold free text or credentials.
        Audit::record('plc_edited', $plc, ['rig' => $data['rig_id'], 'name' => $data['name'], 'fields' => array_keys($data)]);

        return to_route('admin.edit', ['tab' => 'rigs']);
    }

    public function destroyPlc(Request $request, SlicApi $api, string $plc): RedirectResponse
    {
        $this->admin($request);
        $api->writeRigs('DELETE', '/plcs/'.rawurlencode($plc));
        Audit::record('plc_removed', $plc);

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
