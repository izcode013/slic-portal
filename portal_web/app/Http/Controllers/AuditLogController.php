<?php

namespace App\Http\Controllers;

use App\Models\AuditLog;
use App\Support\LocalTime;
use Illuminate\Database\Eloquent\Builder;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Symfony\Component\HttpFoundation\StreamedResponse;

/** Activity log viewer (Admin tools -> System). Admin accounts only; read-only. */
class AuditLogController extends Controller
{
    public const PAGE_SIZE = 50;

    public const CSV_MAX_ROWS = 50000;

    public function index(Request $request): JsonResponse
    {
        $this->admin($request);
        $page = $this->filtered($request)->paginate(self::PAGE_SIZE);

        return response()->json([
            'data' => $page->getCollection()->map(fn (AuditLog $row) => $this->row($row))->values(),
            'current_page' => $page->currentPage(),
            'last_page' => $page->lastPage(),
            'total' => $page->total(),
            'users' => AuditLog::query()->whereNotNull('username')->distinct()->orderBy('username')->pluck('username'),
            'actions' => AuditLog::query()->distinct()->orderBy('action')->pluck('action'),
            'timezone' => LocalTime::zone()->getName(),
        ]);
    }

    public function csv(Request $request): StreamedResponse
    {
        $this->admin($request);
        $query = $this->filtered($request)->limit(self::CSV_MAX_ROWS);
        $name = 'activity-log-'.LocalTime::format(now(), 'Ymd-His').'.csv';

        return response()->streamDownload(function () use ($query) {
            $out = fopen('php://output', 'w');
            fwrite($out, "\xEF\xBB\xBF");
            fputcsv($out, ['Time', 'User', 'Role', 'Action', 'Target', 'Result', 'IP', 'Details']);
            foreach ($query->lazy(500) as $row) {
                $r = $this->row($row);
                fputcsv($out, array_map($this->cell(...), [
                    $r['at_local'], $r['username'], $r['role'], $r['action'], $r['target'], $r['result'], $r['ip_address'],
                    $row->details ? json_encode($row->details, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE) : '',
                ]));
            }
            fclose($out);
        }, $name, [
            'Content-Type' => 'text/csv; charset=utf-8',
            'X-Content-Type-Options' => 'nosniff',
        ]);
    }

    /** @return Builder<AuditLog> */
    private function filtered(Request $request): Builder
    {
        $f = $request->validate([
            'user' => ['nullable', 'string', 'max:120'],
            'action' => ['nullable', 'string', 'max:64'],
            'from' => ['nullable', 'date_format:Y-m-d'],
            'to' => ['nullable', 'date_format:Y-m-d'],
            'search' => ['nullable', 'string', 'max:200'],
        ]);
        $search = trim($f['search'] ?? '');
        $like = '%'.addcslashes($search, '%_\\').'%';

        return AuditLog::query()
            ->when(filled($f['user'] ?? null), fn (Builder $q) => $q->where('username', $f['user']))
            ->when(filled($f['action'] ?? null), fn (Builder $q) => $q->where('action', $f['action']))
            ->when(filled($f['from'] ?? null), fn (Builder $q) => $q->where('at', '>=', LocalTime::startOfDayUtc($f['from'])))
            ->when(filled($f['to'] ?? null), fn (Builder $q) => $q->where('at', '<=', LocalTime::endOfDayUtc($f['to'])))
            ->when($search !== '', fn (Builder $q) => $q->where(fn (Builder $w) => $w
                ->where('username', 'like', $like)
                ->orWhere('action', 'like', $like)
                ->orWhere('target', 'like', $like)
                ->orWhere('ip_address', 'like', $like)
                ->orWhere('result', 'like', $like)
                ->orWhere('details', 'like', $like)))
            ->orderByDesc('at')
            ->orderByDesc('id');
    }

    /** @return array<string, mixed> */
    private function row(AuditLog $row): array
    {
        return [
            'id' => $row->id,
            'at' => $row->at->toIso8601String(),
            'at_local' => LocalTime::format($row->at),
            'username' => $row->username,
            'role' => $row->role,
            'action' => $row->action,
            'target' => $row->target,
            'result' => $row->result,
            'ip_address' => $row->ip_address,
            'details' => $row->details,
        ];
    }

    /** Stop spreadsheet formula injection from user-typed values (e.g. a failed sign-in name). */
    private function cell(mixed $value): string
    {
        $text = (string) ($value ?? '');

        return $text !== '' && in_array($text[0], ['=', '+', '-', '@', "\t", "\r"], true) ? "'".$text : $text;
    }

    private function admin(Request $request): void
    {
        abort_unless($request->user()?->isAdmin(), 403);
    }
}
