<?php

namespace Tests\Feature;

use App\Models\ChatConversation;
use App\Models\ChatMessage;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Http;
use Illuminate\Support\Facades\Queue;
use Illuminate\Support\Str;
use Inertia\Testing\AssertableInertia as Assert;
use Tests\TestCase;

class ChatHistoryTest extends TestCase
{
    use RefreshDatabase;

    private const RIG = '/rigs/PH%2001';

    protected function setUp(): void
    {
        parent::setUp();

        $this->withoutVite();
        Queue::fake();
        config(['services.slic.url' => 'http://slic.test', 'services.slic.token' => 'test-token']);
        $rig = ['id' => 'PH 01', 'name' => 'PH 01', 'site' => '', 'status' => 'Online', 'plc_online' => 0, 'plc_total' => 0, 'plcs' => []];
        Http::fake([
            'slic.test/rigs/*' => Http::response($rig),
            'slic.test/rigs*' => Http::response(['rigs' => [$rig], 'summary' => [], 'checked_at' => now()->toIso8601String()]),
            'slic.test/knowledge*' => Http::response(['docs' => []]),
        ]);
    }

    private function conversation(User $user, string $question, string $rig = 'PH 01', string $role = 'Technician'): ChatConversation
    {
        $conversation = ChatConversation::create([
            'id' => (string) Str::uuid(),
            'user_id' => $user->id,
            'rig_id' => $rig,
            'title' => ChatConversation::titleFor($question),
        ]);
        ChatMessage::create([
            'user_id' => $user->id,
            'rig_id' => $rig,
            'conversation_id' => $conversation->id,
            'answer_role' => $role,
            'question' => $question,
            'answer' => 'Answer',
            'tech_notes' => 'TP1_CNTRL Network 6',
            'status' => 'answered',
        ]);

        return $conversation;
    }

    public function test_first_question_gets_a_new_conversation_with_a_title()
    {
        $user = User::factory()->create();
        $question = str_repeat('Why is pump one not starting today ', 4);

        $id = $this->actingAs($user)
            ->postJson(self::RIG.'/chat', ['question' => $question])
            ->assertAccepted()
            ->json('message.conversation_id');

        $this->assertTrue(Str::isUuid($id));
        $conversation = ChatConversation::findOrFail($id);
        $this->assertSame(60, mb_strlen($conversation->title));
        $this->assertStringStartsWith('Why is pump one not starting today', $conversation->title);

        // The next question continues the same conversation.
        $this->postJson(self::RIG.'/chat', ['question' => 'And pump two?'])
            ->assertJsonPath('message.conversation_id', $id);
        $this->assertSame(2, ChatMessage::where('conversation_id', $id)->count());
    }

    public function test_new_conversation_keeps_old_messages_and_starts_a_new_id()
    {
        $user = User::factory()->create();
        $old = $this->conversation($user, 'Is the tank full?');

        $newId = $this->actingAs($user)
            ->deleteJson(self::RIG.'/chat')
            ->assertOk()
            ->json('conversation_id');

        $this->assertNotSame($old->id, $newId);
        $this->assertSame(1, ChatMessage::where('conversation_id', $old->id)->count());

        $this->postJson(self::RIG.'/chat', ['question' => 'Pump speed?'])
            ->assertJsonPath('message.conversation_id', $newId);

        $this->get(self::RIG.'/chat')
            ->assertInertia(fn (Assert $page) => $page
                ->where('conversationId', $newId)
                ->has('messages', 1)
                ->where('messages.0.question', 'Pump speed?'));
    }

