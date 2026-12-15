<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        Schema::create('chat_messages', function (Blueprint $table) {
            $table->id();
            $table->foreignId('user_id')->constrained()->cascadeOnDelete();
            $table->string('rig_id', 64)->index();
            $table->string('plc_id', 64)->nullable();
            // Python-side conversation id, so SLICBOT's question log groups these together.
            $table->string('conversation_id', 64)->nullable();
            $table->string('question', 4000);
            $table->longText('answer')->nullable();
            $table->longText('tech_notes')->nullable();
            // pending -> answered | no_ai | error
            $table->string('status', 16)->default('pending');
            $table->string('model', 80)->nullable();
            $table->unsignedInteger('latency_ms')->nullable();
            $table->string('live_time', 40)->nullable();
            $table->timestamps();
            $table->index(['user_id', 'rig_id', 'id']);
        });
    }

    public function down(): void
    {
        Schema::dropIfExists('chat_messages');
    }
};
