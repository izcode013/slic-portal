<?php

use App\Http\Controllers\ChatController;
use App\Http\Controllers\KnowledgeController;
use App\Http\Controllers\RigController;
use App\Http\Middleware\EnsurePortalRole;
use Illuminate\Support\Facades\Route;

Route::get('/', fn () => redirect()->route(auth()->check() ? 'rigs.index' : 'login'))->name('home');

Route::middleware(['auth', EnsurePortalRole::class])->group(function () {
    Route::get('rigs', [RigController::class, 'index'])->name('rigs.index');
    Route::get('rigs/{rig}/{tab?}', [RigController::class, 'show'])
        ->where('tab', 'overview|plcs|chat')
        ->name('rigs.show');
    Route::post('rigs/{rig}/live', [RigController::class, 'live'])->name('rigs.live');
    Route::post('rigs/{rig}/watch', [RigController::class, 'watch'])->name('rigs.watch');
    Route::get('rigs/{rig}/plcs/{plc}/ladder', [RigController::class, 'ladder'])->name('rigs.ladder');
    Route::post('rigs/{rig}/plcs/{plc}/program/refresh', [RigController::class, 'refreshProgram'])
        ->middleware('throttle:6,1')
        ->name('rigs.program.refresh');
    Route::get('rigs/{rig}/plcs/{plc}/program-tags', [RigController::class, 'programTags'])->name('rigs.program-tags');
    Route::get('rigs/{rig}/plcs/{plc}/program-tags.csv', [RigController::class, 'programTagsCsv'])->name('rigs.program-tags-csv');
    Route::post('rigs/{rig}/chat', [ChatController::class, 'store'])->name('rigs.chat.store');
    Route::delete('rigs/{rig}/chat', [ChatController::class, 'clear'])->name('rigs.chat.clear');
    Route::get('rigs/{rig}/chat/conversations', [ChatController::class, 'conversations'])->name('rigs.chat.conversations.index');
    Route::get('rigs/{rig}/chat/conversations/{conversation}', [ChatController::class, 'conversation'])->name('rigs.chat.conversations.show');
    Route::delete('rigs/{rig}/chat/conversations/{conversation}', [ChatController::class, 'destroyConversation'])->name('rigs.chat.conversations.destroy');
    Route::get('knowledge/{doc}', [KnowledgeController::class, 'file'])->name('knowledge.file');

    // The starter kit's settings pages link back here.
    Route::redirect('dashboard', '/rigs')->name('dashboard');
});

require __DIR__.'/settings.php';
require __DIR__.'/admin.php';
