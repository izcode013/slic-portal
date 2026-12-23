<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Attributes\Fillable;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\BelongsTo;
use Illuminate\Database\Eloquent\Relations\HasMany;
use Illuminate\Database\Eloquent\SoftDeletes;
use Illuminate\Support\Carbon;
use Illuminate\Support\Str;

/**
 * One SlicBot conversation on a rig. The id is shared with SLICBOT's question log.
 *
 * @property string $id
 * @property int $user_id
 * @property string $rig_id
 * @property string $title
 * @property Carbon|null $created_at
 * @property Carbon|null $updated_at
 * @property Carbon|null $deleted_at
 */
#[Fillable(['id', 'user_id', 'rig_id', 'title'])]
class ChatConversation extends Model
{
    use SoftDeletes;

    public const TITLE_LENGTH = 60;

    public $incrementing = false;

    protected $keyType = 'string';

    /** Removing a conversation from the history (soft or hard) deletes its pictures. */
    protected static function booted(): void
    {
        static::deleting(function (ChatConversation $c) {
            $c->messages()->whereNotNull('image_path')->get()->each->deleteImage();
        });
    }

    /** @return BelongsTo<User, $this> */
    public function user(): BelongsTo
    {
        return $this->belongsTo(User::class);
    }

    /** @return HasMany<ChatMessage, $this> */
    public function messages(): HasMany
    {
        return $this->hasMany(ChatMessage::class, 'conversation_id');
    }

    public static function titleFor(string $question): string
    {
        return mb_substr(trim(preg_replace('/\s+/u', ' ', $question) ?? $question), 0, self::TITLE_LENGTH);
    }

    public static function sessionKey(string $rig): string
    {
        return 'chat.conversation.'.md5($rig);
    }

    /**
     * The conversation the user's next question on this rig goes to: the one picked in the
     * session (a fresh id after "New conversation", or one opened from history), else the
     * latest one. Null when the user has never asked on this rig.
     */
    public static function currentId(User $user, string $rig): ?string
    {
        $picked = session(self::sessionKey($rig));
        if (is_string($picked) && $picked !== '') {
            $row = self::withTrashed()->find($picked);
            if ($row === null || ((int) $row->user_id === $user->id && $row->rig_id === $rig && ! $row->trashed())) {
                return $picked;
            }
        }

        return self::query()
            ->where('user_id', $user->id)
            ->where('rig_id', $rig)
            ->latest('updated_at')
            ->value('id');
    }

    public static function newId(): string
    {
        return (string) Str::uuid();
    }
}
