<?php

namespace App\Jobs;

use App\Events\ChatMessageUpdated;
use App\Models\ChatMessage;
use App\Services\SlicApi;
use Illuminate\Contracts\Queue\ShouldQueue;
use Illuminate\Foundation\Queue\Queueable;
use Throwable;

/** Ask SlicBot off the request thread; the answer arrives over the user's websocket channel. */
class AskSlicbot implements ShouldQueue
{
    use Queueable;

    public int $tries = 1;

    public int $timeout = 240;

    public function __construct(public ChatMessage $message) {}

    public function handle(SlicApi $api): void
    {
        $msg = $this->message;
        $user = $msg->user;

        // Last few answered turns of this conversation, oldest first.
        $history = ChatMessage::query()
            ->where('user_id', $msg->user_id)
            ->where('rig_id', $msg->rig_id)
            ->where('conversation_id', $msg->conversation_id)
            ->where('id', '<', $msg->id)
            ->where('status', 'answered')
            ->latest('id')
            ->limit(6)
            ->get()
            ->reverse()
            ->map(fn (ChatMessage $m) => ['q' => $m->question, 'a' => (string) $m->answer, 'tech_notes' => (string) $m->tech_notes])
            ->values()
            ->all();

        try {
            $res = $api->ask([
                'question' => $msg->question,
                'role' => $msg->answer_role ?: $user->role,
                'response_mode' => $msg->response_mode ?: 'non_responsive',
                'user_name' => $user->username,
                'conversation_id' => $msg->conversation_id,
                'history' => $history,
                'rig_id' => $msg->rig_id,
                'plc_id' => $msg->plc_id,
            ]);
            $msg->fill([
                'answer' => $res['answer'] ?? '',
                'tech_notes' => $res['tech_notes'] ?? '',
                'status' => $res['status'] ?? 'answered',
                'model' => $res['model'] ?? null,
                'latency_ms' => $res['latency_ms'] ?? null,
                'live_time' => $res['live_time'] ?? null,
            ]);
        } catch (Throwable $e) {
            report($e);
            $msg->fill(['status' => 'error', 'answer' => 'SlicBot could not answer right now. Please try again.']);
        }

        $msg->save();
        ChatMessageUpdated::dispatch($msg);
    }

    public function failed(?Throwable $e): void
    {
        $this->message->fill(['status' => 'error', 'answer' => 'SlicBot could not answer right now. Please try again.'])->save();
        ChatMessageUpdated::dispatch($this->message);
    }
}
