<?php

namespace Tests\Feature;

use App\Models\AuditLog;
use App\Models\User;
use App\Services\Audit;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Artisan;
use Illuminate\Support\Facades\Http;
use Illuminate\Support\Str;
use LogicException;
use Tests\TestCase;

class AuditLogTest extends TestCase
{
    use RefreshDatabase;

    /** Field names that must never show up in an Activity log row's details. */
    private const FORBIDDEN_DETAIL_KEYS = [
        'password', 'password_confirmation', 'current_password', 'password_hash', 'legacy_password_hash',
        'access_code', 'signup_access_code', 'api_key', 'value', 'token', 'remember_token',
        'two_factor_secret', 'two_factor_recovery_codes', 'secret', 'image', 'image_base64',
        'question', 'answer', 'title', 'notes', 'payload',
    ];

    protected function setUp(): void
    {
        parent::setUp();

        config(['services.slic.url' => 'http://slic.test', 'services.slic.token' => 'test-token']);
        Http::fake(fn () => Http::response(['ok' => true, 'version' => ['id' => 'v7'], 'plcs_online' => 1, 'plcs_total' => 1]));
    }

    private function admin(): User
    {
        return User::factory()->create(['role' => 'Admin', 'username' => 'boss']);
    }

    /** Every recorded row, as stored JSON, checked for forbidden keys at any depth. */
    private function assertNoSecretsStored(string ...$secretValues): void
    {
        foreach (AuditLog::all() as $row) {
            $this->assertNoForbiddenKeys($row->details ?? [], "row {$row->id} ({$row->action})");
            $raw = json_encode($row->getAttributes());
            foreach ($secretValues as $secret) {
                $this->assertStringNotContainsString($secret, (string) $raw, "secret value stored in {$row->action}");
            }
        }
    }

    /** @param  array<array-key, mixed>  $details */
    private function assertNoForbiddenKeys(array $details, string $where): void
    {
        foreach ($details as $key => $value) {
            if (is_string($key)) {
                $this->assertNotContains(strtolower($key), self::FORBIDDEN_DETAIL_KEYS, "Forbidden field '{$key}' in {$where}");
            }
            if (is_array($value)) {
                $this->assertNoForbiddenKeys($value, $where);
            }
        }
    }

    public function test_sign_in_and_sign_out_are_recorded()
    {
        $user = User::factory()->create(['username' => 'alex.tech']);

        $this->post(route('login.store'), ['username' => 'alex.tech', 'password' => 'password']);
        $this->assertAuthenticatedAs($user);
        $this->post(route('logout'));

        $login = AuditLog::where('action', 'login')->sole();
        $this->assertSame($user->id, $login->user_id);
        $this->assertSame('alex.tech', $login->username);
        $this->assertSame('Technician', $login->role);
        $this->assertSame('127.0.0.1', $login->ip_address);
        $this->assertSame('ok', $login->result);
        $this->assertSame(1, AuditLog::where('action', 'logout')->where('user_id', $user->id)->count());
    }

    public function test_failed_sign_in_logs_the_typed_name_but_never_the_password()
    {
        User::factory()->create(['username' => 'alex.tech']);

        $this->post(route('login.store'), ['username' => 'alex.tech', 'password' => 'Hunter2-wrong!']);
        $this->post(route('login.store'), ['username' => 'nobody.here', 'password' => 'Hunter3-wrong!']);
        $this->assertGuest();

        $rows = AuditLog::where('action', 'login_failed')->orderBy('id')->get();
        $this->assertCount(2, $rows);
        $this->assertSame(['alex.tech', 'nobody.here'], $rows->pluck('username')->all());
        $this->assertSame(['failed', 'failed'], $rows->pluck('result')->all());
        $this->assertNoSecretsStored('Hunter2-wrong!', 'Hunter3-wrong!');
    }

