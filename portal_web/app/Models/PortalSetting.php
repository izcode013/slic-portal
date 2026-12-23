<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Attributes\Fillable;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\QueryException;

/**
 * Portal-wide settings edited from Admin tools -> System.
 *
 * @property string $key
 * @property string|null $value
 */
#[Fillable(['key', 'value'])]
class PortalSetting extends Model
{
    public const SIGNUP_ACCESS_CODE = 'signup_access_code';

    protected $primaryKey = 'key';

    public $incrementing = false;

    protected $keyType = 'string';

    /**
     * Current sign-up access code. A row in portal_settings overrides SLIC_ACCESS_CODE from .env
     * (including an empty value, which closes sign-ups).
     */
    public static function signupAccessCode(): string
    {
        try {
            $row = static::query()->find(self::SIGNUP_ACCESS_CODE);
            if ($row !== null) {
                return trim((string) ($row->value ?? ''));
            }
        } catch (QueryException) {
            // Table not migrated yet: fall back to .env.
        }

        return trim((string) config('services.slic.access_code'));
    }

    public static function setSignupAccessCode(?string $code): void
    {
        static::query()->updateOrCreate(
            ['key' => self::SIGNUP_ACCESS_CODE],
            ['value' => trim((string) $code)],
        );
    }
}
