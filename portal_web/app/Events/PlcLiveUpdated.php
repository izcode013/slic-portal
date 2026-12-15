<?php

namespace App\Events;

use App\Services\SlicApi;
use Illuminate\Broadcasting\InteractsWithSockets;
use Illuminate\Broadcasting\PrivateChannel;
use Illuminate\Contracts\Broadcasting\ShouldBroadcastNow;
use Illuminate\Foundation\Events\Dispatchable;

/** Fresh live values from one PLC, sent to everyone viewing its rig. */
class PlcLiveUpdated implements ShouldBroadcastNow
{
    use Dispatchable, InteractsWithSockets;

    /** @param  array<string, mixed>  $snapshot */
    public function __construct(public string $rigId, public array $snapshot) {}

    public function broadcastOn(): array
    {
        return [new PrivateChannel('rig.'.SlicApi::channelKey($this->rigId))];
    }

    public function broadcastAs(): string
    {
        return 'plc.live';
    }

    /**
     * Raw tag values stay out: the readable text carries them and keeps the message under
     * Reverb's size limit.
     *
     * @return array<string, mixed>
     */
    public function broadcastWith(): array
    {
        return [
            'plc_id' => $this->snapshot['plc_id'] ?? null,
            'online' => $this->snapshot['online'] ?? null,
            'time' => $this->snapshot['time'] ?? null,
            'error' => $this->snapshot['error'] ?? null,
            'live_text' => mb_substr((string) ($this->snapshot['live_text'] ?? ''), 0, 6000),
        ];
    }
}
