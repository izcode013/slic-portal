<?php

namespace App\Models;

use Database\Factories\UserFactory;
use Illuminate\Database\Eloquent\Attributes\Fillable;
use Illuminate\Database\Eloquent\Attributes\Hidden;
use Illuminate\Database\Eloquent\Factories\HasFactory;
use Illuminate\Foundation\Auth\User as Authenticatable;
use Illuminate\Notifications\Notifiable;
use Illuminate\Support\Carbon;
use Laravel\Fortify\Contracts\PasskeyUser;
use Laravel\Fortify\PasskeyAuthenticatable;
use Laravel\Fortify\TwoFactorAuthenticatable;

/**
 * @property int $id
 * @property string $name
 * @property string $username
 * @property string|null $email
 * @property Carbon|null $email_verified_at
 * @property string|null $password
 * @property string|null $legacy_password_hash
 * @property string $role
 * @property string|null $avatar
 * @property Carbon|null $last_login_at
 * @property string|null $two_factor_secret
 * @property string|null $two_factor_recovery_codes
 * @property Carbon|null $two_factor_confirmed_at
 * @property string|null $remember_token
 * @property Carbon|null $created_at
 * @property Carbon|null $updated_at
 */
#[Fillable(['name', 'username', 'email', 'password', 'role', 'legacy_password_hash', 'last_login_at'])]
#[Hidden(['password', 'legacy_password_hash', 'two_factor_secret', 'two_factor_recovery_codes', 'remember_token'])]
class User extends Authenticatable implements PasskeyUser
{
    /** @use HasFactory<UserFactory> */
    use HasFactory, Notifiable, PasskeyAuthenticatable, TwoFactorAuthenticatable;

    /** Roles that may use SLIC Portal. Driller accounts belong to the client SLICBOT app. */
    public const PORTAL_ROLES = ['Technician', 'Admin'];

    public const ROLES = ['Driller', 'Technician', 'Admin'];

    /** Roles that may open the technician notes saved with a plain answer. */
    public const TECH_NOTES_ROLES = ['Technician', 'Admin'];

    /** Roles that may add, change or delete tag notes; everyone else only reads them. */
    public const TAG_NOTE_ROLES = ['Admin'];

    /** Built-in profile icons. A chosen one is stored as icon:<id>. */
    public const ICONS = [
        'hardhat',
        'wrench',
        'gauge',
        'droplet',
        'cog',
        'zap',
        'flame',
        'shield',
        'cpu',
        'anchor',
    ];

    /**
     * Get the attributes that should be cast.
     *
     * @return array<string, string>
     */
    protected function casts(): array
    {
        return [
            'email_verified_at' => 'datetime',
            'last_login_at' => 'datetime',
            'password' => 'hashed',
            'two_factor_confirmed_at' => 'datetime',
        ];
    }

    public function isAdmin(): bool
    {
        return $this->role === 'Admin';
    }

    public function canSeeTechNotes(): bool
    {
        return in_array($this->role, self::TECH_NOTES_ROLES, true);
    }

    public function canEditTagNotes(): bool
    {
        return in_array($this->role, self::TAG_NOTE_ROLES, true);
    }

    public function canUsePortal(): bool
    {
        return in_array($this->role, self::PORTAL_ROLES, true);
    }

    /** Check a password against the SLICBOT pbkdf2_sha256$rounds$salt$digest format. */
    public function checkLegacyPassword(string $password): bool
    {
        $parts = explode('$', (string) $this->legacy_password_hash);
        if (count($parts) !== 4 || $parts[0] !== 'pbkdf2_sha256' || ! ctype_digit($parts[1])) {
            return false;
        }
        [, $rounds, $saltHex, $digestHex] = $parts;
        $salt = @hex2bin($saltHex);
        if ($salt === false) {
            return false;
        }
        $probe = hash_pbkdf2('sha256', $password, $salt, (int) $rounds, strlen($digestHex));

        return hash_equals(strtolower($digestHex), $probe);
    }
}
