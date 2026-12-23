<?php

namespace Tests\Feature;

use App\Events\ChatMessageUpdated;
use App\Jobs\AskSlicbot;
use App\Models\ChatConversation;
use App\Models\ChatMessage;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Queue\TimeoutExceededException;
use Illuminate\Support\Facades\Event;
use Illuminate\Support\Facades\Http;
use Tests\TestCase;

class ChatTimeoutTest extends TestCase
{
    use RefreshDatabase;

    private const RIG = 'PH 01';

    protected function setUp(): void
    {
        parent::setUp();

        Event::fake([ChatMessageUpdated::class]);
        config(['services.slic.url' => 'http://slic.test', 'services.slic.token' => 'test-token']);
        Http::fake(['slic.test/chat/progress/*' => Http::response(['known' => true, 'done' => false, 'elapsed_s' => 1, 'steps' => []])]);
    }

    private function pending(User $user, int $ageSeconds, string $status = 'pending'): ChatMessage
    {
        $conversation = ChatConversation::firstOrCreate(
            ['user_id' => $user->id, 'rig_id' => self::RIG],
            ['id' => ChatConversation::newId(), 'title' => 'Drawworks'],
        );
        $message = ChatMessage::create([
            'user_id' => $user->id,
            'rig_id' => self::RIG,
            'conversation_id' => $conversation->id,
            'question' => 'Why is the drawworks stopped?',
            'status' => $status,
        ]);
        $message->forceFill(['created_at' => now()->subSeconds($ageSeconds)])->saveQuietly();

        return $message->fresh();
    }

    public function test_job_limits_leave_room_for_the_api_and_never_retry()
    {
        $job = new AskSlicbot(new ChatMessage);

        $this->assertSame(330, $job->timeout);
        $this->assertSame(1, $job->tries);
        $this->assertTrue($job->failOnTimeout);
        $this->assertGreaterThanOrEqual(400, config('queue.connections.database.retry_after'));
        $this->assertGreaterThan($job->timeout, config('queue.connections.database.retry_after'));
        $this->assertLessThan(ChatMessage::STALE_AFTER_SECONDS, $job->timeout);
    }

    public function test_failed_handler_marks_a_pending_question_as_too_slow()
    {
        $message = $this->pending(User::factory()->create(), 30);

        (new AskSlicbot($message))->failed(new TimeoutExceededException('AskSlicbot has timed out.'));

        $message->refresh();
        $this->assertSame('error', $message->status);
        $this->assertSame('SlicBot took too long to answer. Please try again.', $message->answer);
        Event::assertDispatched(ChatMessageUpdated::class, fn ($e) => $e->message->is($message));
    }

    public function test_failed_handler_keeps_answered_and_cancelled_questions()
    {
        $user = User::factory()->create();
        $answered = $this->pending($user, 30, 'answered');
        $answered->forceFill(['answer' => 'The joystick is not enabled.'])->save();
        $cancelled = $this->pending($user, 30, 'cancelled');

        (new AskSlicbot($answered))->failed(null);
        (new AskSlicbot($cancelled))->failed(null);

        $this->assertSame('answered', $answered->fresh()->status);
        $this->assertSame('The joystick is not enabled.', $answered->fresh()->answer);
        $this->assertSame('cancelled', $cancelled->fresh()->status);
        Event::assertNotDispatched(ChatMessageUpdated::class);
    }

    public function test_question_pending_over_six_minutes_fails_when_the_chat_loads()
    {
        $user = User::factory()->create();
        $old = $this->pending($user, 6 * 60 + 5);
        $recent = $this->pending($user, 5 * 60);

        $res = $this->actingAs($user)
            ->getJson('/rigs/PH%2001/chat/conversations/'.$old->conversation_id)
            ->assertOk();

        $this->assertSame('error', $old->fresh()->status);
        $this->assertSame(ChatMessage::TOO_SLOW_MESSAGE, $old->fresh()->answer);
        $this->assertSame('pending', $recent->fresh()->status);
        $this->assertSame(['error', 'pending'], collect($res->json('messages'))->pluck('status')->all());
    }

    public function test_question_pending_over_six_minutes_fails_when_the_card_polls()
    {
        $user = User::factory()->create();
        $old = $this->pending($user, 6 * 60 + 5);
        $old->rememberRequestId('req-stale-0001');

        $this->actingAs($user)
            ->getJson('/chat/progress/req-stale-0001')
            ->assertOk()
            ->assertJsonPath('done', true)
            ->assertJsonPath('message.status', 'error')
            ->assertJsonPath('message.answer', ChatMessage::TOO_SLOW_MESSAGE)
            ->assertJsonPath('message.request_id', null);

        $this->assertSame('error', $old->fresh()->status);
        Http::assertNothingSent();
    }

    public function test_recent_pending_question_still_polls_the_api()
    {
        $user = User::factory()->create();
        $this->pending($user, 60)->rememberRequestId('req-fresh-0001');

        $this->actingAs($user)
            ->getJson('/chat/progress/req-fresh-0001')
            ->assertOk()
            ->assertJsonPath('done', false)
            ->assertJsonMissingPath('message');
    }
}
