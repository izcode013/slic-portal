<?php

namespace App\Jobs;

use App\Events\ChatMessageUpdated;
use App\Models\ChatMessage;
use App\Services\SlicApi;
use Illuminate\Contracts\Queue\ShouldQueue;
use Illuminate\Foundation\Queue\Queueable;
use Illuminate\Support\Facades\Storage;
use Throwable;

/** Ask SlicBot off the request thread; the answer arrives over the user's websocket channel. */
class AskSlicbot implements ShouldQueue
{
    use Queueable;

    public const TIMEOUT_MESSAGE = ChatMessage::TOO_SLOW_MESSAGE;

    /** Never retried: a retry would re-send the attached picture to the AI. */
    public int $tries = 1;

    /**
     * Above the API's own 300 s AI limit (SlicApi waits 320 s); under queue:listen
     * --timeout (340) and DB_QUEUE_RETRY_AFTER (400).
     */
    public int $timeout = 330;

    /** A timed-out ask goes straight to failed() instead of waiting for retry_after. */
    public bool $failOnTimeout = true;

    /** @param  string|null  $requestId  Lets the browser follow the API's progress steps. */
    public function __construct(public ChatMessage $message, public ?string $requestId = null) {}

    public function handle(SlicApi $api): void
    {
        $msg = $this->message->fresh();
        if ($msg === null || $msg->status === 'cancelled') {
            return;
        }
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
            $payload = [
                'question' => $msg->question,
                'role' => $msg->answer_role ?: $user->role,
                'response_mode' => $msg->response_mode ?: 'non_responsive',
                'user_name' => $user->username,
                'conversation_id' => $msg->conversation_id,
                'history' => $history,
                'rig_id' => $msg->rig_id,
                'plc_id' => $msg->plc_id,
            ];
            if ($this->requestId !== null) {
                $payload['request_id'] = $this->requestId;
            }
            $disk = Storage::disk('local');
            if ($msg->image_path !== null && $msg->image_mime !== null && $disk->exists($msg->image_path)) {
                $payload['image_base64'] = base64_encode((string) $disk->get($msg->image_path));
                $payload['image_mime'] = $msg->image_mime;
            }
            $res = $api->ask($payload);
            // User may have pressed Stop while the API was still working.
            $msg->refresh();
            if ($msg->status === 'cancelled') {
                return;
            }
            // Keep a late API success even if failed() already stamped a timeout error.
            $msg->fill([
                'answer' => $res['answer'] ?? '',
                'tech_notes' => $res['tech_notes'] ?? '',
                'status' => $res['status'] ?? 'answered',
                'model' => $res['model'] ?? null,
                'latency_ms' => $res['latency_ms'] ?? null,
                'live_time' => $res['live_time'] ?? null,
            ]);
        } catch (Throwable $e) {
            $msg->refresh();
            if ($msg->status === 'cancelled') {
                return;
            }
            if (in_array($msg->status, ['answered', 'no_ai'], true) && filled($msg->answer)) {
                return;
            }
            report($e);
            $slow = str_contains(strtolower($e->getMessage()), 'timed out')
                || str_contains(strtolower($e->getMessage()), 'timeout');
            $msg->fill([
                'status' => 'error',
                'answer' => $slow
                    ? self::TIMEOUT_MESSAGE
                    : 'SlicBot could not answer right now. Please try again.',
            ]);
        }

        $msg->save();
        ChatMessageUpdated::dispatch($msg);
    }

    /** Runs when the job fails or times out, so the question never stays pending. */
    public function failed(?Throwable $e): void
    {
        $msg = $this->message->fresh();
        if ($msg === null || $msg->status !== 'pending') {
            // Cancelled, answered, or already marked failed (also covers a late write racing this hook).
            return;
        }
        $msg->markTooSlow();
    }
}
