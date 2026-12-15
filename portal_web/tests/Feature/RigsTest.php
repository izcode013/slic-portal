<?php

namespace Tests\Feature;

use App\Jobs\AskSlicbot;
use App\Models\ChatMessage;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Http;
use Illuminate\Support\Facades\Queue;
use Inertia\Testing\AssertableInertia as Assert;
use Tests\TestCase;

class RigsTest extends TestCase
{
    use RefreshDatabase;

    private array $rig = [
        'id' => 'PH 01',
        'name' => 'PH 01',
        'site' => 'North pit',
        'status' => 'Online',
        'plc_online' => 1,
        'plc_total' => 1,
        'plcs' => [[
            'id' => 'plc-1', 'rig_id' => 'PH 01', 'name' => 'Main PLC', 'host' => '10.0.0.5',
            'opc_url' => 'opc.tcp://10.0.0.5:4840', 'notes' => '', 'online' => true,
            'latency_ms' => 3, 'checked_at' => null, 'uptime_label' => '2 d', 'uptime_seconds' => 172800,
        ]],
    ];

    protected function setUp(): void
    {
        parent::setUp();

        $this->withoutVite();
        config(['services.slic.url' => 'http://slic.test', 'services.slic.token' => 'test-token']);
        $summary = ['rigs_online' => 1, 'rigs_total' => 1, 'plcs_online' => 1, 'plcs_total' => 1, 'questions_today' => 0];
        Http::fake([
            'slic.test/rigs/*' => Http::response($this->rig),
            'slic.test/rigs*' => Http::response(['rigs' => [$this->rig], 'summary' => $summary, 'checked_at' => now()->toIso8601String()]),
            'slic.test/knowledge/doc-1/file' => Http::response('%PDF-1.4 test', 200, [
                'Content-Type' => 'application/pdf',
                'Content-Disposition' => 'attachment; filename="Pump manual.pdf"',
            ]),
            'slic.test/knowledge*' => Http::response(['docs' => []]),
        ]);
    }

    public function test_guests_are_redirected_to_the_login_page()
    {
        $this->get(route('rigs.index'))->assertRedirect(route('login'));
    }

    public function test_technicians_see_the_rigs()
    {
        $this->actingAs(User::factory()->create());

        $this->get(route('rigs.index'))
            ->assertOk()
            ->assertInertia(fn (Assert $page) => $page
                ->component('rigs/index')
                ->where('rigsStatus.rigs.0.id', 'PH 01')
                ->where('summary.rigs_online', 1));

        Http::assertSent(fn ($request) => $request->hasHeader('X-Slic-Token', 'test-token'));
    }

    public function test_drillers_are_signed_out_of_the_portal()
    {
        $this->actingAs(User::factory()->create(['role' => 'Driller']));

        $this->get(route('rigs.index'))->assertRedirect(route('login'));
        $this->assertGuest();
    }

    public function test_rig_page_and_chat_tab_render()
    {
        $this->actingAs(User::factory()->create());

        $this->get('/rigs/PH%2001')
            ->assertOk()
            ->assertInertia(fn (Assert $page) => $page
                ->component('rigs/show')
                ->where('rig.id', 'PH 01')
                ->where('tab', 'overview')
                ->where('channel', 'rig.PH_01'));

        $this->get('/rigs/PH%2001/chat')
            ->assertOk()
            ->assertInertia(fn (Assert $page) => $page->where('tab', 'chat'));

        $this->get('/rigs/PH%2001/nope')->assertNotFound();
    }

    public function test_knowledge_files_open_inline_or_download()
    {
        $this->actingAs(User::factory()->create());

        $this->get('/knowledge/doc-1')
            ->assertOk()
            ->assertHeader('Content-Type', 'application/pdf')
            ->assertHeader('Content-Disposition', 'inline; filename="Pump manual.pdf"');

        $this->get('/knowledge/doc-1?download=1')
            ->assertHeader('Content-Disposition', 'attachment; filename="Pump manual.pdf"');
    }

    public function test_asking_slicbot_queues_the_question()
    {
        Queue::fake();
        $user = User::factory()->create();

        $this->actingAs($user)
            ->postJson('/rigs/PH%2001/chat', [
                'question' => 'Why is the pump tripping?',
                'role' => 'Driller',
                'response_mode' => 'responsive',
            ])
            ->assertAccepted()
            ->assertJsonPath('message.status', 'pending')
            ->assertJsonPath('message.rig_id', 'PH 01')
            ->assertJsonPath('message.answer_role', 'Driller')
            ->assertJsonPath('message.response_mode', 'responsive');

        Queue::assertPushed(AskSlicbot::class);
        $this->assertSame(1, ChatMessage::where('user_id', $user->id)->count());
    }
}
