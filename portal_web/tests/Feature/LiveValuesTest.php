<?php

namespace Tests\Feature;

use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Http\Client\ConnectionException;
use Illuminate\Support\Facades\Http;
use Tests\TestCase;

class LiveValuesTest extends TestCase
{
    use RefreshDatabase;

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

    protected function setUp(): void
    {
        parent::setUp();

        $this->withoutVite();
        config(['services.slic.url' => 'http://slic.test', 'services.slic.token' => 'test-token']);
    }

    private function fakeRigsAndLive(array $liveResponse, int $status = 200): void
    {
        $summary = ['rigs_online' => 1, 'rigs_total' => 1, 'plcs_online' => 1, 'plcs_total' => 1, 'questions_today' => 0];
        Http::fake([
            'slic.test/rigs*' => Http::response(['rigs' => [$this->rig], 'summary' => $summary, 'checked_at' => now()->toIso8601String()]),
            'slic.test/plcs/plc-1/live-values*' => Http::response($liveResponse, $status),
        ]);
    }

    public function test_guests_cannot_call_live_values(): void
    {
        $this->getJson('/rigs/PH%2001/plcs/plc-1/live-values')
            ->assertUnauthorized();
    }

    public function test_drillers_are_rejected_from_live_values(): void
    {
        $this->actingAs(User::factory()->create(['role' => 'Driller']));

        $this->get('/rigs/PH%2001/plcs/plc-1/live-values')
            ->assertRedirect(route('login'));
        $this->assertGuest();
    }

    public function test_returns_404_for_unknown_rig_or_plc(): void
    {
        $this->fakeRigsAndLive([]);
        $this->actingAs(User::factory()->create(['role' => 'Technician']));

        $this->getJson('/rigs/NOPE/plcs/plc-1/live-values')->assertNotFound();
        $this->getJson('/rigs/PH%2001/plcs/other-plc/live-values')->assertNotFound();
    }

    public function test_proxies_live_values_with_token_and_returns_payload(): void
    {
        $payload = [
            'configured' => true,
            'ok' => true,
            'no_data' => false,
            'stale' => false,
            'time_ms' => 1710000000000,
            'age_s' => 1.2,
            'values' => [
                'M103.2' => 0,
                'M104.0' => 1,
            ],
            'error' => null,
        ];
        $this->fakeRigsAndLive($payload);

        $this->actingAs(User::factory()->create(['role' => 'Technician']));

        $this->getJson('/rigs/PH%2001/plcs/plc-1/live-values')
            ->assertOk()
            ->assertExactJson($payload);

        Http::assertSent(fn ($req) => str_contains($req->url(), '/plcs/plc-1/live-values')
            && $req->hasHeader('X-Slic-Token', 'test-token')
            && (int) ($req->data()['items'] ?? 0) === 0);
    }

    public function test_passes_items_one_only_as_integer(): void
    {
        $payload = [
            'configured' => true,
            'ok' => true,
            'no_data' => false,
            'stale' => false,
            'time_ms' => 1710000000000,
            'age_s' => 0.5,
            'values' => ['M103.2' => 1],
            'items' => [[
                'address' => 'M103.2',
                'value' => 1,
                'symbol' => 'DW_On',
                'comment' => 'Enable',
                'datatype' => 'BOOL',
                'uses' => 1,
                'blocks' => [[
                    'block' => 'FB141',
                    'block_name' => 'Drawworks',
                    'networks' => [22],
                ]],
            ]],
            'error' => null,
        ];
        $this->fakeRigsAndLive($payload);
        $this->actingAs(User::factory()->create(['role' => 'Technician']));

        $this->getJson('/rigs/PH%2001/plcs/plc-1/live-values?items=1')
            ->assertOk()
            ->assertExactJson($payload);

        // Non-1 values must be coerced to 0 — never forwarded as free text.
        $this->getJson('/rigs/PH%2001/plcs/plc-1/live-values?items=yes')
            ->assertOk();

        Http::assertSent(fn ($req) => str_contains($req->url(), '/plcs/plc-1/live-values')
            && (int) ($req->data()['items'] ?? -1) === 1);
        Http::assertSent(fn ($req) => str_contains($req->url(), '/plcs/plc-1/live-values')
            && (int) ($req->data()['items'] ?? -1) === 0
            && ! str_contains((string) ($req->data()['items'] ?? ''), 'yes'));
    }

    public function test_forwards_api_400_detail(): void
    {
        $this->fakeRigsAndLive(['detail' => 'Live values are not available for this PLC.'], 400);
        $this->actingAs(User::factory()->create(['role' => 'Admin']));

        $this->getJson('/rigs/PH%2001/plcs/plc-1/live-values')
            ->assertStatus(400)
            ->assertJsonPath('message', 'Live values are not available for this PLC.');
    }

