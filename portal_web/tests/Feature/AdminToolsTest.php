<?php

namespace Tests\Feature;

use App\Models\User;
use App\Services\SlicApi;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Cache;
use Illuminate\Support\Facades\Http;
use Illuminate\Support\Str;
use Inertia\Testing\AssertableInertia as Assert;
use Tests\TestCase;

class AdminToolsTest extends TestCase
{
    use RefreshDatabase;

    protected function setUp(): void
    {
        parent::setUp();

        $this->withoutVite();
        config(['services.slic.url' => 'http://slic.test', 'services.slic.token' => 'test-token']);
        Http::fake(function ($request) {
            if ($request->method() === 'GET' && str_ends_with($request->url(), '/settings/api-keys')) {
                return Http::response(['keys' => [
                    ['name' => 'XAI_API_KEY', 'label' => 'Grok (xAI)', 'help' => '', 'set' => true, 'masked' => 'xai-••••abcd'],
                ]]);
            }
            if (str_ends_with($request->url(), '/download')) {
                return Http::response('PKzip', 200, [
                    'Content-Disposition' => 'attachment; filename="TPC_program_v2_2026-12-11.zip"',
                ]);
            }
            if (str_ends_with($request->url(), '/plcs/identify')) {
                return Http::response([
                    'fields' => ['manufacturer' => 'Siemens', 'serial_number' => 'S C-X4U12345'],
                    'model' => 'grok-test',
                ]);
            }
            if ($request->method() !== 'GET') {
                if ($request->method() === 'POST' && preg_match('#/rigs$#', parse_url($request->url(), PHP_URL_PATH) ?? '') && $request['rig_id'] === 'TAKEN') {
                    return Http::response(['detail' => 'A rig with that name already exists.'], 400);
                }

                return Http::response(['ok' => true]);
            }

            return Http::response([
                'rigs' => [],
                'summary' => ['rigs_online' => 0, 'rigs_total' => 0, 'plcs_online' => 0, 'plcs_total' => 0, 'questions_today' => 0],
            ]);
        });
    }

    public function test_technicians_cannot_open_admin_tools()
    {
        $this->actingAs(User::factory()->create())
            ->get(route('admin.edit'))
            ->assertForbidden();
    }

    public function test_admins_can_open_admin_tools()
    {
        $this->actingAs(User::factory()->create(['role' => 'Admin']))
            ->get(route('admin.edit'))
            ->assertOk()
            ->assertInertia(fn (Assert $page) => $page
                ->component('admin')
                ->where('tab', 'ai')
                ->where('apiKeys.0.masked', 'xai-••••abcd'));
    }

    public function test_the_old_settings_address_redirects()
    {
        $this->actingAs(User::factory()->create(['role' => 'Admin']))
            ->get('/settings/admin')
            ->assertRedirect('/admin');
    }

    public function test_admins_can_save_an_api_key()
    {
        $this->actingAs(User::factory()->create(['role' => 'Admin']))
            ->put(route('admin.api-keys.update', 'XAI_API_KEY'), ['value' => 'xai-test1234567890'])
            ->assertSessionHasNoErrors()
            ->assertRedirect(route('admin.edit', ['tab' => 'ai']));

        Http::assertSent(fn ($request) => $request->method() === 'PUT'
            && str_ends_with($request->url(), '/settings/api-keys/XAI_API_KEY')
            && $request['value'] === 'xai-test1234567890');
    }

    public function test_an_api_key_with_spaces_is_refused_and_not_kept_in_the_session()
    {
        $this->actingAs(User::factory()->create(['role' => 'Admin']))
            ->from(route('admin.edit'))
            ->put(route('admin.api-keys.update', 'XAI_API_KEY'), ['value' => 'xai-bad key value'])
            ->assertSessionHasErrors('value')
            ->assertSessionMissing('_old_input.value');

        Http::assertNotSent(fn ($request) => $request->method() === 'PUT');
    }

    public function test_technicians_cannot_change_api_keys()
    {
        $this->actingAs(User::factory()->create())
            ->put(route('admin.api-keys.update', 'XAI_API_KEY'), ['value' => 'xai-test1234567890'])
            ->assertForbidden();
    }

