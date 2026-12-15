<?php

namespace App\Providers;

use Carbon\CarbonImmutable;
use Illuminate\Foundation\DevCommands;
use Illuminate\Support\Facades\Date;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\ServiceProvider;
use Illuminate\Validation\Rules\Password;

class AppServiceProvider extends ServiceProvider
{
    /**
     * Register any application services.
     */
    public function register(): void
    {
        //
    }

    /**
     * Bootstrap any application services.
     */
    public function boot(): void
    {
        $this->configureDefaults();
        $this->registerDevCommands();
    }

    /**
     * Extra processes for `composer run dev`: websockets, the rigs poller and the
     * SLICBOT Python service (PLC reads, AI, knowledge base) from the parent folder.
     */
    protected function registerDevCommands(): void
    {
        DevCommands::artisan('reverb:start', 'reverb');
        DevCommands::artisan('slic:watch', 'watch');
        DevCommands::register(
            'cd .. && python -m uvicorn slicbot_api:app --host 127.0.0.1 --port 8510',
            'slicapi',
        );
    }

    /**
     * Configure default behaviors for production-ready applications.
     */
    protected function configureDefaults(): void
    {
        Date::use(CarbonImmutable::class);

        DB::prohibitDestructiveCommands(
            app()->isProduction(),
        );

        Password::defaults(fn (): ?Password => app()->isProduction()
            ? Password::min(12)
                ->mixedCase()
                ->letters()
                ->numbers()
                ->symbols()
                ->uncompromised()
            : null,
        );
    }
}
