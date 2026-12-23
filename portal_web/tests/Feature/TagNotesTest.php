<?php

namespace Tests\Feature;

use App\Models\AuditLog;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Http\Client\Request;
use Illuminate\Support\Facades\Http;
use Tests\TestCase;

class TagNotesTest extends TestCase
{
    use RefreshDatabase;

    private const URL = '/rigs/PH%2001/plcs/plc-1/tag-notes';

    private array $rig = [
        'id' => 'PH 01',
        'name' => 'PH 01',
        'site' => 'North pit',
        'status' => 'Online',
        'plc_online' => 1,
        'plc_total' => 1,
        'plcs' => [[
            'id' => 'plc-1',
            'rig_id' => 'PH 01',
            'name' => 'Main PLC',
            'host' => '10.0.0.5',
            'opc_url' => 'opc.tcp://10.0.0.5:4840',
            'notes' => '',
            'online' => true,
            'latency_ms' => 3,
            'checked_at' => null,
            'uptime_label' => '2 d',
            'uptime_seconds' => 172800,
        ]],
    ];

    private array $notes = [
        'notes' => [
            'M439.5' => ['note' => 'Drawworks brake released', 'units' => '', 'updated_by' => 'boss', 'updated_at' => '2026-12-01T10:00:00Z'],
        ],
    ];

    protected function setUp(): void
    {
        parent::setUp();

        $this->withoutVite();
        config(['services.slic.url' => 'http://slic.test', 'services.slic.token' => 'test-token']);
    }

    private function fakeApi(array $putResponse = ['ok' => true], int $putStatus = 200): void
    {
        $summary = ['rigs_online' => 1, 'rigs_total' => 1, 'plcs_online' => 1, 'plcs_total' => 1, 'questions_today' => 0];
        Http::fake(function (Request $req) use ($summary, $putResponse, $putStatus) {
            $url = $req->url();
            if (str_contains($url, '/rigs')) {
                return Http::response(['rigs' => [$this->rig], 'summary' => $summary, 'checked_at' => now()->toIso8601String()]);
            }
            if (str_contains($url, '/plcs/plc-1/tag-notes')) {
                return $req->method() === 'PUT'
                    ? Http::response($putResponse, $putStatus)
                    : Http::response($this->notes);
            }

            return Http::response([], 404);
        });
    }

    private function admin(): User
    {
        return User::factory()->create(['role' => 'Admin', 'username' => 'boss']);
    }

    public function test_guests_cannot_read_or_change_notes(): void
    {
        $this->getJson(self::URL)->assertUnauthorized();
        $this->putJson(self::URL, ['address' => 'M439.5', 'note' => 'x'])->assertUnauthorized();
    }

    public function test_every_signed_in_user_can_read_notes(): void
    {
        $this->fakeApi();
        $this->actingAs(User::factory()->create(['role' => 'Technician']));

        $res = $this->getJson(self::URL)->assertOk();

        $this->assertSame('Drawworks brake released', $res->json('notes')['M439.5']['note']);
    }

    public function test_unknown_rig_or_plc_is_404(): void
    {
        $this->fakeApi();
        $this->actingAs($this->admin());

        $this->getJson('/rigs/NOPE/plcs/plc-1/tag-notes')->assertNotFound();
        $this->putJson('/rigs/PH%2001/plcs/other/tag-notes', ['address' => 'M1.0', 'note' => 'x'])->assertNotFound();
    }

    public function test_only_admins_can_change_notes(): void
    {
        $this->fakeApi();
        $this->actingAs(User::factory()->create(['role' => 'Technician']));

        $this->putJson(self::URL, ['address' => 'M439.5', 'note' => 'Changed'])->assertForbidden();

        Http::assertNotSent(fn (Request $req) => $req->method() === 'PUT');
        $this->assertSame(0, AuditLog::where('action', 'tag_note_changed')->count());
    }

    public function test_save_sends_the_signed_in_username_and_records_old_and_new_text(): void
    {
        $this->fakeApi();
        $this->actingAs($this->admin());

        $this->putJson(self::URL, [
            'address' => 'M439.5',
            'note' => '  Brake released by the driller  ',
            'units' => 'bar',
            'user' => 'someone-else',
        ])->assertOk();

        Http::assertSent(fn (Request $req) => $req->method() === 'PUT'
            && $req->data() === ['address' => 'M439.5', 'note' => 'Brake released by the driller', 'units' => 'bar', 'user' => 'boss']);

        $log = AuditLog::where('action', 'tag_note_changed')->sole();
        $this->assertSame('boss', $log->username);
        $this->assertSame('plc-1', $log->target);
        $this->assertSame('ok', $log->result);
        $this->assertSame('M439.5', $log->details['address']);
        $this->assertSame('saved', $log->details['change']);
        $this->assertSame('Drawworks brake released', $log->details['old_note']);
        $this->assertSame('Brake released by the driller', $log->details['new_note']);
        $this->assertSame('', $log->details['old_units']);
        $this->assertSame('bar', $log->details['new_units']);
    }

    public function test_empty_note_and_units_is_recorded_as_a_delete(): void
    {
        $this->fakeApi();
        $this->actingAs($this->admin());

        $this->putJson(self::URL, ['address' => 'M439.5', 'note' => '', 'units' => ''])->assertOk();

        Http::assertSent(fn (Request $req) => $req->method() === 'PUT' && $req['note'] === '' && $req['units'] === '');
        $log = AuditLog::where('action', 'tag_note_changed')->sole();
        $this->assertSame('deleted', $log->details['change']);
        $this->assertSame('Drawworks brake released', $log->details['old_note']);
    }

    public function test_validation_limits(): void
    {
        $this->fakeApi();
        $this->actingAs($this->admin());

        $this->putJson(self::URL, ['note' => 'x'])->assertUnprocessable()->assertJsonValidationErrors('address');
        $this->putJson(self::URL, ['address' => 'M1.0', 'note' => str_repeat('a', 301)])->assertJsonValidationErrors('note');
        $this->putJson(self::URL, ['address' => 'M1.0', 'units' => str_repeat('u', 17)])->assertJsonValidationErrors('units');
        $this->putJson(self::URL, ['address' => "M1\x00.0", 'note' => 'x'])->assertJsonValidationErrors('address');
        $this->putJson(self::URL, ['address' => 'M1.0', 'note' => "bad\x07bell"])->assertJsonValidationErrors('note');
        $this->putJson(self::URL, ['address' => 'M1.0', 'note' => str_repeat('a', 300), 'units' => str_repeat('u', 16)])->assertOk();
        $this->putJson(self::URL, ['address' => 'M1.0', 'note' => "two\nlines"])->assertOk();

        $this->assertSame(2, Http::recorded(fn (Request $req) => $req->method() === 'PUT')->count());
    }

    public function test_api_400_detail_is_shown_as_is_and_recorded_as_failed(): void
    {
        $this->fakeApi(['detail' => 'That address is not in the program.'], 400);
        $this->actingAs($this->admin());

        $this->putJson(self::URL, ['address' => 'X9.9', 'note' => 'x'])
            ->assertUnprocessable()
            ->assertJsonPath('message', 'That address is not in the program.');

        $this->assertSame('failed', AuditLog::where('action', 'tag_note_changed')->sole()->result);
    }
}
