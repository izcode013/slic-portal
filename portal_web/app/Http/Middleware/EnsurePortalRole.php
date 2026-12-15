<?php

namespace App\Http\Middleware;

use Closure;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\Auth;
use Symfony\Component\HttpFoundation\Response;

/** Keeps Driller accounts out even if their role changed after they signed in. */
class EnsurePortalRole
{
    public function handle(Request $request, Closure $next): Response
    {
        $user = $request->user();
        if ($user && ! $user->canUsePortal()) {
            Auth::guard('web')->logout();
            $request->session()->invalidate();

            return redirect()->route('login')->withErrors([
                'username' => 'SLIC Portal is for ECS Technician and Admin accounts only.',
            ]);
        }

        return $next($request);
    }
}
