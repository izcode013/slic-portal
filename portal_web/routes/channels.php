<?php

use App\Models\User;
use Illuminate\Support\Facades\Broadcast;

Broadcast::channel('App.Models.User.{id}', function (User $user, $id) {
    return (string) $user->id === (string) $id;
});

Broadcast::channel('rigs', fn (User $user) => $user->canUsePortal());

Broadcast::channel('rig.{rigKey}', fn (User $user) => $user->canUsePortal());
