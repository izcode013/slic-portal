<?php

namespace Tests\Feature;

use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Http;
use Tests\TestCase;

class ProgramSearchTest extends TestCase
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

    private function fakeRigsAndSearch(array $searchResponse, int $status = 200): void
    {
        $summary = ['rigs_online' => 1, 'rigs_total' => 1, 'plcs_online' => 1, 'plcs_total' => 1, 'questions_today' => 0];
        Http::fake([
            'slic.test/rigs*' => Http::response(['rigs' => [$this->rig], 'summary' => $summary, 'checked_at' => now()->toIso8601String()]),
            'slic.test/plcs/plc-1/program/search*' => Http::response($searchResponse, $status),
        ]);
    }

    public function test_guests_cannot_call_program_search(): void
    {
        $this->getJson('/rigs/PH%2001/plcs/plc-1/program/search?q=M4.1')
            ->assertUnauthorized();
    }

    public function test_drillers_are_rejected_from_program_search(): void
    {
        $this->actingAs(User::factory()->create(['role' => 'Driller']));

        $this->get('/rigs/PH%2001/plcs/plc-1/program/search?q=M4.1')
            ->assertRedirect(route('login'));
        $this->assertGuest();
    }

    public function test_returns_404_for_unknown_rig_or_plc(): void
    {
        $this->fakeRigsAndSearch([]);
        $this->actingAs(User::factory()->create(['role' => 'Technician']));

        $this->getJson('/rigs/NOPE/plcs/plc-1/program/search?q=M4.1')->assertNotFound();
        $this->getJson('/rigs/PH%2001/plcs/other-plc/program/search?q=M4.1')->assertNotFound();
    }

    public function test_rejects_queries_shorter_than_two_characters(): void
    {
        $this->fakeRigsAndSearch([]);
        $this->actingAs(User::factory()->create(['role' => 'Technician']));

        $this->getJson('/rigs/PH%2001/plcs/plc-1/program/search?q=a')
            ->assertUnprocessable()
            ->assertJsonPath('message', 'Type at least 2 characters.');

        $this->getJson('/rigs/PH%2001/plcs/plc-1/program/search?q=%20%20')
            ->assertUnprocessable();

        Http::assertNotSent(fn ($req) => str_contains($req->url(), '/program/search'));
    }

    public function test_proxies_symbol_search_with_token_and_returns_payload(): void
    {
        $payload = [
            'query' => 'M 4.1',
            'results' => [[
                'name' => 'DW_On',
                'address' => 'M 4.1',
                'datatype' => 'BOOL',
                'comment' => 'Drawworks enable',
                'uses' => [[
                    'block' => 'FC10',
                    'block_name' => 'Drawworks',
                    'network' => 3,
                    'title' => 'Start interlock',
                    'op' => 'A',
                    'access' => 'read',
                    'text' => 'A M 4.1',
                ]],
                'use_count' => 1,
                'blocks' => [[
                    'block' => 'FC10',
                    'block_name' => 'Drawworks',
                    'networks' => [3],
                    'count' => 1,
                ]],
                'truncated' => false,
            ]],
            'matching_blocks' => [[
                'block' => 'FC10',
                'block_name' => 'Drawworks',
                'networks' => [3],
                'count' => 1,
            ]],
            'blocks_total' => 5,
            'blocks_searchable' => 4,
            'blocks_limited' => [['block' => 'FB20', 'state' => 'protected']],
            'complete' => false,
            'note' => 'Some blocks are protected or only partly decoded, so their logic is not searched.',
        ];
        $this->fakeRigsAndSearch($payload);

        $this->actingAs(User::factory()->create(['role' => 'Technician']));

        $this->getJson('/rigs/PH%2001/plcs/plc-1/program/search?q=M%204.1')
            ->assertOk()
            ->assertExactJson($payload);

        Http::assertSent(fn ($req) => str_contains($req->url(), '/plcs/plc-1/program/search')
            && $req->hasHeader('X-Slic-Token', 'test-token')
            && ($req->data()['q'] ?? null) === 'M 4.1');
    }

    public function test_forwards_api_400_detail(): void
    {
        $this->fakeRigsAndSearch(['detail' => 'This PLC has no program yet. Upload one under Admin → Programs.'], 400);
        $this->actingAs(User::factory()->create(['role' => 'Admin']));

        $this->getJson('/rigs/PH%2001/plcs/plc-1/program/search?q=M4.1')
            ->assertStatus(400)
            ->assertJsonPath('message', 'This PLC has no program yet. Upload one under Admin → Programs.');
    }
}
