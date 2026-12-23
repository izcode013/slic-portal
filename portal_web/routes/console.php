<?php

use Illuminate\Foundation\Inspiring;
use Illuminate\Support\Facades\Artisan;
use Illuminate\Support\Facades\Schedule;

Artisan::command('inspire', function () {
    $this->comment(Inspiring::quote());
})->purpose('Display an inspiring quote');

// Only runs if `php artisan schedule:work` (or a Windows task for schedule:run) is set up.
Schedule::command('slic:audit-prune --days=365')->daily();
