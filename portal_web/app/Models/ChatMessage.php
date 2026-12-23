<?php

namespace App\Models;

use App\Events\ChatMessageUpdated;
use Illuminate\Database\Eloquent\Attributes\Fillable;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\BelongsTo;
use Illuminate\Support\Facades\Cache;
use Illuminate\Support\Facades\Storage;

/**
 * One SlicBot question and its answer.
 *
 * @property int $id
 * @property int $user_id
 * @property string $rig_id
 * @property string|null $plc_id
 * @property string|null $answer_role
 * @property string|null $response_mode
 * @property string|null $conversation_id
 * @property string $question
 * @property string|null $image_path
 * @property string|null $image_mime
 * @property string|null $answer
 * @property string|null $tech_notes
 * @property string $status
 * @property string|null $model
 * @property int|null $latency_ms
 * @property string|null $live_time
 */
#[Fillable(['user_id', 'rig_id', 'plc_id', 'answer_role', 'response_mode', 'conversation_id', 'question', 'image_path', 'image_mime', 'answer', 'tech_notes', 'status', 'model', 'latency_ms', 'live_time'])]
class ChatMessage extends Model
{
    protected static function booted(): void
    {
        static::deleting(fn (ChatMessage $m) => $m->deleteImage());
    }

    /** Remove the attached picture from private storage and forget it. */
    public function deleteImage(): void
    {
        if ($this->image_path === null) {
            return;
        }
        Storage::disk('local')->delete($this->image_path);
        if ($this->exists) {
            $this->forceFill(['image_path' => null, 'image_mime' => null])->saveQuietly();
        }
    }

    /** How long a question's progress id is kept; longer than the job can run. */
    public const REQUEST_ID_TTL = 1800;

    public const TOO_SLOW_MESSAGE = 'SlicBot took too long to answer. Please try again.';

    /** A question still pending after this long is treated as failed (job limit is 330 s). */
    public const STALE_AFTER_SECONDS = 360;

    /** Give up on this question and tell the asker's open chats. */
    public function markTooSlow(): void
    {
        $this->fill(['status' => 'error', 'answer' => self::TOO_SLOW_MESSAGE, 'tech_notes' => null])->save();
        ChatMessageUpdated::dispatch($this);
    }

    public function isStale(): bool
    {
        return $this->status === 'pending'
            && $this->created_at !== null
            && $this->created_at->lte(now()->subSeconds(self::STALE_AFTER_SECONDS));
    }

    /**
     * Safety net for a worker that died or was killed without calling failed():
     * marks this user's long-pending questions on the rig as failed.
     */
    public static function expireStale(int $userId, string $rigId): void
    {
        self::query()
            ->where('user_id', $userId)
            ->where('rig_id', $rigId)
            ->where('status', 'pending')
            ->where('created_at', '<=', now()->subSeconds(self::STALE_AFTER_SECONDS))
            ->get()
            ->each->markTooSlow();
    }

    /** Keep the progress id for this question, and who asked it, so a reload can poll again. */
    public function rememberRequestId(string $requestId): void
    {
        Cache::put('chat:message-request:'.$this->id, $requestId, self::REQUEST_ID_TTL);
        Cache::put('chat:request-owner:'.$requestId, $this->user_id, self::REQUEST_ID_TTL);
        Cache::put('chat:request-message:'.$requestId, $this->id, self::REQUEST_ID_TTL);
    }

    public static function forRequestId(string $requestId): ?self
    {
        $id = Cache::get('chat:request-message:'.$requestId);

        return $id === null ? null : self::find($id);
    }

    public function requestId(): ?string
    {
        return Cache::get('chat:message-request:'.$this->id);
    }

    public static function requestOwner(string $requestId): ?int
    {
        $owner = Cache::get('chat:request-owner:'.$requestId);

        return $owner === null ? null : (int) $owner;
    }

    /** @return BelongsTo<User, $this> */
    public function user(): BelongsTo
    {
        return $this->belongsTo(User::class);
    }

    /** @return BelongsTo<ChatConversation, $this> */
    public function conversation(): BelongsTo
    {
        return $this->belongsTo(ChatConversation::class, 'conversation_id');
    }

    /**
     * The message as the browser sees it. Technician notes go only to roles allowed to read
     * them; the viewer defaults to the user who asked.
     *
     * @return array<string, mixed>
     */
    public function toClient(?User $viewer = null): array
    {
        $viewer ??= $this->user;

        $hasImage = filled($this->image_path) && filled($this->image_mime);

        return [
            'id' => $this->id,
            'rig_id' => $this->rig_id,
            'plc_id' => $this->plc_id,
            'answer_role' => $this->answer_role,
            'response_mode' => $this->response_mode,
            'question' => $this->question,
            'has_image' => $hasImage,
            // The image route only serves the conversation's owner.
            'image_url' => $hasImage && (int) $viewer?->id === $this->user_id
                ? route('rigs.chat.image', ['rig' => $this->rig_id, 'message' => $this->id])
                : null,
            'answer' => $this->answer,
            'conversation_id' => $this->conversation_id,
            'tech_notes' => $viewer?->canSeeTechNotes() ? $this->tech_notes : null,
            'status' => $this->status,
            // Only the asker polls progress, and only while the answer is pending.
            'request_id' => $this->status === 'pending' && (int) $viewer?->id === $this->user_id
                ? $this->requestId()
                : null,
            'model' => $this->model,
            'latency_ms' => $this->latency_ms,
            'live_time' => $this->live_time,
            'created_at' => $this->created_at?->toIso8601String(),
        ];
    }
}
