<?php

namespace Tests\Feature;

use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Http;
use Illuminate\Support\Facades\Log;
use Illuminate\Support\Facades\Process;
use Illuminate\Support\Facades\RateLimiter;
use Inertia\Testing\AssertableInertia as Assert;
use Tests\TestCase;

/**
 * TEMPORARY dev tool, remove before rig deployment.
 */
class DevApiRestartTest extends TestCase
{
    use RefreshDatabase;

    protected function setUp(): void
    {
        parent::setUp();

        $this->withoutVite();
        RateLimiter::clear('dev-api-restart');
        config([
            'services.slic.url' => 'http://slic.test',
            'services.slic.token' => 'test-token',
            'services.slic.restart_cmd' => 'python scripts/touch_api.py',
            'services.slic.lan_mode' => false,
        ]);
    }

    private function withCsrf(): static
    {
        return $this
            ->withSession(['_token' => 'test-csrf-token'])
            ->withHeader('X-CSRF-TOKEN', 'test-csrf-token');
    }

    public function test_returns_404_when_app_debug_is_false(): void
    {
        $this->app->detectEnvironment(fn () => 'local');
        config(['app.debug' => false]);
        Process::fake();

        $admin = User::factory()->create(['role' => 'Admin']);

        $this->actingAs($admin)
            ->withCsrf()
            ->postJson(route('dev.api.restart'))
            ->assertNotFound();

        $this->actingAs($admin)
            ->getJson(route('dev.api.health'))
            ->assertNotFound();

        Process::assertNothingRan();
    }

    public function test_returns_404_when_app_env_is_not_local(): void
    {
        $this->app->detectEnvironment(fn () => 'production');
        config(['app.debug' => true]);
        Process::fake();

        $admin = User::factory()->create(['role' => 'Admin']);

        $this->actingAs($admin)
            ->withCsrf()
            ->postJson(route('dev.api.restart'))
            ->assertNotFound();

        Process::assertNothingRan();
    }

    public function test_returns_404_when_lan_mode_is_enabled(): void
    {
        $this->app->detectEnvironment(fn () => 'local');
        config([
            'app.debug' => true,
            'services.slic.lan_mode' => true,
        ]);
        Process::fake();

        $admin = User::factory()->create(['role' => 'Admin']);

        $this->actingAs($admin)
            ->withCsrf()
            ->postJson(route('dev.api.restart'))
            ->assertNotFound();

        $this->actingAs($admin)
            ->getJson(route('dev.api.health'))
            ->assertNotFound();

        Process::assertNothingRan();
    }

    public function test_requires_csrf_on_post(): void
    {
        $this->app->detectEnvironment(fn () => 'local');
        config(['app.debug' => true]);
        Process::fake();

        $admin = User::factory()->create(['role' => 'Admin']);

        $this->actingAs($admin)
            ->postJson(route('dev.api.restart'))
            ->assertStatus(419);

        Process::assertNothingRan();
    }

    public function test_returns_403_for_non_admin_when_local_and_debug(): void
    {
        $this->app->detectEnvironment(fn () => 'local');
        config(['app.debug' => true]);
        Process::fake();

        $tech = User::factory()->create(['role' => 'Technician']);

        $this->actingAs($tech)
            ->withCsrf()
            ->postJson(route('dev.api.restart'))
            ->assertForbidden();

        $this->actingAs($tech)
            ->getJson(route('dev.api.health'))
            ->assertForbidden();

        Process::assertNothingRan();
    }

    public function test_returns_503_when_api_is_already_stopped(): void
    {
        $this->app->detectEnvironment(fn () => 'local');
        config(['app.debug' => true]);
        Http::fake([
            'http://slic.test/health' => Http::response([], 503),
        ]);
        Process::fake();

        $admin = User::factory()->create(['role' => 'Admin']);

        $this->actingAs($admin)
            ->withCsrf()
            ->postJson(route('dev.api.restart'))
            ->assertStatus(503)
            ->assertJson(['ok' => false])
            ->assertJsonPath('message', 'SLICBOT API is not running, so it cannot be restarted from the browser. Restart run_portal_web.bat manually.');

        Process::assertNothingRan();
    }

