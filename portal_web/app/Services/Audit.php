<?php

namespace App\Services;

use App\Models\AuditLog;
use App\Models\User;
use Illuminate\Support\Facades\Auth;
use Throwable;

/** Writes the Activity log. Recording never breaks the action being recorded. */
class Audit
{
    /**
     * Detail keys that are never stored, at any depth. A key is dropped when it equals one
     * of these or contains one of SECRET_KEY_PARTS.
     */
    public const SECRET_KEYS = ['key', 'value', 'code', 'image', 'question', 'answer', 'title', 'notes', 'payload'];

    public const SECRET_KEY_PARTS = [
        'password', 'passwd', 'secret', 'token', 'api_key', 'apikey', 'access_code', 'signup_code',
        'hash', 'base64', 'credential', 'remember', 'two_factor', 'recovery', 'private', 'chat_text',
    ];

    private const MAX_STRING = 300;

    /**
     * Record an action by the signed-in user (user, role and IP are filled in).
     *
     * @param  array<string, mixed>  $details
     */
    public static function record(string $action, ?string $target = null, array $details = [], string $result = 'ok'): ?AuditLog
    {
        $user = Auth::user();

        return self::write($action, $target, $details, $result, $user instanceof User ? $user : null);
    }

    /**
     * Record with an explicit actor: auth events (user not yet / no longer in the session) and
     * Artisan commands (Windows user name, no portal account).
     *
     * @param  array<string, mixed>  $details
     */
    public static function write(
        string $action,
        ?string $target = null,
        array $details = [],
        string $result = 'ok',
        ?User $user = null,
        ?string $username = null,
        ?string $role = null,
    ): ?AuditLog {
        try {
            $request = app()->runningInConsole() && ! app()->runningUnitTests() ? null : request();

            return AuditLog::create([
                'at' => now('UTC'),
                'user_id' => $user?->id,
                'username' => self::clip($username ?? $user?->username, 120),
                'role' => self::clip($role ?? $user?->role, 32),
                'ip_address' => $request?->ip(),
                'action' => self::clip($action, 64) ?? 'unknown',
                'target' => self::clip($target, 255),
                'details' => ($clean = self::scrub($details)) === [] ? null : $clean,
                'result' => self::clip($result, 32) ?? 'ok',
            ]);
        } catch (Throwable $e) {
            report($e);

            return null;
        }
    }

    /** Windows (or OS) account running an Artisan command. */
    public static function osUser(): string
    {
        $name = getenv('USERNAME') ?: getenv('USER') ?: get_current_user();

        return trim((string) $name) !== '' ? (string) $name : 'unknown';
    }

    public static function isSecretKey(string $key): bool
    {
        $k = strtolower($key);
        if (in_array($k, self::SECRET_KEYS, true)) {
            return true;
        }
        foreach (self::SECRET_KEY_PARTS as $part) {
            if (str_contains($k, $part)) {
                return true;
            }
        }

        return false;
    }

    /**
     * @param  array<array-key, mixed>  $details
     * @return array<array-key, mixed>
     */
    public static function scrub(array $details): array
    {
        $out = [];
        foreach ($details as $key => $value) {
            if (is_string($key) && self::isSecretKey($key)) {
                continue;
            }
            $out[$key] = match (true) {
                is_array($value) => self::scrub($value),
                is_string($value) => self::clip($value, self::MAX_STRING),
                is_scalar($value), $value === null => $value,
                default => null,
            };
        }

        return $out;
    }

    private static function clip(?string $value, int $max): ?string
    {
        return $value === null ? null : mb_substr($value, 0, $max);
    }
}
