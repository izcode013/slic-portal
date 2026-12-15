<?php

namespace App\Console\Commands;

use App\Events\PlcLiveUpdated;
use App\Events\RigsUpdated;
use App\Services\SlicApi;
use Illuminate\Console\Command;
use Illuminate\Support\Facades\Cache;
use Throwable;

/**
 * Long-running poller: one ping sweep every SLIC_POLL_SECONDS, pushed to browsers over
 * Reverb, plus live PLC values for rigs someone has open.
 */
class WatchRigs extends Command
{
    protected $signature = 'slic:watch {--once : Run a single sweep and exit}';

    protected $description = 'Broadcast rig status and live PLC values over websockets';

    /** A rig page marks its rig as watched for this long; the page renews it while open. */
    public const WATCH_TTL_SECONDS = 90;

    public static function markWatched(string $rigId): void
    {
        $rigs = Cache::get('slic:watched', []);
        $rigs[$rigId] = now()->addSeconds(self::WATCH_TTL_SECONDS)->timestamp;
        Cache::put('slic:watched', $rigs, now()->addSeconds(self::WATCH_TTL_SECONDS * 2));
    }

    /** @return list<string> */
    private function watchedRigs(): array
    {
        $now = now()->timestamp;

        return array_keys(array_filter(Cache::get('slic:watched', []), fn (int $until) => $until >= $now));
    }

    public function handle(SlicApi $api): int
    {
        $every = max(3, (int) config('services.slic.poll_seconds'));
        $this->info("Watching the rigs every {$every}s. Ctrl+C to stop.");

        do {
            $started = microtime(true);
            try {
                $status = $api->rigs(fresh: true);
                if (empty($status['error'])) {
                    RigsUpdated::dispatch($status);
                }
                $this->pushLiveValues($api, $status);
            } catch (Throwable $e) {
                report($e);
                $this->warn('Sweep failed: '.$e->getMessage());
            }
            if ($this->option('once')) {
                break;
            }
            $sleep = $every - (microtime(true) - $started);
            if ($sleep > 0) {
                usleep((int) ($sleep * 1_000_000));
            }
        } while (true);

        return self::SUCCESS;
    }

    /** @param  array<string, mixed>  $status */
    private function pushLiveValues(SlicApi $api, array $status): void
    {
        $watched = $this->watchedRigs();
        if (! $watched) {
            return;
        }
        foreach ($status['rigs'] ?? [] as $rig) {
            if (! in_array($rig['id'], $watched, true)) {
                continue;
            }
            // Only PLCs that answered ping: an unreachable one holds the read for PLC_TIMEOUT.
            foreach ($rig['plcs'] ?? [] as $plc) {
                if (! empty($plc['online'])) {
                    PlcLiveUpdated::dispatch($rig['id'], $api->plcSnapshot($plc['id']));
                }
            }
        }
    }
}
