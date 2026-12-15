<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Attributes\Fillable;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\BelongsTo;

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
 * @property string|null $answer
 * @property string|null $tech_notes
 * @property string $status
 * @property string|null $model
 * @property int|null $latency_ms
 * @property string|null $live_time
 */
#[Fillable(['user_id', 'rig_id', 'plc_id', 'answer_role', 'response_mode', 'conversation_id', 'question', 'answer', 'tech_notes', 'status', 'model', 'latency_ms', 'live_time'])]
class ChatMessage extends Model
{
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

        return [
            'id' => $this->id,
            'rig_id' => $this->rig_id,
            'plc_id' => $this->plc_id,
            'answer_role' => $this->answer_role,
            'response_mode' => $this->response_mode,
            'question' => $this->question,
            'answer' => $this->answer,
            'conversation_id' => $this->conversation_id,
            'tech_notes' => $viewer?->canSeeTechNotes() ? $this->tech_notes : null,
            'status' => $this->status,
            'model' => $this->model,
            'latency_ms' => $this->latency_ms,
            'live_time' => $this->live_time,
            'created_at' => $this->created_at?->toIso8601String(),
        ];
    }
}
