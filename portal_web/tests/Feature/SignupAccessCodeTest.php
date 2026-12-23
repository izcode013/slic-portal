<?php

namespace Tests\Feature;

use App\Models\PortalSetting;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Inertia\Testing\AssertableInertia as Assert;
use Tests\TestCase;

class SignupAccessCodeTest extends TestCase
{
    use RefreshDatabase;

    protected function setUp(): void
    {
        parent::setUp();

        $this->withoutVite();
    }

    public function test_admin_can_view_the_current_access_code_on_the_system_tab()
    {
        $admin = User::factory()->create(['role' => 'Admin']);
        PortalSetting::setSignupAccessCode('rig-crew-2026');

        $this->actingAs($admin)
            ->get('/admin?tab=system')
            ->assertOk()
            ->assertInertia(fn (Assert $page) => $page
                ->component('admin')
                ->where('tab', 'system')
                ->where('signupAccessCode', 'rig-crew-2026'));
    }

    public function test_admin_can_add_edit_and_clear_the_signup_access_code()
    {
        $admin = User::factory()->create(['role' => 'Admin']);
        config(['services.slic.access_code' => 'old-env-code']);

        // Set a new code: overrides .env and lets a user sign up with it.
        $this->actingAs($admin)
            ->putJson('/admin/signup-access-code', ['access_code' => '  new-key-99  '])
            ->assertOk()
            ->assertJson(['access_code' => 'new-key-99']);

        $this->assertSame('new-key-99', PortalSetting::signupAccessCode());

        // Clear the code: closes sign-ups even though .env still had old-env-code.
        $this->actingAs($admin)
            ->putJson('/admin/signup-access-code', ['access_code' => ''])
            ->assertOk()
            ->assertJson(['access_code' => '']);

        $this->assertSame('', PortalSetting::signupAccessCode());
    }

    public function test_new_user_registers_with_the_code_set_in_admin()
    {
        $admin = User::factory()->create(['role' => 'Admin']);
        $this->actingAs($admin)
            ->putJson('/admin/signup-access-code', ['access_code' => 'team-secret'])
            ->assertOk();

        auth()->logout();

        $this->get(route('register'))
            ->assertOk()
            ->assertInertia(fn (Assert $page) => $page->where('signupOpen', true));

        $this->post(route('register.store'), [
            'name' => 'Sam Tech',
            'username' => 'sam.tech',
            'email' => 'sam@example.com',
            'role' => 'Technician',
            'access_code' => 'team-secret',
            'password' => 'CorrectHorseBattery9!',
            'password_confirmation' => 'CorrectHorseBattery9!',
        ])->assertRedirect(route('rigs.index', absolute: false));

        $this->assertAuthenticated();
    }

    public function test_non_admin_cannot_change_the_signup_access_code()
    {
        $tech = User::factory()->create(['role' => 'Technician']);

        $this->actingAs($tech)
            ->putJson('/admin/signup-access-code', ['access_code' => 'hack'])
            ->assertForbidden();
    }
}