    public function test_returns_503_with_clear_message_when_restart_command_cannot_restart_reliably(): void
    {
        $this->app->detectEnvironment(fn () => 'local');
        config(['app.debug' => true]);
        Http::fake([
            'http://slic.test/health' => Http::response(['ok' => true]),
        ]);
        Process::fake([
            '*' => Process::result(
                output: '',
                errorOutput: 'Automatic API restart is disabled on Windows because uvicorn --reload sends CTRL_C_EVENT to the shared console and can leave the API stopped. Restart run_portal_web.bat manually.',
                exitCode: 1,
            ),
        ]);

        $admin = User::factory()->create(['role' => 'Admin']);

        $this->actingAs($admin)
            ->withCsrf()
            ->postJson(route('dev.api.restart'))
            ->assertStatus(503)
            ->assertJson(['ok' => false])
            ->assertJsonPath(
                'message',
                'Automatic API restart is disabled on Windows because uvicorn --reload sends CTRL_C_EVENT to the shared console and can leave the API stopped. Restart run_portal_web.bat manually.',
            );
    }

    public function test_runs_fixed_command_logs_and_rate_limits_for_admin_in_local_debug(): void
    {
        $this->app->detectEnvironment(fn () => 'local');
        config(['app.debug' => true]);
        Http::fake([
            'http://slic.test/health' => Http::response(['ok' => true]),
        ]);
        Process::fake();
        Log::spy();

        $admin = User::factory()->create(['role' => 'Admin']);

        $this->actingAs($admin)
            ->withCsrf()
            ->postJson(route('dev.api.restart'), ['cmd' => 'rm -rf /'])
            ->assertOk()
            ->assertJson(['ok' => true]);

        Process::assertRan(fn ($process) => $process->command === ['python', 'scripts/touch_api.py']);

        Log::shouldHaveReceived('info')
            ->once()
            ->withArgs(fn (string $message, array $context) => str_contains($message, 'API restart requested')
                && ($context['user_id'] ?? null) === $admin->id
                && ! empty($context['time']));

        // Rate limit: at most once every 10 seconds.
        $this->actingAs($admin)
            ->withCsrf()
            ->postJson(route('dev.api.restart'))
            ->assertStatus(429);
    }

    public function test_health_endpoint_polls_api_for_admin_in_local_debug(): void
    {
        $this->app->detectEnvironment(fn () => 'local');
        config(['app.debug' => true]);
        Http::fake([
            'http://slic.test/health' => Http::response(['ok' => true]),
        ]);

        $admin = User::factory()->create(['role' => 'Admin']);

        $this->actingAs($admin)
            ->getJson(route('dev.api.health'))
            ->assertOk()
            ->assertJson(['ok' => true]);
    }

    public function test_shared_prop_hides_button_when_debug_is_false_or_non_admin(): void
    {
        Http::fake([
            'http://slic.test/*' => Http::response(['rigs' => [], 'summary' => []]),
        ]);

        $admin = User::factory()->create(['role' => 'Admin']);
        $tech = User::factory()->create(['role' => 'Technician']);

        $this->app->detectEnvironment(fn () => 'local');
        config(['app.debug' => false]);
        $this->actingAs($admin)
            ->get(route('rigs.index'))
            ->assertOk()
            ->assertInertia(fn (Assert $page) => $page->where('devApiRestart', false));

        config(['app.debug' => true]);
        $this->actingAs($tech)
            ->get(route('rigs.index'))
            ->assertOk()
            ->assertInertia(fn (Assert $page) => $page->where('devApiRestart', false));

        $this->actingAs($admin)
            ->get(route('rigs.index'))
            ->assertOk()
            ->assertInertia(fn (Assert $page) => $page->where('devApiRestart', true));
    }
}