    public function test_program_upload_records_file_name_size_and_plc()
    {
        $admin = $this->admin();
        $id = (string) Str::uuid();
        $zip = "PK\x03\x04 fake zip body";

        $this->actingAs($admin)
            ->postJson(route('admin.documents.chunk'), ['upload_id' => $id, 'offset' => 0, 'data' => base64_encode($zip), 'kind' => 'program'])
            ->assertOk();
        $this->post(route('admin.programs.store', 'plc-1'), [
            'upload_id' => $id,
            'file_name' => 'TPC export.zip',
            'notes' => 'secret field notes',
            'activate' => true,
        ])->assertSessionHasNoErrors();

        $row = AuditLog::where('action', 'program_uploaded')->sole();
        $this->assertSame('boss', $row->username);
        $this->assertSame('Admin', $row->role);
        $this->assertSame('plc-1', $row->target);
        $this->assertSame('ok', $row->result);
        $this->assertSame('TPC export.zip', $row->details['file_name']);
        $this->assertSame(strlen($zip), $row->details['size']);
        $this->assertSame('plc-1', $row->details['plc']);
        $this->assertNoSecretsStored('secret field notes');
    }

    public function test_role_change_command_records_the_windows_user()
    {
        $user = User::factory()->create(['username' => 'sam', 'role' => 'Technician']);
        putenv('USERNAME=RigPC-Operator');

        $this->artisan('slic:user-role', ['username' => 'sam', 'role' => 'admin'])->assertSuccessful();

        $this->assertSame('Admin', $user->fresh()->role);
        $row = AuditLog::where('action', 'user_role_changed')->sole();
        $this->assertNull($row->user_id);
        $this->assertSame('RigPC-Operator', $row->username);
        $this->assertSame('Windows', $row->role);
        $this->assertSame('sam', $row->target);
        $this->assertSame(['via' => 'artisan', 'user_id' => $user->id, 'old' => 'Technician', 'new' => 'Admin'], $row->details);
    }

    public function test_password_command_records_without_the_password()
    {
        User::factory()->create(['username' => 'sam']);
        putenv('USERNAME=RigPC-Operator');

        $this->artisan('slic:user-password', ['username' => 'sam'])
            ->expectsQuestion('New password', 'N3w-Secret-Pass!')
            ->expectsQuestion('Type it again', 'N3w-Secret-Pass!')
            ->assertSuccessful();

        $row = AuditLog::where('action', 'user_password_changed')->sole();
        $this->assertSame('RigPC-Operator', $row->username);
        $this->assertNoSecretsStored('N3w-Secret-Pass!');
    }

    public function test_settings_changes_store_only_the_setting_name()
    {
        $admin = $this->admin();

        $this->actingAs($admin)
            ->put(route('admin.api-keys.update', 'XAI_API_KEY'), ['value' => 'xai-SUPERSECRET-123456'])
            ->assertSessionHasNoErrors();
        $this->putJson('/admin/signup-access-code', ['access_code' => 'crew-code-77'])->assertOk();
        $this->putJson('/admin/signup-access-code', ['access_code' => ''])->assertOk();

        $ai = AuditLog::where('action', 'ai_settings_changed')->sole();
        $this->assertSame(['setting' => 'XAI_API_KEY', 'change' => 'changed'], $ai->details);
        $this->assertSame(1, AuditLog::where('action', 'signup_code_changed')->count());
        $this->assertSame(1, AuditLog::where('action', 'signup_closed')->count());
        $this->assertNoSecretsStored('xai-SUPERSECRET-123456', 'crew-code-77');
    }

    public function test_the_service_drops_secret_fields_at_any_depth()
    {
        $this->actingAs($this->admin());

        $row = Audit::record('test_action', 'x', [
            'setting' => 'model',
            'old' => 'grok-3',
            'new' => 'grok-4',
            'password' => 'p',
            'API_KEY' => 'k',
            'access_code' => 'c',
            'image_base64' => 'iVBOR',
            'question' => 'why is pump 1 off',
            'nested' => ['token' => 't', 'two_factor_secret' => 's', 'ok' => 1],
        ]);

        $this->assertSame([
            'setting' => 'model',
            'old' => 'grok-3',
            'new' => 'grok-4',
            'nested' => ['ok' => 1],
        ], $row->details);
        $this->assertNoSecretsStored('why is pump 1 off', 'iVBOR');

        foreach (self::FORBIDDEN_DETAIL_KEYS as $key) {
            $this->assertTrue(Audit::isSecretKey($key), "Audit would store '{$key}'");
        }
    }

