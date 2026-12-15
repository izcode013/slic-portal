<?php

namespace App\Events;

use Illuminate\Broadcasting\InteractsWithSockets;
use Illuminate\Broadcasting\PrivateChannel;
use Illuminate\Contracts\Broadcasting\ShouldBroadcastNow;
use Illuminate\Foundation\Events\Dispatchable;

/** New ping sweep: rig/PLC online status for every signed-in viewer. */
class RigsUpdated implements ShouldBroadcastNow
{
    use Dispatchable, InteractsWithSockets;

    /** @param  array<string, mixed>  $rigsStatus */
    public function __construct(public array $rigsStatus) {}

    public function broadcastOn(): array
    {
        return [new PrivateChannel('rigs')];
    }

    public function broadcastAs(): string
    {
        return 'rigs.updated';
    }

    /**
     * Only what changes between sweeps — the whole list would pass Reverb's message size
     * limit. The page merges this into the rigs it already has.
     *
     * @return array<string, mixed>
     */
    public function broadcastWith(): array
    {
        $plcs = [];
        foreach ($this->rigsStatus['rigs'] ?? [] as $rig) {
            foreach ($rig['plcs'] ?? [] as $p) {
                $plcs[$p['id']] = [
                    'online' => (bool) ($p['online'] ?? false),
                    'uptime_label' => $p['uptime_label'] ?? '',
                    'latency_ms' => $p['latency_ms'] ?? null,
                ];
            }
        }

        return [
            'summary' => $this->rigsStatus['summary'] ?? [],
            'checked_at' => $this->rigsStatus['checked_at'] ?? null,
            'plcs' => $plcs,
        ];
    }
}