    public function test_returns_502_when_api_is_unreachable(): void
    {
        $summary = ['rigs_online' => 1, 'rigs_total' => 1, 'plcs_online' => 1, 'plcs_total' => 1, 'questions_today' => 0];
        Http::fake([
            'slic.test/rigs*' => Http::response(['rigs' => [$this->rig], 'summary' => $summary, 'checked_at' => now()->toIso8601String()]),
            'slic.test/plcs/plc-1/live-values*' => fn () => throw new ConnectionException('Connection refused'),
        ]);
        $this->actingAs(User::factory()->create(['role' => 'Technician']));

        $this->getJson('/rigs/PH%2001/plcs/plc-1/live-values')
            ->assertStatus(502)
            ->assertJsonPath('message', 'SLICBOT API is not reachable.');
    }

    public function test_program_tags_forwards_live_flag_and_returns_live_fields(): void
    {
        $payload = [
            'has_program' => true,
            'plc' => 'Main PLC',
            'count' => 2,
            'tags' => [
                ['name' => 'DW_On', 'address' => 'M439.5', 'datatype' => 'BOOL', 'live' => true, 'value' => 1,
                    'used_in' => ['count' => 3, 'more_blocks' => 0, 'blocks' => [
                        ['block' => 'FB30', 'block_name' => 'AutoDriller', 'networks' => [25], 'more' => 0],
                        ['block' => 'FB192', 'block_name' => '', 'networks' => [6], 'more' => 0],
                        ['block' => 'FB315', 'block_name' => '', 'networks' => [3], 'more' => 0],
                    ]]],
                ['name' => 'M7.1', 'address' => 'M7.1', 'datatype' => 'BOOL', 'live' => true, 'value' => 0, 'extra' => true, 'used_in' => null],
            ],
            'live' => ['status' => 'live', 'age_s' => 1.5, 'logged' => 2, 'live' => 2, 'total' => 1, 'extra' => 1],
        ];
        $summary = ['rigs_online' => 1, 'rigs_total' => 1, 'plcs_online' => 1, 'plcs_total' => 1, 'questions_today' => 0];
        Http::fake([
            'slic.test/rigs*' => Http::response(['rigs' => [$this->rig], 'summary' => $summary, 'checked_at' => now()->toIso8601String()]),
            'slic.test/plcs/plc-1/program-tags*' => Http::response($payload),
        ]);
        $this->actingAs(User::factory()->create(['role' => 'Technician']));

        $this->getJson('/rigs/PH%2001/plcs/plc-1/program-tags?live=1')
            ->assertOk()
            ->assertExactJson($payload);
        $this->getJson('/rigs/PH%2001/plcs/plc-1/program-tags?live=yes')->assertOk();

        Http::assertSent(fn ($req) => str_contains($req->url(), '/plcs/plc-1/program-tags')
            && (int) ($req->data()['live'] ?? 0) === 1);
        // Anything but live=1 is not forwarded at all.
        Http::assertSent(fn ($req) => str_contains($req->url(), '/plcs/plc-1/program-tags')
            && ! array_key_exists('live', $req->data()));
    }

    public function test_program_tags_passes_raw_json_through_and_handles_api_errors(): void
    {
        $raw = '{"has_program":true,  "count":1,  "tags":[{"name":"M1.0"}]}';
        $summary = ['rigs_online' => 1, 'rigs_total' => 1, 'plcs_online' => 1, 'plcs_total' => 1, 'questions_today' => 0];
        Http::fake([
            'slic.test/rigs*' => Http::response(['rigs' => [$this->rig], 'summary' => $summary, 'checked_at' => now()->toIso8601String()]),
            'slic.test/plcs/plc-1/program-tags*' => Http::sequence()
                ->push($raw, 200, ['Content-Type' => 'application/json'])
                ->push(['detail' => 'Program not indexed yet.'], 503)
                ->pushFailedConnection(),
        ]);
        $this->actingAs(User::factory()->create(['role' => 'Technician']));

        // Exact whitespace preserved proves PHP never decoded/re-encoded the body.
        $ok = $this->get('/rigs/PH%2001/plcs/plc-1/program-tags?live=1')->assertOk();
        $this->assertSame($raw, $ok->getContent());
        $this->assertStringContainsString('application/json', (string) $ok->headers->get('Content-Type'));

        $this->getJson('/rigs/PH%2001/plcs/plc-1/program-tags?live=1')
            ->assertStatus(503)
            ->assertJsonPath('message', 'Program not indexed yet.')
            ->assertJsonPath('error', 'Program not indexed yet.');

        $this->getJson('/rigs/PH%2001/plcs/plc-1/program-tags?live=1')
            ->assertStatus(502)
            ->assertJsonPath('message', 'SLICBOT API is not reachable.');
    }
}
