<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Schema;
use Illuminate\Support\Str;

return new class extends Migration
{
    public function up(): void
    {
        Schema::create('chat_conversations', function (Blueprint $table) {
            // Same id as SLICBOT's question log uses for the conversation.
            $table->string('id', 64)->primary();
            $table->foreignId('user_id')->constrained()->cascadeOnDelete();
            $table->string('rig_id', 64);
            $table->string('title', 60);
            $table->timestamps();
            // Hidden from the history list; SLICBOT's question log keeps it.
            $table->softDeletes();
            $table->index(['rig_id', 'user_id', 'updated_at']);
        });

        Schema::table('chat_messages', function (Blueprint $table) {
            $table->index('conversation_id');
        });

        // Messages saved before conversations were tracked: one conversation per user and rig.
        $orphans = DB::table('chat_messages')->whereNull('conversation_id')
            ->select('user_id', 'rig_id')->distinct()->get();
        foreach ($orphans as $row) {
            DB::table('chat_messages')->whereNull('conversation_id')
                ->where('user_id', $row->user_id)->where('rig_id', $row->rig_id)
                ->update(['conversation_id' => (string) Str::uuid()]);
        }

        $groups = DB::table('chat_messages')
            ->selectRaw('conversation_id, user_id, rig_id, min(id) as first_id, min(created_at) as first_at, max(created_at) as last_at')
            ->groupBy('conversation_id', 'user_id', 'rig_id')
            ->get();
        foreach ($groups as $g) {
            if (DB::table('chat_conversations')->where('id', $g->conversation_id)->exists()) {
                continue;
            }
            DB::table('chat_conversations')->insert([
                'id' => $g->conversation_id,
                'user_id' => $g->user_id,
                'rig_id' => $g->rig_id,
                'title' => mb_substr(trim((string) DB::table('chat_messages')->where('id', $g->first_id)->value('question')), 0, 60),
                'created_at' => $g->first_at,
                'updated_at' => $g->last_at,
            ]);
        }
    }

    public function down(): void
    {
        Schema::table('chat_messages', function (Blueprint $table) {
            $table->dropIndex(['conversation_id']);
        });
        Schema::dropIfExists('chat_conversations');
    }
};
