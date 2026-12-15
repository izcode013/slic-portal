<?php

use App\Http\Controllers\AdminController;
use Illuminate\Support\Facades\Route;

$apiKeys = ['XAI_API_KEY', 'ANTHROPIC_API_KEY', 'XAI_MANAGEMENT_KEY'];

Route::middleware(['auth'])->group(function () use ($apiKeys) {
    Route::redirect('settings/admin', '/admin');

    Route::get('admin', [AdminController::class, 'edit'])->name('admin.edit');
    Route::put('admin/api-keys/{key}', [AdminController::class, 'updateApiKey'])->whereIn('key', $apiKeys)->name('admin.api-keys.update');
    Route::delete('admin/api-keys/{key}', [AdminController::class, 'destroyApiKey'])->whereIn('key', $apiKeys)->name('admin.api-keys.destroy');
    Route::post('admin/api-keys/{key}/test', [AdminController::class, 'testApiKey'])->whereIn('key', $apiKeys)->middleware('throttle:20,1')->name('admin.api-keys.test');
    Route::get('admin/ai-usage/grok', [AdminController::class, 'grokUsage'])->middleware('throttle:30,1')->name('admin.ai-usage.grok');
    Route::post('admin/answer-filter/test', [AdminController::class, 'testAnswerFilter'])->middleware('throttle:60,1')->name('admin.answer-filter.test');
    Route::post('admin/hard-reset', [AdminController::class, 'hardReset'])->middleware('throttle:6,1')->name('admin.hard-reset');
    Route::post('admin/rigs', [AdminController::class, 'storeRig'])->name('admin.rigs.store');
    Route::patch('admin/rigs/{rig}', [AdminController::class, 'updateRig'])->where('rig', '.*')->name('admin.rigs.update');
    Route::delete('admin/rigs/{rig}', [AdminController::class, 'destroyRig'])->where('rig', '.*')->name('admin.rigs.destroy');
    Route::post('admin/plcs', [AdminController::class, 'storePlc'])->name('admin.plcs.store');
    Route::post('admin/plcs/identify', [AdminController::class, 'identifyPlc'])->middleware('throttle:20,1')->name('admin.plcs.identify');
    Route::patch('admin/plcs/{plc}', [AdminController::class, 'updatePlc'])->name('admin.plcs.update');
    Route::delete('admin/plcs/{plc}', [AdminController::class, 'destroyPlc'])->name('admin.plcs.destroy');
    Route::post('admin/documents/chunks', [AdminController::class, 'uploadDocumentChunk'])->middleware('throttle:120,1')->name('admin.documents.chunk');
    Route::post('admin/documents', [AdminController::class, 'storeDocument'])->name('admin.documents.store');
    Route::delete('admin/documents/{doc}', [AdminController::class, 'destroyDocument'])->name('admin.documents.destroy');
    Route::post('admin/plcs/{plc}/programs', [AdminController::class, 'storeProgram'])->name('admin.programs.store');
    Route::post('admin/plcs/{plc}/programs/{version}/activate', [AdminController::class, 'activateProgram'])->middleware('throttle:20,1')->name('admin.programs.activate');
    Route::get('admin/plcs/{plc}/programs/template/download', [AdminController::class, 'downloadProgramTemplate'])->name('admin.programs.template');
    Route::get('admin/plcs/{plc}/programs/{version}/download', [AdminController::class, 'downloadProgram'])->name('admin.programs.download');
});
