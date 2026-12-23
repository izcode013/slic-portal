<?php

namespace App\Console\Commands;

use App\Services\Audit;
use Illuminate\Console\Command;
use Illuminate\Support\Facades\DB;

/** The only way Activity log rows are removed. */
class AuditPrune extends Command
{
    public const DEFAULT_DAYS = 365;

    protected $signature = 'slic:audit-prune {--days=365 : Keep this many days of activity}';

    protected $description = 'Remove Activity log rows older than --days (default one year).';

    public function handle(): int
    {
        $days = (int) $this->option('days');
        if ($days < 1) {
            $this->error('--days must be 1 or more.');

            return self::FAILURE;
        }

        $removed = DB::table('audit_logs')->where('at', '<', now('UTC')->subDays($days))->delete();
        Audit::write('audit_pruned', 'audit_logs', ['days' => $days, 'removed' => $removed], username: Audit::osUser(), role: 'Windows');
        $this->info("Removed {$removed} Activity log rows older than {$days} days.");

        return self::SUCCESS;
    }
}
