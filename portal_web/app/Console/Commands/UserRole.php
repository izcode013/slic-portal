<?php

namespace App\Console\Commands;

use App\Models\User;
use App\Services\Audit;
use Illuminate\Console\Command;
use Illuminate\Support\Facades\Schema;

class UserRole extends Command
{
    protected $signature = 'slic:user-role {username : Portal user name} {role : Driller, Technician or Admin}';

    protected $description = 'Change a user\'s role. Recorded in the Activity log.';

    public function handle(): int
    {
        if (! Schema::hasTable('audit_logs')) {
            $this->error('The Activity log table (audit_logs) is missing. Run php artisan migrate in portal_web first.');

            return self::FAILURE;
        }
        $user = User::query()->whereRaw('lower(username) = ?', [mb_strtolower((string) $this->argument('username'))])->first();
        if (! $user) {
            $this->error('No user with that user name.');

            return self::FAILURE;
        }
        $role = collect(User::ROLES)->first(fn (string $r) => strcasecmp($r, (string) $this->argument('role')) === 0);
        if ($role === null) {
            $this->error('Role must be one of: '.implode(', ', User::ROLES).'.');

            return self::FAILURE;
        }

        $old = $user->role;
        if ($old === $role) {
            $this->info("{$user->username} is already {$role}.");

            return self::SUCCESS;
        }
        if ($old === 'Admin' && User::query()->where('role', 'Admin')->count() <= 1) {
            $this->error("{$user->username} is the last Admin. Make another user Admin first.");

            return self::FAILURE;
        }
        $user->forceFill(['role' => $role])->save();
        Audit::write('user_role_changed', $user->username, ['via' => 'artisan', 'user_id' => $user->id, 'old' => $old, 'new' => $role], username: Audit::osUser(), role: 'Windows');
        $this->info("{$user->username}: {$old} -> {$role}.");

        return self::SUCCESS;
    }
}
