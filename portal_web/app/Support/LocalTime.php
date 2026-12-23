<?php

namespace App\Support;

use DateTimeInterface;
use DateTimeZone;
use Illuminate\Support\Carbon;
use Illuminate\Support\Facades\Cache;
use Throwable;

/**
 * The rig PC's own time zone. PHP here runs in UTC and has no intl extension, so the Windows
 * zone name (tzutil /g) is mapped by hand. PORTAL_LOCAL_TIMEZONE (an IANA name) overrides it.
 */
class LocalTime
{
    private const WINDOWS_TO_IANA = [
        'Canada Central Standard Time' => 'America/Regina',
        'Central Standard Time' => 'America/Chicago',
        'Central Standard Time (Mexico)' => 'America/Mexico_City',
        'Mountain Standard Time' => 'America/Denver',
        'US Mountain Standard Time' => 'America/Phoenix',
        'Eastern Standard Time' => 'America/New_York',
        'Pacific Standard Time' => 'America/Los_Angeles',
        'Atlantic Standard Time' => 'America/Halifax',
        'Newfoundland Standard Time' => 'America/St_Johns',
        'Alaskan Standard Time' => 'America/Anchorage',
        'SA Pacific Standard Time' => 'America/Bogota',
        'Venezuela Standard Time' => 'America/Caracas',
        'Argentina Standard Time' => 'America/Argentina/Buenos_Aires',
        'E. South America Standard Time' => 'America/Sao_Paulo',
        'GMT Standard Time' => 'Europe/London',
        'W. Europe Standard Time' => 'Europe/Berlin',
        'Romance Standard Time' => 'Europe/Paris',
        'Arabian Standard Time' => 'Asia/Dubai',
        'Arab Standard Time' => 'Asia/Riyadh',
        'Singapore Standard Time' => 'Asia/Singapore',
        'W. Australia Standard Time' => 'Australia/Perth',
        'UTC' => 'UTC',
        'Coordinated Universal Time' => 'UTC',
    ];

    public static function zone(): DateTimeZone
    {
        $name = Cache::remember('portal.local_timezone', 3600, fn () => self::detect());

        try {
            return new DateTimeZone($name);
        } catch (Throwable) {
            return new DateTimeZone('UTC');
        }
    }

    public static function format(?DateTimeInterface $at, string $format = 'Y-m-d H:i:s'): string
    {
        return $at === null ? '' : Carbon::instance($at)->setTimezone(self::zone())->format($format);
    }

    /** Start of a local calendar day, in UTC, for date-range filters. */
    public static function startOfDayUtc(string $date): Carbon
    {
        return Carbon::parse($date, self::zone())->startOfDay()->utc();
    }

    public static function endOfDayUtc(string $date): Carbon
    {
        return Carbon::parse($date, self::zone())->endOfDay()->utc();
    }

    private static function detect(): string
    {
        $configured = trim((string) config('app.local_timezone'));
        if ($configured !== '' && in_array($configured, DateTimeZone::listIdentifiers(), true)) {
            return $configured;
        }

        if (PHP_OS_FAMILY === 'Windows' && function_exists('shell_exec')) {
            $windows = trim((string) @shell_exec('tzutil /g'));
            if (isset(self::WINDOWS_TO_IANA[$windows])) {
                return self::WINDOWS_TO_IANA[$windows];
            }
        }

        return (string) config('app.timezone', 'UTC');
    }
}
