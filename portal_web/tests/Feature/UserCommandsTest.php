<?php

namespace Tests\Feature;

use App\Console\Commands\UserPassword;
use App\Models\AuditLog;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Artisan;
use Illuminate\Support\Facades\Hash;
use Illuminate\Support\Facades\Schema;
use Tests\TestCase;

class UserCommandsTest extends TestCase
{
    use RefreshDatabase;

    private ?string $stdinFile = null;

    protected function tearDown(): void
    {
        UserPassword::$stdin = 'php://stdin';
        if ($this->stdinFile !== null) {
            @unlink($this->stdinFile);
        }
        parent::tearDown();
    }

    private function feedStdin(string $text): void
    {
        $this->stdinFile = tempnam(sys_get_temp_dir(), 'slic');
        file_put_contents($this->stdinFile, $text);
        UserPassword::$stdin = $this->stdinFile;
    }

    public function test_password_from_stdin_is_set_and_never_printed_or_stored()
    {
        $user = User::factory()->create(['username' => 'sam']);
        $this->feedStdin("N3w-Secret-Pass!\r\nN3w-Secret-Pass!\r\n");

        $code = Artisan::call('slic:user-password', ['username' => 'sam', '--stdin' => true]);

        $this->assertSame(0, $code);
        $this->assertStringNotContainsString('N3w-Secret-Pass!', Artisan::output());
        $this->assertTrue(Hash::check('N3w-Secret-Pass!', $user->fresh()->password));
        $row = AuditLog::where('action', 'user_password_changed')->sole();
        $this->assertStringNotContainsString('N3w-Secret-Pass!', json_encode($row->toArray()));
    }

    public function test_password_from_stdin_must_match_twice()
    {
        $user = User::factory()->create(['username' => 'sam']);
        $before = $user->password;
        $this->feedStdin("N3w-Secret-Pass!\nOther-Secret-Pass!\n");

        $this->assertSame(1, Artisan::call('slic:user-password', ['username' => 'sam', '--stdin' => true]));

        $this->assertStringContainsString('not the same', Artisan::output());
        $this->assertSame($before, $user->fresh()->password);
        $this->assertSame(0, AuditLog::count());
    }

    public function test_the_last_admin_cannot_be_demoted()
    {
        $admin = User::factory()->create(['username' => 'boss', 'role' => 'Admin']);

        $this->artisan('slic:user-role', ['username' => 'boss', 'role' => 'Technician'])
            ->expectsOutputToContain('last Admin')
            ->assertFailed();

        $this->assertSame('Admin', $admin->fresh()->role);
        $this->assertSame(0, AuditLog::count());
    }

    public function test_an_admin_can_be_demoted_when_another_admin_exists()
    {
        $admin = User::factory()->create(['username' => 'boss', 'role' => 'Admin']);
        User::factory()->create(['username' => 'deputy', 'role' => 'Admin']);

        $this->artisan('slic:user-role', ['username' => 'boss', 'role' => 'Technician'])->assertSuccessful();

        $this->assertSame('Technician', $admin->fresh()->role);
        $this->assertSame(1, AuditLog::where('action', 'user_role_changed')->count());
    }

    public function test_commands_refuse_to_run_without_the_activity_log_table()
    {
        $user = User::factory()->create(['username' => 'sam', 'role' => 'Technician']);
        Schema::drop('audit_logs');

        $this->artisan('slic:user-role', ['username' => 'sam', 'role' => 'Admin'])
            ->expectsOutputToContain('Run php artisan migrate')
            ->assertFailed();
        $this->feedStdin("N3w-Secret-Pass!\nN3w-Secret-Pass!\n");
        $this->assertSame(1, Artisan::call('slic:user-password', ['username' => 'sam', '--stdin' => true]));

        $this->assertSame('Technician', $user->fresh()->role);
        $this->assertFalse(Hash::check('N3w-Secret-Pass!', $user->fresh()->password));
    }
}
