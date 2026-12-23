<?php

namespace Tests\Feature;

use App\Http\Controllers\ChatController;
use App\Jobs\AskSlicbot;
use App\Models\ChatMessage;
use App\Models\User;
use App\Services\SlicApi;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Http\Client\ConnectionException;
use Illuminate\Http\Client\Request;
use Illuminate\Support\Facades\Http;
use Illuminate\Support\Facades\Queue;
use Tests\TestCase;

class ChatProgressTest extends TestCase
{
    use RefreshDatabase;

    private const ID = '3f2b8c1e-9a4d-4e6f-8b21-0c5d7e9fa123';

    private const PROGRESS = [
        'known' => true,
        'done' => false,
        'elapsed_s' => 4.2,
        'steps' => [
            ['t' => 0.2, 'text' => 'Reading your question'],
            ['t' => 1.1, 'text' => 'Looking up in the program: M439.5, DWJoystickUpSW'],
        ],
    ];

    protected function setUp(): void
    {
        parent::setUp();

        Queue::fake();
        config(['services.slic.url' => 'http://slic.test', 'services.slic.token' => 'test-token']);
    }

    /** @param  mixed  $progress  What the API's progress endpoint does in this test. */
    private function fakeApi(mixed $progress = null): void
    {
        $rig = ['id' => 'PH 01', 'name' => 'PH 01', 'site' => '', 'status' => 'Online', 'plc_online' => 0, 'plc_total' => 0, 'plcs' => []];
        Http::fake([
            'slic.test/chat/progress/*' => $progress ?? Http::response(self::PROGRESS),
            'slic.test/rigs/*' => Http::response($rig),
            'slic.test/rigs*' => Http::response(['rigs' => [$rig], 'summary' => [], 'checked_at' => now()->toIso8601String()]),
            'slic.test/chat/ask' => Http::response(['answer' => 'Done.', 'status' => 'answered']),
        ]);
    }

    private function askAs(User $user): ChatMessage
    {
        $this->actingAs($user)
            ->postJson('/rigs/PH%2001/chat', ['question' => 'Why is the drawworks stopped?', 'request_id' => self::ID])
            ->assertAccepted()
            ->assertJsonPath('message.request_id', self::ID);

        return ChatMessage::sole();
    }

    public function test_guests_cannot_read_progress()
    {
        $this->fakeApi();
        $this->getJson('/chat/progress/'.self::ID)->assertUnauthorized();
        Http::assertNotSent(fn (Request $r) => str_contains($r->url(), '/chat/progress/'));
    }

    public function test_request_id_format_is_validated()
    {
        $this->fakeApi();
        $user = User::factory()->create();

        foreach (['short', str_repeat('a', 65), 'bad.id.with.dots', 'has%20space'] as $bad) {
            $this->actingAs($user)->getJson('/chat/progress/'.$bad)->assertUnprocessable();
        }
        $this->actingAs($user)
            ->postJson('/rigs/PH%2001/chat', ['question' => 'x', 'request_id' => 'no spaces allowed'])
            ->assertJsonValidationErrors('request_id');
        Http::assertNotSent(fn (Request $r) => str_contains($r->url(), '/chat/progress/'));
    }

    public function test_api_progress_is_passed_through_unchanged_to_the_asker()
    {
        $this->fakeApi();
        $user = User::factory()->create();
        $this->askAs($user);

        $res = $this->actingAs($user)->getJson('/chat/progress/'.self::ID)->assertOk();

        $this->assertSame(self::PROGRESS, $res->json());
        Http::assertSent(fn (Request $r) => $r->url() === 'http://slic.test/chat/progress/'.self::ID);
    }

    public function test_another_user_gets_the_empty_result()
    {
        $this->fakeApi();
        $this->askAs(User::factory()->create());

        $this->actingAs(User::factory()->create())
            ->getJson('/chat/progress/'.self::ID)
            ->assertOk()
            ->assertExactJson(ChatController::EMPTY_PROGRESS);
    }

    public function test_api_down_gives_the_empty_result_not_an_error()
    {
        $this->fakeApi(fn () => throw new ConnectionException('Connection refused'));
        $user = User::factory()->create();
        $this->askAs($user);

        $this->actingAs($user)
            ->getJson('/chat/progress/'.self::ID)
            ->assertOk()
            ->assertExactJson(ChatController::EMPTY_PROGRESS);
    }

    public function test_api_error_status_gives_the_empty_result()
    {
        $this->fakeApi(Http::response(['detail' => 'boom'], 500));
        $user = User::factory()->create();
        $this->askAs($user);

        $this->actingAs($user)
            ->getJson('/chat/progress/'.self::ID)
            ->assertOk()
            ->assertExactJson(ChatController::EMPTY_PROGRESS);
    }

    public function test_the_job_sends_the_request_id_to_the_api()
    {
        $this->fakeApi();
        $message = $this->askAs(User::factory()->create());
        Queue::assertPushed(AskSlicbot::class, fn (AskSlicbot $job) => $job->requestId === self::ID);

        (new AskSlicbot($message, self::ID))->handle(app(SlicApi::class));

        Http::assertSent(fn (Request $r) => str_ends_with($r->url(), '/chat/ask') && $r['request_id'] === self::ID);
        $this->assertNull(ChatMessage::sole()->toClient()['request_id']);
    }
}
