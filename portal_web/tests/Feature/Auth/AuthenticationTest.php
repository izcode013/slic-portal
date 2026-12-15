<?php

namespace Tests\Feature\Auth;

use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Hash;
use Illuminate\Support\Facades\RateLimiter;
use Laravel\Fortify\Features;
use Tests\TestCase;

class AuthenticationTest extends TestCase
{
    use RefreshDatabase;

    public function test_login_screen_can_be_rendered()
    {
        $response = $this->get(route('login'));

        $response->assertOk();
    }

    public function test_users_can_authenticate_with_their_username()
    {
        $user = User::factory()->create();

        $response = $this->post(route('login.store'), [
            'username' => strtoupper($user->username),
            'password' => 'password',
        ]);

        $this->assertAuthenticated();
        $response->assertRedirect('/rigs');
    }

    public function test_users_can_authenticate_with_their_email()
    {
        $user = User::factory()->create();

        $this->post(route('login.store'), [
            'username' => $user->email,
            'password' => 'password',
        ]);

        $this->assertAuthenticatedAs($user);
    }

    public function test_legacy_slicbot_passwords_work_and_are_upgraded()
    {
        $salt = random_bytes(16);
        $digest = hash_pbkdf2('sha256', 'OldPass#1', $salt, 1000, 64);
        $user = User::factory()->create([
            'password' => null,
            'legacy_password_hash' => 'pbkdf2_sha256$1000$'.bin2hex($salt).'$'.$digest,
        ]);

        $this->post(route('login.store'), [
            'username' => $user->username,
            'password' => 'OldPass#1',
        ]);

        $this->assertAuthenticatedAs($user);
        $user->refresh();
        $this->assertNull($user->legacy_password_hash);
        $this->assertTrue(Hash::check('OldPass#1', $user->password));
    }

    public function test_drillers_cannot_sign_in_to_the_portal()
    {
        $user = User::factory()->create(['role' => 'Driller']);

        $response = $this->post(route('login.store'), [
            'username' => $user->username,
            'password' => 'password',
        ]);

        $response->assertSessionHasErrors('username');
        $this->assertGuest();
    }

    public function test_users_with_two_factor_enabled_are_redirected_to_two_factor_challenge()
    {
        $this->skipUnlessFortifyHas(Features::twoFactorAuthentication());

        Features::twoFactorAuthentication([
            'confirm' => true,
            'confirmPassword' => true,
        ]);

        $user = User::factory()->withTwoFactor()->create();

        $response = $this->post(route('login'), [
            'username' => $user->username,
            'password' => 'password',
        ]);

        $response->assertRedirect(route('two-factor.login'));
        $response->assertSessionHas('login.id', $user->id);
        $this->assertGuest();
    }

    public function test_users_can_not_authenticate_with_invalid_password()
    {
        $user = User::factory()->create();

        $this->post(route('login.store'), [
            'username' => $user->username,
            'password' => 'wrong-password',
        ]);

        $this->assertGuest();
    }

    public function test_users_can_logout()
    {
        $user = User::factory()->create();

        $response = $this->actingAs($user)->post(route('logout'));

        $response->assertRedirect(route('home'));

        $this->assertGuest();
    }

    public function test_users_are_rate_limited()
    {
        $user = User::factory()->create();

        RateLimiter::increment(md5('login'.implode('|', [$user->username, '127.0.0.1'])), amount: 5);

        $response = $this->post(route('login.store'), [
            'username' => $user->username,
            'password' => 'wrong-password',
        ]);

        $response->assertTooManyRequests();
    }
}
