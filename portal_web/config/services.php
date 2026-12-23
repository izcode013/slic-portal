<?php

return [

    /*
    |--------------------------------------------------------------------------
    | Third Party Services
    |--------------------------------------------------------------------------
    |
    | This file is for storing the credentials for third party services such
    | as Resend, Postmark, AWS, and more. This file provides the de facto
    | location for this type of information, allowing packages to have
    | a conventional file to locate the various service credentials.
    |
    */

    'postmark' => [
        'key' => env('POSTMARK_API_KEY'),
    ],

    'resend' => [
        'key' => env('RESEND_API_KEY'),
    ],

    'ses' => [
        'key' => env('AWS_ACCESS_KEY_ID'),
        'secret' => env('AWS_SECRET_ACCESS_KEY'),
        'region' => env('AWS_DEFAULT_REGION', 'us-east-1'),
    ],

    'slack' => [
        'notifications' => [
            'bot_user_oauth_token' => env('SLACK_BOT_USER_OAUTH_TOKEN'),
            'channel' => env('SLACK_BOT_USER_DEFAULT_CHANNEL'),
        ],
    ],

    // Internal Python service (slicbot_api.py): PLC reads, AI answers, knowledge base files.
    'slic' => [
        'url' => env('SLIC_API_URL', 'http://127.0.0.1:8510'),
        'token' => env('SLIC_API_TOKEN'),
        'access_code' => env('SLIC_ACCESS_CODE'),
        'legacy_db' => env('SLIC_LEGACY_DB', '../slicbot_log.sqlite'),
        // How often the websocket poller re-reads rig status and live PLC values.
        'poll_seconds' => (int) env('SLIC_POLL_SECONDS', 10),
        // TEMPORARY dev tool, remove before rig deployment
        'restart_cmd' => env('SLIC_API_RESTART_CMD', ''),
        // Session-only LAN launcher sets SLIC_LAN_MODE=1 (never edit .env for this).
        'lan_mode' => filter_var(env('SLIC_LAN_MODE', false), FILTER_VALIDATE_BOOLEAN),
    ],

];
