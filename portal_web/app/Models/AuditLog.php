<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Attributes\Fillable;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Support\Carbon;
use LogicException;

/**
 * One row of the Activity log. Append-only: the app never updates or deletes a row;
 * only `php artisan slic:audit-prune` removes old ones (with a query, not through this model).
 *
 * @property int $id
 * @property Carbon $at
 * @property int|null $user_id
 * @property string|null $username
 * @property string|null $role
 * @property string|null $ip_address
 * @property string $action
 * @property string|null $target
 * @property array<string, mixed>|null $details
 * @property string $result
 */
#[Fillable(['at', 'user_id', 'username', 'role', 'ip_address', 'action', 'target', 'details', 'result'])]
class AuditLog extends Model
{
    public $timestamps = false;

    protected static function booted(): void
    {
        static::updating(fn () => throw new LogicException('Activity log rows cannot be changed.'));
        static::deleting(fn () => throw new LogicException('Activity log rows cannot be deleted.'));
    }

    /** @return array<string, string> */
    protected function casts(): array
    {
        return [
            'at' => 'datetime',
            'details' => 'array',
        ];
    }
}