    public function test_admins_can_add_a_rig()
    {
        $this->actingAs(User::factory()->create(['role' => 'Admin']))
            ->post(route('admin.rigs.store'), [
                'rig_id' => 'PH 99',
            ])
            ->assertSessionHasNoErrors()
            ->assertRedirect(route('admin.edit', ['tab' => 'rigs']));

        Http::assertSent(fn ($request) => $request->method() === 'POST'
            && preg_match('#/rigs$#', parse_url($request->url(), PHP_URL_PATH) ?? '')
            && $request['rig_id'] === 'PH 99'
            && $request->hasHeader('X-Slic-Token', 'test-token'));
    }

    public function test_a_duplicate_rig_name_is_shown_on_the_form()
    {
        $this->actingAs(User::factory()->create(['role' => 'Admin']))
            ->from(route('admin.edit', ['tab' => 'rigs']))
            ->post(route('admin.rigs.store'), [
                'rig_id' => 'TAKEN',
            ])
            ->assertRedirect(route('admin.edit', ['tab' => 'rigs']))
            ->assertSessionHasErrors('form');
    }

    public function test_plc_hardware_details_are_saved()
    {
        $this->actingAs(User::factory()->create(['role' => 'Admin']))
            ->post(route('admin.plcs.store'), [
                'rig_id' => 'PH 01',
                'name' => 'PH 01 · Mud pumps',
                'host' => '203.0.113.9',
                'equipment' => 'Mud pumps',
                'manufacturer' => 'Siemens',
                'model' => 'S7-1500 CPU 1516-3 PN/DP',
                'serial_number' => 'S C-X4U12345',
            ])
            ->assertSessionHasNoErrors()
            ->assertRedirect(route('admin.edit', ['tab' => 'rigs']));

        Http::assertSent(fn ($request) => $request->method() === 'POST'
            && preg_match('#/plcs$#', parse_url($request->url(), PHP_URL_PATH) ?? '')
            && $request['equipment'] === 'Mud pumps'
            && $request['manufacturer'] === 'Siemens'
            && $request['serial_number'] === 'S C-X4U12345'
            && $request['firmware'] === '');
    }

    private const PNG = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==';

    public function test_admins_can_prefill_from_a_screenshot()
    {
        $this->actingAs(User::factory()->create(['role' => 'Admin']))
            ->postJson(route('admin.plcs.identify'), ['image' => self::PNG])
            ->assertOk()
            ->assertJsonPath('fields.manufacturer', 'Siemens')
            ->assertJsonPath('model', 'grok-test');

        Http::assertSent(fn ($request) => str_ends_with($request->url(), '/plcs/identify')
            && $request['mime'] === 'image/png'
            && $request['image_base64'] === self::PNG);
    }

    public function test_images_over_3_mb_are_refused()
    {
        $big = base64_encode(base64_decode(self::PNG).str_repeat("\0", 3 * 1024 * 1024));

        $this->actingAs(User::factory()->create(['role' => 'Admin']))
            ->postJson(route('admin.plcs.identify'), ['image' => $big])
            ->assertJsonValidationErrors('image');

        Http::assertNotSent(fn ($request) => str_ends_with($request->url(), '/plcs/identify'));
    }

    public function test_technicians_cannot_use_screenshot_prefill()
    {
        $this->actingAs(User::factory()->create())
            ->postJson(route('admin.plcs.identify'), ['image' => self::PNG])
            ->assertForbidden();
    }

    public function test_admins_can_remove_a_plc()
    {
        $this->actingAs(User::factory()->create(['role' => 'Admin']))
            ->delete(route('admin.plcs.destroy', 'plc-1'))
            ->assertRedirect(route('admin.edit', ['tab' => 'rigs']));

        Http::assertSent(fn ($request) => $request->method() === 'DELETE'
            && str_ends_with($request->url(), '/plcs/plc-1'));
    }

    public function test_admins_can_upload_a_pdf_in_pieces()
    {
        Cache::put(SlicApi::RIGS_CACHE_KEY, ['rigs' => [['id' => 'ECS LAB', 'plcs' => []]], 'summary' => []]);
        $admin = User::factory()->create(['role' => 'Admin']);
        $id = (string) Str::uuid();
        $first = "%PDF-1.7\nfirst ";
        $second = "second\n%%EOF";

        $this->actingAs($admin)
            ->postJson(route('admin.documents.chunk'), ['upload_id' => $id, 'offset' => 0, 'data' => base64_encode($first)])
            ->assertOk()
            ->assertJson(['received' => strlen($first)]);
        $this->postJson(route('admin.documents.chunk'), ['upload_id' => $id, 'offset' => strlen($first), 'data' => base64_encode($second)])
            ->assertOk();

        $this->post(route('admin.documents.store'), [
            'upload_id' => $id,
            'file_name' => 'Pump manual.pdf',
            'title' => 'Pump manual',
            'rig_id' => 'ECS LAB',
        ])->assertSessionHasNoErrors()
            ->assertRedirect(route('admin.edit', ['tab' => 'rigs']));

        Http::assertSent(fn ($request) => $request->method() === 'POST'
            && str_contains($request->url(), '/knowledge?')
            && str_contains($request->url(), 'rig_id=ECS+LAB')
            && str_contains($request->url(), 'file_name=Pump+manual.pdf')
            && $request->hasHeader('Content-Type', 'application/pdf'));
        $this->assertFileDoesNotExist(storage_path('app/private/kb-uploads/'.$id.'.part'));
    }

