<?php

namespace App\Actions\Fortify;

use App\Concerns\PasswordValidationRules;
use App\Concerns\ProfileValidationRules;
use App\Models\PortalSetting;
use App\Models\User;
use Illuminate\Support\Facades\Validator;
use Illuminate\Validation\Rule;
use Laravel\Fortify\Contracts\CreatesNewUsers;

class CreateNewUser implements CreatesNewUsers
{
    use PasswordValidationRules, ProfileValidationRules;

    /**
     * Validate and create a newly registered user.
     *
     * @param  array<string, string>  $input
     */
    public function create(array $input): User
    {
        $code = PortalSetting::signupAccessCode();

        Validator::make($input, [
            ...$this->profileRules(),
            'username' => $this->usernameRules(),
            'password' => $this->passwordRules(),
            'role' => ['required', Rule::in(User::PORTAL_ROLES)],
            'access_code' => [
                'required',
                'string',
                function (string $attribute, mixed $value, \Closure $fail) use ($code) {
                    if ($code === '') {
                        $fail('Sign-up is closed. Ask your administrator for an account.');
                    } elseif (! hash_equals($code, (string) $value)) {
                        $fail('That access code is not right.');
                    }
                },
            ],
        ])->validate();

        return User::create([
            'name' => $input['name'],
            'username' => $input['username'],
            'email' => ($input['email'] ?? '') !== '' ? $input['email'] : null,
            'password' => $input['password'],
            'role' => $input['role'],
        ]);
    }
}