    public function test_users_see_only_their_own_conversations()
    {
        $me = User::factory()->create();
        $other = User::factory()->create();
        $mine = $this->conversation($me, 'My question');
        $theirs = $this->conversation($other, 'Their question');
        $this->conversation($me, 'Other rig', 'PH 02');

        $this->actingAs($me)
            ->getJson(self::RIG.'/chat/conversations')
            ->assertOk()
            ->assertJsonCount(1, 'data')
            ->assertJsonPath('data.0.conversation_id', $mine->id)
            ->assertJsonPath('data.0.title', 'My question')
            ->assertJsonPath('data.0.message_count', 1)
            ->assertJsonPath('data.0.answer_role', 'Technician')
            ->assertJsonPath('data.0.user', null);

        $this->getJson(self::RIG.'/chat/conversations/'.$theirs->id)->assertNotFound();
        $this->postJson(self::RIG.'/chat', ['question' => 'x', 'conversation_id' => $theirs->id])->assertForbidden();

        $this->getJson(self::RIG.'/chat/conversations/'.$mine->id)
            ->assertOk()
            ->assertJsonPath('own', true)
            ->assertJsonPath('messages.0.question', 'My question')
            ->assertJsonPath('messages.0.tech_notes', 'TP1_CNTRL Network 6');
    }

    public function test_admins_see_every_users_conversations_with_names()
    {
        $admin = User::factory()->create(['role' => 'Admin']);
        $tech = User::factory()->create(['name' => 'Tech Tom']);
        $theirs = $this->conversation($tech, 'Why did it trip?');

        $this->actingAs($admin)
            ->getJson(self::RIG.'/chat/conversations')
            ->assertOk()
            ->assertJsonCount(1, 'data')
            ->assertJsonPath('data.0.user.name', 'Tech Tom')
            ->assertJsonPath('data.0.own', false);

        $this->getJson(self::RIG.'/chat/conversations/'.$theirs->id)
            ->assertOk()
            ->assertJsonPath('own', false)
            ->assertJsonPath('user.name', 'Tech Tom')
            ->assertJsonCount(1, 'messages');
    }

    public function test_search_filters_by_question_text()
    {
        $user = User::factory()->create();
        $this->conversation($user, 'Is the tank full?');
        $match = $this->conversation($user, 'Why is pump 1 off?');

        $this->actingAs($user)
            ->getJson(self::RIG.'/chat/conversations?search=pump')
            ->assertJsonCount(1, 'data')
            ->assertJsonPath('data.0.conversation_id', $match->id);
    }

    public function test_removing_a_conversation_hides_it_but_keeps_the_messages()
    {
        $user = User::factory()->create();
        $conversation = $this->conversation($user, 'Old question');

        $this->actingAs($user)
            ->deleteJson(self::RIG.'/chat/conversations/'.$conversation->id)
            ->assertOk();

        $this->getJson(self::RIG.'/chat/conversations')->assertJsonCount(0, 'data');
        $this->assertSoftDeleted($conversation);
        $this->assertSame(1, ChatMessage::where('conversation_id', $conversation->id)->count());
    }

    public function test_tech_notes_are_only_sent_to_roles_allowed_to_read_them()
    {
        $user = User::factory()->create(['role' => 'Driller']);
        $message = $this->conversation($user, 'Q')->messages()->first();

        $this->assertNull($message->toClient($user)['tech_notes']);
        $this->assertSame('TP1_CNTRL Network 6', $message->toClient(User::factory()->create())['tech_notes']);
    }

    public function test_stop_cancels_a_pending_question()
    {
        $user = User::factory()->create();
        $pending = $this->actingAs($user)
            ->postJson(self::RIG.'/chat', ['question' => 'Why is the pump tripping?'])
            ->assertAccepted()
            ->json('message');

        $this->postJson(self::RIG.'/chat/messages/'.$pending['id'].'/stop')
            ->assertOk()
            ->assertJsonPath('message.status', 'cancelled')
            ->assertJsonPath('message.answer', 'Stopped.');

        $this->assertSame('cancelled', ChatMessage::find($pending['id'])?->status);
    }

    public function test_stop_rejects_answered_questions_and_other_users()
    {
        $owner = User::factory()->create();
        $other = User::factory()->create();
        $answered = $this->conversation($owner, 'Already done')->messages()->first();

        $this->actingAs($owner)
            ->postJson(self::RIG.'/chat/messages/'.$answered->id.'/stop')
            ->assertStatus(409);

        $pendingId = $this->actingAs($owner)
            ->postJson(self::RIG.'/chat', ['question' => 'Still thinking?'])
            ->json('message.id');

        $this->actingAs($other)
            ->postJson(self::RIG.'/chat/messages/'.$pendingId.'/stop')
            ->assertForbidden();
    }
}