    public function test_uploads_must_be_pdfs_and_in_order()
    {
        $admin = User::factory()->create(['role' => 'Admin']);
        $id = (string) Str::uuid();

        $this->actingAs($admin)
            ->postJson(route('admin.documents.chunk'), ['upload_id' => $id, 'offset' => 0, 'data' => base64_encode('not a pdf')])
            ->assertJsonValidationErrors('document');
        $this->postJson(route('admin.documents.chunk'), ['upload_id' => $id, 'offset' => 10, 'data' => base64_encode('more')])
            ->assertJsonValidationErrors('document');
    }

    public function test_technicians_cannot_upload_documents()
    {
        $this->actingAs(User::factory()->create())
            ->postJson(route('admin.documents.chunk'), ['upload_id' => (string) Str::uuid(), 'offset' => 0, 'data' => base64_encode('%PDF')])
            ->assertForbidden();
    }

    public function test_admins_can_hard_reset()
    {
        $this->actingAs(User::factory()->create(['role' => 'Admin']))
            ->postJson(route('admin.hard-reset'))
            ->assertOk();

        Http::assertSent(fn ($request) => $request->method() === 'POST'
            && str_ends_with($request->url(), '/admin/hard-reset'));
    }

    public function test_technicians_cannot_hard_reset()
    {
        $this->actingAs(User::factory()->create())
            ->postJson(route('admin.hard-reset'))
            ->assertForbidden();

        Http::assertNotSent(fn ($request) => str_ends_with($request->url(), '/admin/hard-reset'));
    }

    public function test_admins_can_open_the_system_tab()
    {
        $this->actingAs(User::factory()->create(['role' => 'Admin']))
            ->get(route('admin.edit', ['tab' => 'system']))
            ->assertOk()
            ->assertInertia(fn (Assert $page) => $page->component('admin')->where('tab', 'system'));
    }

    public function test_admins_can_open_the_answer_filter_tab()
    {
        $this->actingAs(User::factory()->create(['role' => 'Admin']))
            ->get(route('admin.edit', ['tab' => 'filter']))
            ->assertOk()
            ->assertInertia(fn (Assert $page) => $page->component('admin')->where('tab', 'filter')->has('answerFilter'));
    }

    public function test_admins_can_test_the_answer_filter()
    {
        $this->actingAs(User::factory()->create(['role' => 'Admin']))
            ->postJson(route('admin.answer-filter.test'), ['text' => 'TP1_CNTRL is off.'])
            ->assertOk();

        Http::assertSent(fn ($request) => str_ends_with($request->url(), '/admin/answer-filter/test')
            && $request['text'] === 'TP1_CNTRL is off.');
    }

    public function test_technicians_cannot_test_the_answer_filter()
    {
        $this->actingAs(User::factory()->create())
            ->postJson(route('admin.answer-filter.test'), ['text' => 'x'])
            ->assertForbidden();
    }

    public function test_admins_can_upload_a_program_in_pieces()
    {
        $admin = User::factory()->create(['role' => 'Admin']);
        $id = (string) Str::uuid();
        $zip = "PK\x03\x04 fake zip body";

        $this->actingAs($admin)
            ->postJson(route('admin.documents.chunk'), ['upload_id' => $id, 'offset' => 0, 'data' => base64_encode($zip), 'kind' => 'program'])
            ->assertOk();

        $this->post(route('admin.programs.store', 'plc-1'), [
            'upload_id' => $id,
            'file_name' => 'TPC export.zip',
            'notes' => 'Network 8 fix',
            'activate' => true,
        ])->assertSessionHasNoErrors()
            ->assertRedirect(route('admin.edit', ['tab' => 'programs', 'plc' => 'plc-1']));

        Http::assertSent(fn ($request) => $request->method() === 'POST'
            && str_contains($request->url(), '/plcs/plc-1/programs?')
            && str_contains($request->url(), 'file_name=TPC+export.zip')
            && str_contains($request->url(), 'activate=1')
            && $request->hasHeader('Content-Type', 'application/octet-stream'));
        $this->assertFileDoesNotExist(storage_path('app/private/kb-uploads/'.$id.'.part'));
    }

