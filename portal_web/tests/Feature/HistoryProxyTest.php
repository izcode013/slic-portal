<?php

namespace Tests\Feature;

use App\Models\AuditLog;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Http\Client\ConnectionException;
use Illuminate\Support\Facades\Http;
use Tests\TestCase;

class HistoryProxyTest extends TestCase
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

    private const FROM = 1_766_000_000_000;

    private const TO = 1_766_003_600_000;

    protected function setUp(): void
    {
        parent::setUp();
        $this->withoutVite();
        config(['services.slic.url' => 'http://slic.test', 'services.slic.token' => 'test-token']);
    }

    private function fake(array $extra): void
    {
        $summary = ['rigs_online' => 1, 'rigs_total' => 1, 'plcs_online' => 1, 'plcs_total' => 1, 'questions_today' => 0];
        Http::fake([
            'slic.test/rigs*' => Http::response(['rigs' => [$this->rig], 'summary' => $summary, 'checked_at' => now()->toIso8601String()]),
            ...$extra,
        ]);
    }

    private function params(array $override = []): string
    {
        return http_build_query([
            'tags' => 'M439.5,DB30.DBD4',
            'from_ms' => self::FROM,
            'to_ms' => self::TO,
            'step' => '60',
            ...$override,
        ]);
    }

    public function test_guests_and_drillers_cannot_read_history(): void
    {
        $this->getJson('/rigs/PH%2001/plcs/plc-1/history?'.$this->params())->assertUnauthorized();

        $this->actingAs(User::factory()->create(['role' => 'Driller']));
        $this->get('/rigs/PH%2001/plcs/plc-1/history.csv?'.$this->params())->assertRedirect(route('login'));
    }

    public function test_history_forwards_only_validated_params_and_records_activity(): void
    {
        $payload = [
            'ok' => true, 'from_ms' => self::FROM, 'to_ms' => self::TO, 'step_s' => 60, 'points' => 2, 'truncated' => false,
            'series' => [['address' => 'M439.5', 'name' => 'DW_On', 'agg' => 'max']],
            'times' => [self::FROM, self::FROM + 60_000],
            'values' => [[1, null]],
        ];
        $this->fake(['slic.test/plcs/plc-1/history*' => Http::response($payload)]);
        $user = User::factory()->create(['role' => 'Technician']);

        $this->actingAs($user)
            ->getJson('/rigs/PH%2001/plcs/plc-1/history?'.$this->params())
            ->assertOk()
            ->assertExactJson($payload);

        Http::assertSent(function ($req) {
            if (! str_contains($req->url(), '/plcs/plc-1/history')) {
                return false;
            }
            $data = array_map('strval', $req->data());
            ksort($data);

            return $data === ['from_ms' => (string) self::FROM, 'step' => '60', 'tags' => 'M439.5,DB30.DBD4', 'to_ms' => (string) self::TO];
        });

        $log = AuditLog::where('action', 'history_graph')->sole();
        $this->assertSame('plc-1', $log->target);
        $this->assertSame($user->id, $log->user_id);
        $this->assertSame(2, $log->details['tag_count']);
        $this->assertSame(self::FROM, $log->details['from_ms']);
        $this->assertSame(self::TO, $log->details['to_ms']);
        $this->assertArrayNotHasKey('values', $log->details);
    }

    public function test_csv_passes_the_file_and_filename_through(): void
    {
        $csv = "local_time,utc_time,DW_On (M439.5)\r\n2026-12-18 08:00:00,2026-12-18T14:00:00Z,1\r\n";
        $this->fake(['slic.test/plcs/plc-1/history.csv*' => Http::response($csv, 200, [
            'Content-Type' => 'text/csv; charset=utf-8',
            'Content-Disposition' => 'attachment; filename="Main_PLC-history-20261217-1933.csv"',
        ])]);
        $this->actingAs(User::factory()->create(['role' => 'Technician']));

        $res = $this->get('/rigs/PH%2001/plcs/plc-1/history.csv?'.$this->params(['tz' => 'America/Regina']));

        $res->assertOk()
            ->assertHeader('Content-Disposition', 'attachment; filename="Main_PLC-history-20261217-1933.csv"');
        $this->assertSame($csv, $res->getContent());
        $this->assertStringStartsWith('text/csv', (string) $res->headers->get('Content-Type'));
        Http::assertSent(fn ($req) => str_contains($req->url(), '/history.csv') && ($req->data()['tz'] ?? null) === 'America/Regina');
        $this->assertSame(1, AuditLog::where('action', 'history_export')->count());
    }

    public function test_bad_params_are_rejected_before_the_api_is_called(): void
    {
        $this->fake(['slic.test/plcs/plc-1/history*' => Http::response(['ok' => true])]);
        $this->actingAs(User::factory()->create(['role' => 'Technician']));
        $url = '/rigs/PH%2001/plcs/plc-1/history?';

        $this->getJson($url.$this->params(['tags' => '']))->assertUnprocessable()->assertJsonValidationErrors('tags');
        $this->getJson($url.$this->params(['tags' => 'M1.0;DROP']))->assertJsonValidationErrors('tags');
        $this->getJson($url.$this->params(['tags' => implode(',', array_map(fn ($i) => "M$i.0", range(1, 13)))]))
            ->assertJsonValidationErrors('tags');
        $this->getJson($url.$this->params(['from_ms' => 'abc']))->assertJsonValidationErrors('from_ms');
        $this->getJson($url.$this->params(['to_ms' => self::FROM]))->assertJsonValidationErrors('to_ms');
        $this->getJson($url.$this->params(['to_ms' => self::FROM + 32 * 86_400_000]))->assertJsonValidationErrors('to_ms');
        $this->getJson($url.$this->params(['step' => '7']))->assertJsonValidationErrors('step');
        $this->getJson('/rigs/PH%2001/plcs/plc-1/history.csv?'.$this->params(['tz' => 'Mars/Olympus']))
            ->assertJsonValidationErrors('tz');

        Http::assertNotSent(fn ($req) => str_contains($req->url(), '/plcs/plc-1/history'));
    }

    public function test_unknown_params_are_rejected_not_forwarded(): void
    {
        $this->fake(['slic.test/plcs/plc-1/history*' => Http::response(['ok' => true])]);
        $this->actingAs(User::factory()->create(['role' => 'Technician']));

        $this->getJson('/rigs/PH%2001/plcs/plc-1/history?'.$this->params(['evil' => 'x']))
            ->assertUnprocessable()
            ->assertJsonValidationErrors('params');
        // tz belongs to the CSV only.
        $this->getJson('/rigs/PH%2001/plcs/plc-1/history?'.$this->params(['tz' => 'UTC']))
            ->assertJsonValidationErrors('params');
        $this->getJson('/rigs/PH%2001/plcs/plc-1/history.csv?'.$this->params(['tz' => 'UTC', 'limit' => '9']))
            ->assertJsonValidationErrors('params');

        Http::assertNotSent(fn ($req) => str_contains($req->url(), '/plcs/plc-1/history'));
    }

    public function test_api_errors_are_shown_as_is(): void
    {
        $this->fake(['slic.test/plcs/plc-1/history*' => Http::response(['detail' => 'M439.5 is not logged by battleship.'], 400)]);
        $this->actingAs(User::factory()->create(['role' => 'Technician']));

        $this->getJson('/rigs/PH%2001/plcs/plc-1/history?'.$this->params())
            ->assertStatus(400)
            ->assertJsonPath('message', 'M439.5 is not logged by battleship.');
        $this->assertSame('failed', AuditLog::where('action', 'history_graph')->sole()->result);
    }

    public function test_unreachable_api_returns_502(): void
    {
        $this->fake(['slic.test/plcs/plc-1/history*' => fn () => throw new ConnectionException('Connection refused')]);
        $this->actingAs(User::factory()->create(['role' => 'Technician']));

        $this->getJson('/rigs/PH%2001/plcs/plc-1/history?'.$this->params())
            ->assertStatus(502)
            ->assertJsonPath('message', 'SLICBOT API is not reachable.');
    }

    public function test_unknown_plc_is_404(): void
    {
        $this->fake([]);
        $this->actingAs(User::factory()->create(['role' => 'Technician']));

        $this->getJson('/rigs/PH%2001/plcs/other/history?'.$this->params())->assertNotFound();
    }
}
