<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        // No foreign key on user_id: rows must outlive the account and never be rewritten.
        Schema::create('audit_logs', function (Blueprint $table) {
            $table->id();
            $table->timestamp('at')->index();
            $table->unsignedBigInteger('user_id')->nullable()->index();
            $table->string('username', 120)->nullable()->index();
            $table->string('role', 32)->nullable();
            $table->string('ip_address', 45)->nullable();
            $table->string('action', 64)->index();
            $table->string('target', 255)->nullable();
            $table->json('details')->nullable();
            $table->string('result', 32)->default('ok');
        });
    }

    public function down(): void
    {
        Schema::dropIfExists('audit_logs');
    }
};