    public function test_program_uploads_must_be_zip_rar_xml_or_md()
    {
        $admin = User::factory()->create(['role' => 'Admin']);
        $id = (string) Str::uuid();

        $this->actingAs($admin)
            ->postJson(route('admin.documents.chunk'), ['upload_id' => $id, 'offset' => 0, 'data' => base64_encode('x'), 'kind' => 'program'])
            ->assertOk();
        $this->post(route('admin.programs.store', 'plc-1'), ['upload_id' => $id, 'file_name' => 'program.exe'])
            ->assertSessionHasErrors('file_name');
    }

    public function test_admins_can_list_switch_and_download_a_plcs_program_versions()
    {
        $admin = User::factory()->create(['role' => 'Admin']);

        $this->actingAs($admin)
            ->get(route('admin.edit', ['tab' => 'programs']))
            ->assertOk()
            ->assertInertia(fn (Assert $page) => $page
                ->where('programRig', null)
                ->where('programPlc', null)
                ->where('programs', null));

        $this->get(route('admin.edit', ['tab' => 'programs', 'rig' => 'PH 01', 'plc' => 'plc-1']))
            ->assertOk()
            ->assertInertia(fn (Assert $page) => $page
                ->where('programRig', 'PH 01')
                ->where('programPlc', 'plc-1')
                ->has('programs'));
        Http::assertSent(fn ($request) => $request->method() === 'GET'
            && str_ends_with($request->url(), '/plcs/plc-1/programs'));

        $this->post(route('admin.programs.activate', ['plc-1', '20261211-094500-abc123']).'?rig=PH%2001')
            ->assertRedirect(route('admin.edit', ['tab' => 'programs', 'plc' => 'plc-1', 'rig' => 'PH 01']));
        Http::assertSent(fn ($request) => $request->method() === 'POST'
            && str_contains($request->url(), '/plcs/plc-1/programs/20261211-094500-abc123/activate?by='));

        $this->get(route('admin.programs.template', 'plc-1'))
            ->assertOk()
            ->assertHeader('Content-Type', 'application/zip');
        Http::assertSent(fn ($request) => str_ends_with($request->url(), '/plcs/plc-1/programs/template/download'));

        $this->get(route('admin.programs.download', ['plc-1', '20261211-094500-abc123']))
            ->assertOk()
            ->assertHeader('Content-Type', 'application/zip')
            ->assertHeader('Content-Disposition', 'attachment; filename="TPC_program_v2_2026-12-11.zip"');
        Http::assertSent(fn ($request) => str_ends_with($request->url(), '/plcs/plc-1/programs/20261211-094500-abc123/download'));
    }

    public function test_technicians_cannot_manage_programs()
    {
        $tech = User::factory()->create();

        $this->actingAs($tech)
            ->post(route('admin.programs.store', 'plc-1'), ['upload_id' => (string) Str::uuid(), 'file_name' => 'a.zip'])
            ->assertForbidden();
        $this->post(route('admin.programs.activate', ['plc-1', '20261211-094500-abc123']))->assertForbidden();
        $this->get(route('admin.programs.template', 'plc-1'))->assertForbidden();
        $this->get(route('admin.programs.download', ['plc-1', '20261211-094500-abc123']))->assertForbidden();
    }

    public function test_admins_can_remove_a_document()
    {
        $this->actingAs(User::factory()->create(['role' => 'Admin']))
            ->delete(route('admin.documents.destroy', 'doc-1'))
            ->assertRedirect(route('admin.edit', ['tab' => 'rigs']));

        Http::assertSent(fn ($request) => $request->method() === 'DELETE'
            && str_ends_with($request->url(), '/knowledge/doc-1'));
    }

