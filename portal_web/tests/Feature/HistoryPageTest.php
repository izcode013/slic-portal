<?php

namespace Tests\Feature;

use App\Models\AuditLog;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Http;
use Inertia\Testing\AssertableInertia as Assert;
use Tests\TestCase;

class HistoryPageTest extends TestCase
{
    use RefreshDatabase;

    private const URL = '/rigs/PH%2001/plcs/plc-1/tag-history';

    private const FROM = 1_766_000_000_000;

    private const TO = 1_766_003_600_000;

    protected function setUp(): void
    {
        parent::setUp();
        $this->withoutVite();
        config(['services.slic.url' => 'http://slic.test', 'services.slic.token' => 'test-token']);
        $rig = [
            'id' => 'PH 01', 'name' => 'PH 01', 'site' => 'North pit', 'status' => 'Online',
            'plc_online' => 1, 'plc_total' => 1,
            'plcs' => [[
                'id' => 'plc-1', 'rig_id' => 'PH 01', 'name' => 'Main PLC', 'host' => '10.0.0.5',
                'opc_url' => '', 'notes' => '', 'online' => true, 'latency_ms' => 3, 'checked_at' => null,
                'uptime_label' => '2 d', 'uptime_seconds' => 172800,
            ]],
        ];
        $summary = ['rigs_online' => 1, 'rigs_total' => 1, 'plcs_online' => 1, 'plcs_total' => 1, 'questions_today' => 0];
        Http::fake([
            'slic.test/rigs*' => Http::response(['rigs' => [$rig], 'summary' => $summary, 'checked_at' => now()->toIso8601String()]),
            'slic.test/plcs/*' => Http::response(['ok' => true]),
        ]);
    }

    public function test_guests_and_drillers_cannot_open_the_page(): void
    {
        $this->get(self::URL)->assertRedirect(route('login'));

        $this->actingAs(User::factory()->create(['role' => 'Driller']));
        $this->get(self::URL)->assertRedirect(route('login'));
    }

    public function test_page_renders_with_a_valid_address_and_calls_nothing_yet(): void
    {
        $this->actingAs(User::factory()->create(['role' => 'Technician']));
        $query = http_build_query(['tags' => 'M439.5,DB30.DBD4', 'from' => self::FROM, 'to' => self::TO, 'step' => '60', 'view' => 'graph']);

        $this->get(self::URL.'?'.$query)
            ->assertOk()
            ->assertInertia(fn (Assert $page) => $page
                ->component('rigs/history')
                ->where('plcId', 'plc-1')
                ->where('rig.id', 'PH 01'));

        Http::assertNotSent(fn ($req) => str_contains($req->url(), '/history'));
        $this->assertSame(0, AuditLog::count());
    }

    public function test_unknown_or_invalid_query_params_are_dropped_by_redirect(): void
    {
        $this->actingAs(User::factory()->create(['role' => 'Technician']));
        $query = http_build_query([
            'tags' => 'M439.5,bad;tag,M439.5,DB30.DBD4',
            'from' => 'yesterday',
            'to' => self::TO,
            'range' => '6h',
            'step' => '7',
            'view' => 'chart',
            'evil' => '<script>',
        ]);

        $res = $this->get(self::URL.'?'.$query);

        $res->assertRedirect();
        $target = (string) $res->headers->get('Location');
        parse_str((string) parse_url($target, PHP_URL_QUERY), $kept);
        $this->assertSame(['tags' => 'M439.5,DB30.DBD4', 'range' => '6h'], $kept);
        $this->get($target)->assertOk();
    }

    public function test_more_than_twelve_tags_or_a_too_long_range_are_cut(): void
    {
        $this->actingAs(User::factory()->create(['role' => 'Technician']));
        $tags = implode(',', array_map(fn ($i) => "M$i.0", range(1, 14)));
        $res = $this->get(self::URL.'?'.http_build_query(['tags' => $tags, 'from' => self::FROM, 'to' => self::FROM + 32 * 86_400_000]));

        parse_str((string) parse_url((string) $res->headers->get('Location'), PHP_URL_QUERY), $kept);
        $this->assertCount(12, explode(',', $kept['tags']));
        $this->assertArrayNotHasKey('from', $kept);
    }

    public function test_unknown_plc_is_404(): void
    {
        $this->actingAs(User::factory()->create(['role' => 'Technician']));

        $this->get('/rigs/PH%2001/plcs/other/tag-history')->assertNotFound();
    }

    public function test_csv_export_is_recorded_without_values(): void
    {
        $user = User::factory()->create(['role' => 'Technician']);

        $this->actingAs($user)
            ->postJson('/rigs/PH%2001/plcs/plc-1/history/exported', [
                'tags' => 'M439.5,DB30.DBD4', 'from_ms' => self::FROM, 'to_ms' => self::TO, 'step' => 'auto',
            ])
            ->assertOk();

        $log = AuditLog::where('action', 'history_export')->sole();
        $this->assertSame($user->id, $log->user_id);
        $this->assertSame('plc-1', $log->target);
        $this->assertSame(2, $log->details['tag_count']);
        $this->assertSame('auto', $log->details['step']);

        $this->postJson('/rigs/PH%2001/plcs/plc-1/history/exported', [
            'tags' => 'M439.5', 'from_ms' => self::FROM, 'to_ms' => self::TO, 'values' => [[1, 0]],
        ])->assertJsonValidationErrors('params');
        $this->assertSame(1, AuditLog::where('action', 'history_export')->count());
    }

    public function test_graph_print_is_recorded_without_values(): void
    {
        $user = User::factory()->create(['role' => 'Technician']);

        $this->actingAs($user)
            ->postJson('/rigs/PH%2001/plcs/plc-1/history/printed', [
                'tags' => 'M439.5,DB30.DBD4,M1.0', 'from_ms' => self::FROM, 'to_ms' => self::TO, 'step' => '60',
            ])
            ->assertOk();

        $log = AuditLog::where('action', 'history_print')->sole();
        $this->assertSame($user->id, $log->user_id);
        $this->assertSame('plc-1', $log->target);
        $this->assertSame(3, $log->details['tag_count']);
        $this->assertSame(self::FROM, $log->details['from_ms']);
        $this->assertSame(self::TO, $log->details['to_ms']);
        $this->assertSame('60', $log->details['step']);
        $this->assertSame(['plc', 'tag_count', 'from_ms', 'to_ms', 'step'], array_keys($log->details));

        $this->postJson('/rigs/PH%2001/plcs/plc-1/history/printed', [
            'tags' => 'M439.5', 'from_ms' => self::FROM, 'to_ms' => self::TO, 'image' => 'data:image/png;base64,AAAA',
        ])->assertJsonValidationErrors('params');
        $this->postJson('/rigs/PH%2001/plcs/other/history/printed', [
            'tags' => 'M439.5', 'from_ms' => self::FROM, 'to_ms' => self::TO,
        ])->assertNotFound();
        $this->assertSame(1, AuditLog::where('action', 'history_print')->count());
    }
}
