<?php

namespace Tests\Feature\Auth;

use Illuminate\Foundation\Testing\RefreshDatabase;
use Laravel\Fortify\Features;
use Tests\TestCase;

class RegistrationTest extends TestCase
{
    use RefreshDatabase;

    protected function setUp(): void
    {
        parent::setUp();

        $this->skipUnlessFortifyHas(Features::registration());
    }

    /** @return array<string, string> */
    private function form(array $overrides = []): array
    {
        return array_merge([
            'name' => 'Test User',
            'username' => 'test_user',
            'email' => '',
            'role' => 'Technician',
            'password' => 'password',
            'password_confirmation' => 'password',
            'access_code' => 'let-me-in',
        ], $overrides);
    }

    public function test_registration_screen_can_be_rendered()
    {
        $response = $this->get(route('register'));

        $response->assertOk();
    }

    public function test_new_users_can_register_with_the_access_code()
    {
        config(['services.slic.access_code' => 'let-me-in']);

        $response = $this->post(route('register.store'), $this->form());

        $this->assertAuthenticated();
        $response->assertRedirect('/rigs');
        $this->assertDatabaseHas('users', ['username' => 'test_user', 'email' => null, 'role' => 'Technician']);
    }

    public function test_registration_is_closed_without_an_access_code()
    {
        config(['services.slic.access_code' => '']);

        $response = $this->post(route('register.store'), $this->form());

        $response->assertSessionHasErrors('access_code');
        $this->assertGuest();
    }

    public function test_wrong_access_code_is_rejected()
    {
        config(['services.slic.access_code' => 'let-me-in']);

        $response = $this->post(route('register.store'), $this->form(['access_code' => 'nope']));

        $response->assertSessionHasErrors('access_code');
        $this->assertGuest();
    }

    public function test_drillers_cannot_sign_up_for_the_portal()
    {
        config(['services.slic.access_code' => 'let-me-in']);

        $response = $this->post(route('register.store'), $this->form(['role' => 'Driller']));

        $response->assertSessionHasErrors('role');
        $this->assertGuest();
    }
}
