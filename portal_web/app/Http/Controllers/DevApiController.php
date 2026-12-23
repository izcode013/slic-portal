<?php

namespace App\Http\Controllers;

use App\Services\SlicApi;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\Log;
use Illuminate\Support\Facades\Process;
use Illuminate\Support\Facades\RateLimiter;

/**
 * TEMPORARY dev tool, remove before rig deployment.
 *
 * Lets a local Admin restart the local Python API (slicbot_api.py) via a single
 * fixed command from config/services.php (SLIC_API_RESTART_CMD). Never touches
 * any PLC or device, accepts no request input, and returns 404 unless both
 * APP_ENV=local and APP_DEBUG=true.
 */
class DevApiController extends Controller
{
    private const RATE_LIMIT_KEY = 'dev-api-restart';

    private const RATE_LIMIT_SECONDS = 10;

    public static function allowed(): bool
    {
        // LAN test launcher sets SLIC_LAN_MODE=1 + APP_DEBUG=false; never expose this tool on the LAN.
        if ((bool) config('services.slic.lan_mode')) {
            return false;
        }

        return app()->environment('local') && (bool) config('app.debug');
    }

    /** Run the fixed restart command (no request input, no shell concatenation). */
    public function restart(Request $request, SlicApi $api): JsonResponse
    {
        abort_unless(self::allowed(), 404);
        abort_unless($request->user()?->isAdmin(), 403);

        if (RateLimiter::tooManyAttempts(self::RATE_LIMIT_KEY, 1)) {
            $wait = max(1, RateLimiter::availableIn(self::RATE_LIMIT_KEY));

            return response()->json([
                'ok' => false,
                'message' => "Wait {$wait}s before restarting the API again.",
            ], 429);
        }

        $command = trim((string) config('services.slic.restart_cmd', ''));
        $argv = $this->parseFixedCommand($command);
        if ($argv === null) {
            return response()->json([
                'ok' => false,
                'message' => 'SLIC_API_RESTART_CMD is not configured safely.',
            ], 500);
        }

        RateLimiter::hit(self::RATE_LIMIT_KEY, self::RATE_LIMIT_SECONDS);

        Log::info('TEMPORARY dev tool: API restart requested', [
            'user_id' => $request->user()?->id,
            'time' => now()->toIso8601String(),
        ]);

        if (! $api->health()) {
            Log::warning('TEMPORARY dev tool: API is not running; cannot restart via reload trigger', [
                'user_id' => $request->user()?->id,
            ]);

            return response()->json([
                'ok' => false,
                'message' => 'SLICBOT API is not running, so it cannot be restarted from the browser. Restart run_portal_web.bat manually.',
            ], 503);
        }

        // Pass an argument array directly (no shell string concatenation).
        $result = Process::path(base_path())->timeout(10)->run($argv);

        if (! $result->successful()) {
            $detail = trim($result->errorOutput() ?: $result->output());
            Log::warning('TEMPORARY dev tool: API restart command failed', [
                'user_id' => $request->user()?->id,
                'exit_code' => $result->exitCode(),
                'detail' => $detail,
            ]);

            return response()->json([
                'ok' => false,
                'message' => $detail !== ''
                    ? $detail
                    : 'Could not restart the SLICBOT API automatically. Restart run_portal_web.bat manually.',
            ], 503);
        }

        return response()->json(['ok' => true]);
    }

    /** Poll the Python API's read-only /health endpoint. */
    public function health(Request $request, SlicApi $api): JsonResponse
    {
        abort_unless(self::allowed(), 404);
        abort_unless($request->user()?->isAdmin(), 403);

        return response()->json(['ok' => $api->health()]);
    }

    /**
     * Split a simple fixed command string into an argv list without shell operators or globs.
     *
     * @return list<string>|null
     */
    private function parseFixedCommand(string $command): ?array
    {
        if ($command === '' || preg_match('/[;|&$`><*?\r\n]/', $command) === 1) {
            return null;
        }

        $parts = preg_split('/\s+/', $command);
        if (! is_array($parts) || $parts === []) {
            return null;
        }

        return array_values($parts);
    }
}
