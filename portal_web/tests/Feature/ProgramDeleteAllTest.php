<?php

namespace Tests\Feature;

use App\Models\AuditLog;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Http\Client\Request;
use Illuminate\Support\Facades\Http;
use Illuminate\Support\Facades\RateLimiter;
use Tests\TestCase;

class ProgramDeleteAllTest extends TestCase
{
    use RefreshDatabase;

    private const URL = '/admin/plcs/plc-1/programs/delete-all';

    protected function setUp(): void
    {
        parent::setUp();

        $this->withoutVite();
        config(['services.slic.url' => 'http://slic.test', 'services.slic.token' => 'test-token']);
    }

    public function test_non_admin_is_forbidden_and_api_is_never_called(): void
    {
        Http::fake();
        $tech = User::factory()->create(['role' => 'Technician', 'password' => 'Correct-Pass-1!']);

        $this->actingAs($tech)
            ->postJson(self::URL, ['password' => 'Correct-Pass-1!'])
            ->assertForbidden();

        Http::assertNothingSent();
        $this->assertSame(0, AuditLog::where('action', 'program_delete_all')->count());
    }

    public function test_wrong_password_returns_wrong_password_and_locks_after_five_tries(): void
    {
        Http::fake();
        $admin = User::factory()->create(['role' => 'Admin', 'username' => 'boss', 'password' => 'Correct-Pass-1!']);
        RateLimiter::clear('program-delete-all:'.$admin->id);

        for ($i = 0; $i < 5; $i++) {
            $this->actingAs($admin)
                ->postJson(self::URL, ['password' => 'Nope-123!'])
                ->assertUnprocessable()
                ->assertJsonPath('message', 'Wrong password');
        }

        // 6th try is locked out even with the right password.
        $this->actingAs($admin)
            ->postJson(self::URL, ['password' => 'Correct-Pass-1!'])
            ->assertTooManyRequests();

        Http::assertNothingSent();
        $this->assertSame(0, AuditLog::where('action', 'program_delete_all')->count());
    }

    public function test_admin_with_right_password_calls_api_and_records_audit_without_password(): void
    {
        Http::fake([
            'slic.test/plcs/plc-1/programs/delete-all' => Http::response([
                'ok' => true,
                'versions_moved' => 3,
            ]),
        ]);
        $admin = User::factory()->create(['role' => 'Admin', 'username' => 'boss', 'password' => 'Correct-Pass-1!']);
        RateLimiter::clear('program-delete-all:'.$admin->id);

        $this->actingAs($admin)
            ->postJson(self::URL, ['password' => 'Correct-Pass-1!'])
            ->assertOk()
            ->assertJsonPath('ok', true);

        Http::assertSent(fn (Request $req) => $req->method() === 'POST'
            && str_contains($req->url(), '/plcs/plc-1/programs/delete-all')
            && $req->data() === ['confirm' => 'DELETE ALL', 'user' => 'boss']);

        $log = AuditLog::where('action', 'program_delete_all')->sole();
        $this->assertSame('boss', $log->username);
        $this->assertSame('plc-1', $log->target);
        $this->assertSame(3, $log->details['versions']);
        $this->assertStringNotContainsString('Correct-Pass-1!', json_encode($log->toArray()));
    }
}
