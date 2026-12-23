<?php

namespace Tests\Feature;

use App\Http\Controllers\ChatController;
use App\Jobs\AskSlicbot;
use App\Models\ChatConversation;
use App\Models\ChatMessage;
use App\Models\User;
use App\Services\SlicApi;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Http\Client\Request;
use Illuminate\Support\Facades\Http;
use Illuminate\Support\Facades\Queue;
use Illuminate\Support\Facades\Storage;
use Tests\TestCase;

class ChatImageTest extends TestCase
{
    use RefreshDatabase;

    private const RIG = '/rigs/PH%2001';

    /** 1x1 PNG. */
    private const PNG = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==';

    protected function setUp(): void
    {
        parent::setUp();

        Queue::fake();
        Storage::fake('local');
        config(['services.slic.url' => 'http://slic.test', 'services.slic.token' => 'test-token']);
        $rig = ['id' => 'PH 01', 'name' => 'PH 01', 'site' => '', 'status' => 'Online', 'plc_online' => 0, 'plc_total' => 0, 'plcs' => []];
        Http::fake([
            'slic.test/rigs/*' => Http::response($rig),
            'slic.test/rigs*' => Http::response(['rigs' => [$rig], 'summary' => [], 'checked_at' => now()->toIso8601String()]),
            'slic.test/chat/ask' => Http::response(['answer' => 'A gauge.', 'status' => 'answered']),
        ]);
    }

    private function ask(User $user, array $body)
    {
        return $this->actingAs($user)->postJson(self::RIG.'/chat', $body);
    }

    public function test_valid_image_is_stored_privately_and_linked_to_the_message()
    {
        $user = User::factory()->create();

        $res = $this->ask($user, ['question' => 'What is this gauge?', 'image' => self::PNG])
            ->assertAccepted()
            ->assertJsonPath('message.has_image', true);

        $message = ChatMessage::sole();
        $this->assertSame('image/png', $message->image_mime);
        $this->assertStringStartsWith(ChatController::IMAGE_DIR.'/', $message->image_path);
        $this->assertStringEndsWith('.png', $message->image_path);
        Storage::disk('local')->assertExists($message->image_path);
        $this->assertSame(base64_decode(self::PNG), Storage::disk('local')->get($message->image_path));
        $this->assertStringContainsString('/chat/messages/'.$message->id.'/image', $res->json('message.image_url'));
        Queue::assertPushed(AskSlicbot::class);
    }

    public function test_empty_text_with_an_image_is_accepted()
    {
        $user = User::factory()->create();

        $this->ask($user, ['question' => '', 'image' => self::PNG])->assertAccepted();

        $message = ChatMessage::sole();
        $this->assertSame('', $message->question);
        $this->assertNotNull($message->image_path);
        $this->assertSame('Picture', ChatConversation::sole()->title);
    }

    public function test_empty_text_without_an_image_is_refused()
    {
        $this->ask(User::factory()->create(), ['question' => ''])
            ->assertJsonValidationErrors('question');
    }

    public function test_text_file_renamed_to_png_is_refused()
    {
        $user = User::factory()->create();

        // Contents of notes.png: plain text, whatever the name says.
        $this->ask($user, ['question' => 'Look', 'image' => base64_encode("pump 1 tripped at 03:10\n")])
            ->assertJsonValidationErrors('image');

        $this->assertSame(0, ChatMessage::count());
        $this->assertSame([], Storage::disk('local')->allFiles());
    }

    public function test_damaged_png_is_refused()
    {
        $bytes = substr(base64_decode(self::PNG), 0, 20);

        $this->ask(User::factory()->create(), ['question' => 'Look', 'image' => base64_encode($bytes)])
            ->assertJsonValidationErrors('image');
    }

    public function test_svg_is_refused()
    {
        $svg = '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>';

        $this->ask(User::factory()->create(), ['question' => 'Look', 'image' => base64_encode($svg)])
            ->assertJsonValidationErrors('image');
    }

    public function test_oversized_image_is_refused()
    {
        $bytes = base64_decode(self::PNG).str_repeat("\0", ChatController::IMAGE_MAX_BYTES);

        $this->ask(User::factory()->create(), ['question' => 'Look', 'image' => base64_encode($bytes)])
            ->assertJsonValidationErrors(['image' => 'Image too large']);

        $this->assertSame(0, ChatMessage::count());
    }

    public function test_only_the_owner_can_open_the_image()
    {
        $owner = User::factory()->create();
        $this->ask($owner, ['question' => 'Gauge?', 'image' => self::PNG])->assertAccepted();
        $message = ChatMessage::sole();
        $url = self::RIG.'/chat/messages/'.$message->id.'/image';

        $this->actingAs($owner)->get($url)
            ->assertOk()
            ->assertHeader('Content-Type', 'image/png')
            ->assertHeader('X-Content-Type-Options', 'nosniff');

        $this->actingAs(User::factory()->create())->get($url)->assertForbidden();
        $this->actingAs(User::factory()->create(['role' => 'Admin']))->get($url)->assertForbidden();
        $this->actingAs($owner)->get('/rigs/OTHER/chat/messages/'.$message->id.'/image')->assertForbidden();
        auth()->logout();
        $this->get($url)->assertRedirect();
    }

    public function test_removing_from_history_deletes_the_image()
    {
        $user = User::factory()->create();
        $this->ask($user, ['question' => 'Gauge?', 'image' => self::PNG])->assertAccepted();
        $message = ChatMessage::sole();
        $path = $message->image_path;

        $this->actingAs($user)
            ->deleteJson(self::RIG.'/chat/conversations/'.$message->conversation_id)
            ->assertOk();

        Storage::disk('local')->assertMissing($path);
        $this->assertNull($message->fresh()->image_path);
    }

    public function test_deleting_a_message_deletes_the_image()
    {
        $user = User::factory()->create();
        $this->ask($user, ['question' => 'Gauge?', 'image' => self::PNG])->assertAccepted();
        $message = ChatMessage::sole();
        $path = $message->image_path;

        $message->delete();

        Storage::disk('local')->assertMissing($path);
    }

    public function test_job_sends_raw_base64_and_mime_to_the_api()
    {
        $user = User::factory()->create();
        $this->ask($user, ['question' => '', 'image' => 'data:image/png;base64,'.self::PNG])->assertAccepted();

        (new AskSlicbot(ChatMessage::sole()))->handle(app(SlicApi::class));

        Http::assertSent(fn (Request $r) => str_ends_with($r->url(), '/chat/ask')
            && $r['image_base64'] === self::PNG
            && $r['image_mime'] === 'image/png');
        $this->assertSame('answered', ChatMessage::sole()->status);
        $this->assertSame(1, (new AskSlicbot(ChatMessage::sole()))->tries);
    }

    public function test_api_client_normalises_image_jpg()
    {
        app(SlicApi::class)->ask(['question' => 'x', 'image_base64' => 'data:image/jpeg;base64,AAAA', 'image_mime' => 'image/jpg']);

        Http::assertSent(fn (Request $r) => str_ends_with($r->url(), '/chat/ask')
            && $r['image_base64'] === 'AAAA'
            && $r['image_mime'] === 'image/jpeg');
    }
}
