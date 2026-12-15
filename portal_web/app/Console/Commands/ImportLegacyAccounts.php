<?php

namespace App\Console\Commands;

use App\Models\User;
use Illuminate\Console\Command;
use Illuminate\Support\Facades\DB;

class ImportLegacyAccounts extends Command
{
    protected $signature = 'slic:import-accounts {--db= : Path to slicbot_log.sqlite (default: SLIC_LEGACY_DB)}';

    protected $description = 'Copy SLICBOT accounts into Laravel; users keep their passwords';

    public function handle(): int
    {
        $path = $this->option('db') ?: config('services.slic.legacy_db');
        $full = realpath(str_starts_with($path, '/') || preg_match('/^[A-Za-z]:/', $path) ? $path : base_path($path));
        if (! $full || ! is_file($full)) {
            $this->error("SLICBOT database not found: {$path}");

            return self::FAILURE;
        }

        config(['database.connections.slic_legacy' => [
            'driver' => 'sqlite',
            'database' => $full,
            'foreign_key_constraints' => false,
        ]]);
        $rows = DB::connection('slic_legacy')->table('users')->get();

        $created = $updated = $skipped = 0;
        foreach ($rows as $row) {
            $username = trim((string) $row->username);
            if ($username === '' || ! preg_match('/^[A-Za-z0-9._-]{3,32}$/', $username)) {
                $skipped++;

                continue;
            }
            $role = in_array($row->role, User::ROLES, true) ? $row->role : 'Driller';
            $user = User::query()->whereRaw('lower(username) = ?', [strtolower($username)])->first();

            if ($user) {
                // Someone who already signed in here has a Laravel password; leave it alone.
                if (! $user->password) {
                    $user->legacy_password_hash = $row->password_hash;
                }
                $user->role = $role;
                $user->save();
                $updated++;

                continue;
            }

            User::create([
                'name' => $row->display_name ?: $username,
                'username' => $username,
                'role' => $role,
                'legacy_password_hash' => $row->password_hash,
                'last_login_at' => $row->last_login ?: null,
            ]);
            $created++;
        }

        $this->info("Imported SLICBOT accounts: {$created} new, {$updated} updated, {$skipped} skipped.");

        return self::SUCCESS;
    }
}