    public function test_programs_page_strips_gate_results_and_sends_only_compact_block_index()
    {
        Http::swap(new \Illuminate\Http\Client\Factory);
        Http::fake([
            'http://slic.test/rigs*' => Http::response([
                'rigs' => [],
                'summary' => ['rigs_online' => 0, 'rigs_total' => 0, 'plcs_online' => 0, 'plcs_total' => 0, 'questions_today' => 0],
            ]),
            'http://slic.test/plcs/plc-big/programs' => Http::response([
                'plc_id' => 'plc-big',
                'plc_name' => 'MAIN',
                'rig_id' => 'Akita 28',
                'pack' => 'TPC',
                'active_id' => 'v1',
                'has_program' => true,
                'versions' => [[
                    'id' => 'v1',
                    'number' => 1,
                    'source' => 'upload',
                    'label' => 'Upload: Akita.zip',
                    'uploaded_at' => '2026-12-16T11:00:00',
                    'uploaded_by' => 'admin',
                    'file_name' => 'Akita.zip',
                    'notes' => '',
                    'xml_files' => [],
                    'pack_files' => [],
                    'project_files' => ['Akita.zip'],
                    'size_bytes' => 1024,
                    'changed' => ['Akita.zip'],
                    'activations' => [],
                    'active' => true,
                    'vendor' => 'step7',
                    'format' => 'step7_project',
                    'has_logic_ir' => true,
                    'gate_results' => array_fill(0, 200, ['block' => 'FB1', 'gates' => [['id' => 1, 'detail' => str_repeat('x', 500)]]]),
                    'import_summary' => [
                        'blocks' => 150,
                        'exact' => 100,
                        'decoded_mc7' => 40,
                        'approximate' => 10,
                        'changed_rungs' => array_map(fn ($i) => "FB1 rung $i", range(1, 80)),
                    ],
                ]],
            ]),
            'http://slic.test/plcs/plc-big/import-report' => Http::response([
                'status' => 'ok',
                'importer_version' => '14',
                'summary' => ['blocks' => 2, 'ok' => 2, 'attention' => 0, 'failed' => 0, 'rungs' => 19],
                'blocks' => [
                    ['key' => 'OB1', 'name' => 'OB1', 'kind' => 'STL', 'layout_source' => 'decoded_mc7', 'rungs' => 12, 'networks' => [['elements' => ['should_not_leak']]]],
                    ['key' => 'DB1', 'name' => 'DB1', 'kind' => 'DB', 'layout_source' => 'exact', 'rungs' => 7],
                ],
            ]),
        ]);

        $admin = User::factory()->create(['role' => 'Admin']);

        $this->actingAs($admin)
            ->get(route('admin.edit', ['tab' => 'programs', 'rig' => 'Akita 28', 'plc' => 'plc-big']))
            ->assertOk()
            ->assertInertia(fn (Assert $page) => $page
                ->component('admin')
                ->where('programs.blocks.0', [
                    'key' => 'OB1',
                    'name' => 'OB1',
                    'kind' => 'STL',
                    'layout_source' => 'decoded_mc7',
                    'networks' => 12,
                ])
                ->where('programs.blocks.1.networks', 7)
                ->where('programs.report_summary.blocks', 2)
                ->missing('programs.versions.0.gate_results')
                ->where('programs.versions.0.import_summary.decoded_mc7', 40)
                ->has('programs.versions.0.import_summary.changed_rungs', 24));
    }

    public function test_admins_can_fetch_a_single_program_block_on_demand()
    {
        Http::swap(new \Illuminate\Http\Client\Factory);
        Http::fake([
            'http://slic.test/plcs/plc-big/ladder*' => Http::response([
                'plc_id' => 'plc-big',
                'block' => 'OB1',
                'view' => 'readable',
                'layout_source' => 'decoded_mc7',
                'warning' => '',
                'html' => '<div>OB1 rung 1</div>',
                'height' => 320,
                'blocks' => [['id' => 'OB1', 'label' => 'OB1']],
            ]),
        ]);

        $admin = User::factory()->create(['role' => 'Admin']);
        $tech = User::factory()->create();

        $this->actingAs($tech)
            ->getJson(route('admin.programs.block', ['plc' => 'plc-big', 'block' => 'OB1']))
            ->assertForbidden();

        $this->actingAs($admin)
            ->getJson(route('admin.programs.block', ['plc' => 'plc-big', 'block' => 'OB1']))
            ->assertOk()
            ->assertJsonPath('block', 'OB1')
            ->assertJsonPath('html', '<div>OB1 rung 1</div>')
            ->assertJsonMissingPath('blocks');
    }

    public function test_inertia_devtools_is_off_by_default()
    {
        $this->assertFalse(config('inertia.devtools.enabled'));
        $this->assertFalse(\Inertia\DevTools\DevTools::enabled());
    }
}