    public function test_rows_cannot_be_changed_or_deleted_in_the_app()
    {
        $this->actingAs($this->admin());
        $row = Audit::record('rig_created', 'PH 01');

        try {
            $row->update(['result' => 'failed']);
            $this->fail('An update went through.');
        } catch (LogicException) {
        }
        try {
            $row->delete();
            $this->fail('A delete went through.');
        } catch (LogicException) {
        }
        $this->assertSame('ok', $row->fresh()->result);
    }

    public function test_prune_command_is_the_only_way_rows_go()
    {
        $this->actingAs($this->admin());
        Audit::record('rig_created', 'old one');
        AuditLog::query()->toBase()->update(['at' => now('UTC')->subDays(400)]);
        Audit::record('rig_created', 'new one');

        Artisan::call('slic:audit-prune', ['--days' => 365]);

        $this->assertSame(['new one', 'audit_logs'], AuditLog::orderBy('id')->pluck('target')->all());
    }

    public function test_only_admins_can_see_or_download_the_activity_log()
    {
        $tech = User::factory()->create();

        $this->actingAs($tech)->getJson(route('admin.activity-log.index'))->assertForbidden();
        $this->actingAs($tech)->get(route('admin.activity-log.csv'))->assertForbidden();
        auth()->logout();
        $this->getJson(route('admin.activity-log.index'))->assertUnauthorized();

        $this->actingAs($this->admin())->getJson(route('admin.activity-log.index'))
            ->assertOk()
            ->assertJsonStructure(['data', 'current_page', 'last_page', 'total', 'users', 'actions', 'timezone']);
    }

    public function test_list_filters_by_user_action_date_and_search()
    {
        $admin = $this->admin();
        $this->actingAs($admin);
        Audit::record('rig_created', 'PH 01');
        Audit::record('plc_added', 'Mud pump PLC');
        Audit::write('login', user: User::factory()->create(['username' => 'other']));

        $this->getJson(route('admin.activity-log.index', ['user' => 'boss']))->assertJsonPath('total', 2);
        $this->getJson(route('admin.activity-log.index', ['action' => 'plc_added']))
            ->assertJsonPath('total', 1)
            ->assertJsonPath('data.0.target', 'Mud pump PLC');
        $this->getJson(route('admin.activity-log.index', ['search' => 'mud']))->assertJsonPath('total', 1);
        $this->getJson(route('admin.activity-log.index', ['from' => '2001-01-01', 'to' => '2001-01-02']))->assertJsonPath('total', 0);
    }

    public function test_csv_export_contains_only_the_filtered_rows()
    {
        $this->actingAs($this->admin());
        Audit::record('rig_created', 'PH 01');
        Audit::record('plc_added', '=HYPERLINK("x")');
        Audit::record('rig_removed', 'PH 02');

        $res = $this->get(route('admin.activity-log.csv', ['action' => 'plc_added']));
        $res->assertOk();
        $this->assertStringContainsString('text/csv', (string) $res->headers->get('Content-Type'));
        $this->assertStringContainsString('attachment', (string) $res->headers->get('Content-Disposition'));

        $lines = array_values(array_filter(explode("\n", str_replace("\r", '', ltrim($res->streamedContent(), "\xEF\xBB\xBF")))));
        $this->assertSame('Time,User,Role,Action,Target,Result,IP,Details', $lines[0]);
        $this->assertCount(2, $lines);
        $this->assertStringContainsString('plc_added', $lines[1]);
        $this->assertStringContainsString("'=HYPERLINK", $lines[1]);
        $this->assertStringNotContainsString('rig_created', implode("\n", $lines));
    }
}
