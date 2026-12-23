<?php

namespace App\Console\Commands;

use App\Models\User;
use App\Services\Audit;
use Illuminate\Console\Command;
use Illuminate\Support\Facades\Schema;
use Illuminate\Support\Facades\Validator;
use Illuminate\Validation\Rules\Password;

class UserPassword extends Command
{
    protected $signature = 'slic:user-password
        {username : Portal user name}
        {--stdin : Read the new password twice from standard input, one per line (for the SLIC Manager)}';

    protected $description = 'Set a portal user\'s password (asked for, never shown). Recorded in the Activity log.';

    /** Where --stdin reads from; tests point it at a file. */
    public static string $stdin = 'php://stdin';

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

        [$password, $confirm] = $this->option('stdin')
            ? $this->readStdin()
            : [(string) $this->secret('New password'), (string) $this->secret('Type it again')];
        if ($password !== $confirm) {
            $this->error('The two passwords are not the same.');

            return self::FAILURE;
        }
        $check = Validator::make(['password' => $password], ['password' => ['required', 'string', Password::defaults()]]);
        if ($check->fails()) {
            $this->error($check->errors()->first('password'));

            return self::FAILURE;
        }

        $user->forceFill(['password' => $password, 'legacy_password_hash' => null])->save();
        Audit::write('user_password_changed', $user->username, ['via' => 'artisan', 'user_id' => $user->id], username: Audit::osUser(), role: 'Windows');
        $this->info("Password changed for {$user->username}.");

        return self::SUCCESS;
    }

    /** @return array{0: string, 1: string} */
    private function readStdin(): array
    {
        $in = @fopen(self::$stdin, 'r');
        if ($in === false) {
            return ['', ''];
        }
        $first = fgets($in);
        $second = fgets($in);
        fclose($in);

        return [
            rtrim($first === false ? '' : $first, "\r\n"),
            rtrim($second === false ? '' : $second, "\r\n"),
        ];
    }
}
