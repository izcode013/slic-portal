<?php

namespace App\Providers;

use App\Models\User;
use App\Services\Audit;
use Carbon\CarbonImmutable;
use Illuminate\Auth\Events\Failed;
use Illuminate\Auth\Events\Login;
use Illuminate\Auth\Events\Logout;
use Illuminate\Foundation\DevCommands;
use Illuminate\Support\Facades\Date;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Event;
use Illuminate\Support\ServiceProvider;
use Illuminate\Validation\Rules\Password;
use Laravel\Fortify\Fortify;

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
        $this->registerAuditListeners();
    }

    /** Sign-in, failed sign-in and sign-out come from Laravel's auth events, so none are missed. */
    protected function registerAuditListeners(): void
    {
        Event::listen(Login::class, function (Login $e) {
            Audit::write('login', user: $e->user instanceof User ? $e->user : null);
        });
        Event::listen(Failed::class, function (Failed $e) {
            // Only the name that was typed; the password in $e->credentials is never read.
            $typed = trim((string) ($e->credentials[Fortify::username()] ?? $e->credentials['email'] ?? ''));
            Audit::write(
                'login_failed',
                target: $typed !== '' ? $typed : null,
                result: 'failed',
                user: $e->user instanceof User ? $e->user : null,
                username: $typed !== '' ? $typed : null,
            );
        });
        Event::listen(Logout::class, function (Logout $e) {
            Audit::write('logout', user: $e->user instanceof User ? $e->user : null);
        });
    }

    /**
     * Extra processes for `composer run dev`: websockets, the rigs poller and the
     * SLICBOT Python service (PLC reads, AI, knowledge base) from the parent folder.
     */
    protected function registerDevCommands(): void
    {
        DevCommands::artisan('reverb:start', 'reverb');
        DevCommands::artisan('slic:watch', 'watch');
        // Override framework default (--timeout=0 / 60s child) so long SlicBot asks finish.
        // Must be > AskSlicbot::$timeout (330) and < DB_QUEUE_RETRY_AFTER (400).
        DevCommands::artisan('queue:listen --tries=1 --timeout=340', 'queue');
        // TEMPORARY dev tool, remove before rig deployment (--reload for Restart API button)
        DevCommands::register(
            'cd .. && python -m uvicorn slicbot_api:app --host 127.0.0.1 --port 8510 --reload --reload-exclude portal_web --reload-exclude program_versions --reload-exclude tests --reload-exclude knowledge_base',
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
