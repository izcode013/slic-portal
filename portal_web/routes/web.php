<?php

use App\Http\Controllers\ChatController;
use App\Http\Controllers\KnowledgeController;
use App\Http\Controllers\RigController;
use App\Http\Controllers\TagNoteController;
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
    Route::get('rigs/{rig}/plcs/{plc}/tag-notes', [TagNoteController::class, 'index'])->name('rigs.tag-notes');
    Route::put('rigs/{rig}/plcs/{plc}/tag-notes', [TagNoteController::class, 'update'])
        ->middleware('throttle:60,1')
        ->name('rigs.tag-notes.update');
    Route::get('rigs/{rig}/plcs/{plc}/program/search', [RigController::class, 'programSearch'])->name('rigs.program.search');
    Route::get('rigs/{rig}/plcs/{plc}/live-values', [RigController::class, 'liveValues'])->name('rigs.live-values');
    Route::get('rigs/{rig}/plcs/{plc}/history', [RigController::class, 'history'])
        ->middleware('throttle:60,1')
        ->name('rigs.history');
    Route::get('rigs/{rig}/plcs/{plc}/history.csv', [RigController::class, 'historyCsv'])
        ->middleware('throttle:30,1')
        ->name('rigs.history-csv');
    Route::post('rigs/{rig}/plcs/{plc}/history/exported', [RigController::class, 'historyExported'])
        ->middleware('throttle:30,1')
        ->name('rigs.history-exported');
    Route::post('rigs/{rig}/plcs/{plc}/history/printed', [RigController::class, 'historyPrinted'])
        ->middleware('throttle:30,1')
        ->name('rigs.history-printed');
    Route::get('rigs/{rig}/plcs/{plc}/tag-history', [RigController::class, 'tagHistory'])->name('rigs.tag-history');
    Route::post('rigs/{rig}/chat', [ChatController::class, 'store'])->name('rigs.chat.store');
    Route::delete('rigs/{rig}/chat', [ChatController::class, 'clear'])->name('rigs.chat.clear');
    Route::post('rigs/{rig}/chat/messages/{message}/stop', [ChatController::class, 'stop'])
        ->middleware('throttle:30,1')
        ->name('rigs.chat.stop');
    Route::get('chat/progress/{requestId}', [ChatController::class, 'progress'])
        ->middleware('throttle:120,1')
        ->name('chat.progress');
    Route::get('rigs/{rig}/chat/messages/{message}/image', [ChatController::class, 'image'])->name('rigs.chat.image');
    Route::get('rigs/{rig}/chat/conversations', [ChatController::class, 'conversations'])->name('rigs.chat.conversations.index');
    Route::get('rigs/{rig}/chat/conversations/{conversation}', [ChatController::class, 'conversation'])->name('rigs.chat.conversations.show');
    Route::delete('rigs/{rig}/chat/conversations/{conversation}', [ChatController::class, 'destroyConversation'])->name('rigs.chat.conversations.destroy');
    Route::get('knowledge/{doc}', [KnowledgeController::class, 'file'])->name('knowledge.file');

    // The starter kit's settings pages link back here.
    Route::redirect('dashboard', '/rigs')->name('dashboard');
});

require __DIR__.'/settings.php';
require __DIR__.'/admin.php';
