<?php

namespace App\Http\Controllers\Settings;

use App\Http\Controllers\Controller;
use App\Http\Requests\Settings\ProfileDeleteRequest;
use App\Http\Requests\Settings\ProfileUpdateRequest;
use App\Models\User;
use App\Services\Audit;
use Illuminate\Contracts\Auth\MustVerifyEmail;
use Illuminate\Http\RedirectResponse;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\Auth;
use Illuminate\Support\Facades\Storage;
use Illuminate\Validation\Rule;
use Inertia\Inertia;
use Inertia\Response;
use Symfony\Component\HttpFoundation\StreamedResponse;

class ProfileController extends Controller
{
    /**
     * Show the user's profile settings page.
     */
    public function edit(Request $request): Response
    {
        return Inertia::render('settings/profile', [
            'mustVerifyEmail' => $request->user() instanceof MustVerifyEmail,
            'status' => $request->session()->get('status'),
        ]);
    }

    /**
     * Update the user's profile information.
     */
    public function update(ProfileUpdateRequest $request): RedirectResponse
    {
        $request->user()->fill($request->validated());

        if ($request->user()->isDirty('email')) {
            $request->user()->email_verified_at = null;
        }

        $request->user()->save();

        Inertia::flash('toast', ['type' => 'success', 'message' => __('Profile updated.')]);

        return to_route('profile.edit');
    }

    /**
     * Save a built-in icon or an uploaded photo as the profile picture.
     */
    public function avatar(Request $request): RedirectResponse
    {
        $request->validate([
            'icon' => ['required_without:photo', 'nullable', 'string', Rule::in(User::ICONS)],
            'photo' => ['required_without:icon', 'nullable', 'image', 'mimes:jpg,jpeg,png,webp,gif', 'max:2048'],
        ]);

        $user = $request->user();
        $this->deletePhoto($user);

        if ($request->hasFile('photo')) {
            $ext = $request->file('photo')->guessExtension() ?: 'jpg';
            $request->file('photo')->storeAs('avatars', $user->id.'.'.$ext, 'public');
            $user->avatar = 'photo';
        } else {
            $user->avatar = 'icon:'.$request->string('icon');
        }

        $user->save();

        Inertia::flash('toast', ['type' => 'success', 'message' => __('Profile photo updated.')]);

        return to_route('profile.edit');
    }

    /** The signed-in user's uploaded photo. Built-in icons are drawn in the browser. */
    public function photo(User $user): StreamedResponse
    {
        abort_unless($user->avatar === 'photo', 404);

        foreach (['jpg', 'jpeg', 'png', 'webp', 'gif'] as $ext) {
            $path = 'avatars/'.$user->id.'.'.$ext;
            if (Storage::disk('public')->exists($path)) {
                return Storage::disk('public')->response($path, null, [
                    'Cache-Control' => 'private, max-age=3600',
                ]);
            }
        }

        abort(404);
    }

    private function deletePhoto(User $user): void
    {
        foreach (['jpg', 'jpeg', 'png', 'webp', 'gif'] as $ext) {
            Storage::disk('public')->delete('avatars/'.$user->id.'.'.$ext);
        }
    }

    /**
     * Delete the user's profile.
     */
    public function destroy(ProfileDeleteRequest $request): RedirectResponse
    {
        $user = $request->user();
        Audit::record('account_deleted', $user->username);

        Auth::logout();

        $this->deletePhoto($user);
        $user->delete();

        $request->session()->invalidate();
        $request->session()->regenerateToken();

        return redirect('/');
    }
}
