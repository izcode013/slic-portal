<?php

namespace App\Http\Controllers;

use App\Services\SlicApi;
use Symfony\Component\HttpFoundation\Response;

class KnowledgeController extends Controller
{
    /** Stream a knowledge-base file; ?download=1 saves it instead of opening it. */
    public function file(SlicApi $api, string $doc): Response
    {
        $res = $api->knowledgeFile($doc);
        abort_unless($res->successful(), $res->status() === 404 ? 404 : 502);

        $disposition = request()->boolean('download') ? 'attachment' : 'inline';
        $name = 'document.pdf';
        if (preg_match('/filename\*?=(?:UTF-8\'\')?"?([^";]+)"?/i', (string) $res->header('Content-Disposition'), $m)) {
            $name = rawurldecode($m[1]);
        }

        return response($res->body(), 200, [
            'Content-Type' => $res->header('Content-Type') ?: 'application/pdf',
            'Content-Disposition' => $disposition.'; filename="'.addcslashes($name, '"\\').'"',
            'X-Content-Type-Options' => 'nosniff',
        ]);
    }
}
