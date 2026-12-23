<?php

namespace App\Http\Controllers;

use App\Events\ChatMessageUpdated;
use App\Jobs\AskSlicbot;
use App\Models\ChatConversation;
use App\Models\ChatMessage;
use App\Models\User;
use App\Services\Audit;
use App\Services\SlicApi;
use finfo;
use Illuminate\Database\Eloquent\Builder;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Http\Response;
use Illuminate\Support\Carbon;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Storage;
use Illuminate\Support\Str;
use Illuminate\Validation\Rule;
use Illuminate\Validation\ValidationException;
use Throwable;

class ChatController extends Controller
{
    public const HISTORY_PAGE_SIZE = 20;

    public const IMAGE_MAX_BYTES = 5 * 1024 * 1024;

    public const IMAGE_DIR = 'chat-images';

    public const IMAGE_TOO_LARGE = 'Image too large (5 MB at most).';

    private const IMAGE_TYPES = ['image/png' => 'png', 'image/jpeg' => 'jpg', 'image/webp' => 'webp'];

    /** Same rule as the API: 8-64 letters, digits, _ or -. */
    public const REQUEST_ID_PATTERN = '/^[A-Za-z0-9_-]{8,64}$/';

    public const EMPTY_PROGRESS = ['known' => false, 'done' => false, 'elapsed_s' => 0, 'steps' => []];

    /**
     * What SlicBot is doing for one pending question, straight from the API. Only the asker
     * gets the steps; anyone else, or an API that does not answer, gets the empty result.
     */
    public function progress(Request $request, SlicApi $api, string $requestId): JsonResponse
    {
        if (preg_match(self::REQUEST_ID_PATTERN, $requestId) !== 1) {
            throw ValidationException::withMessages(['request_id' => 'Invalid request id.']);
        }
        $user = $request->user();
        if (ChatMessage::requestOwner($requestId) !== $user->id) {
            return response()->json(self::EMPTY_PROGRESS);
        }
        // Safety net: a question pending too long is failed now, and the card gets the result.
        $message = ChatMessage::forRequestId($requestId);
        if ($message !== null && $message->isStale()) {
            $message->markTooSlow();
        }
        if ($message !== null && $message->status !== 'pending') {
            return response()->json([...self::EMPTY_PROGRESS, 'done' => true, 'message' => $message->toClient($user)]);
        }

        return response()->json($api->progress($requestId) ?? self::EMPTY_PROGRESS);
    }

    /** Queue a question; the answer is pushed over the asker's private channel. */
    public function store(Request $request, SlicApi $api, string $rig): JsonResponse
    {
        abort_if($api->rig($rig) === null, 404);
        $data = $request->validate([
            'question' => ['nullable', 'required_without:image', 'string', 'max:4000'],
            // Base64 in the JSON body: PHP's file upload limit here is 2 MB.
            'image' => ['nullable', 'string', 'max:'.(int) ceil(self::IMAGE_MAX_BYTES * 4 / 3 + 64)],
            'plc_id' => ['nullable', 'string', 'max:64'],
            'role' => ['nullable', Rule::in(['Technician', 'Driller', 'Management'])],
            'response_mode' => ['nullable', Rule::in(['responsive', 'non_responsive'])],
            'conversation_id' => ['nullable', 'uuid'],
            'request_id' => ['nullable', 'string', 'regex:'.self::REQUEST_ID_PATTERN],
        ], ['image.max' => self::IMAGE_TOO_LARGE]);
        $user = $request->user();
        $question = trim($data['question'] ?? '');
        $image = isset($data['image']) ? $this->decodeImage($data['image']) : null;

        $conversationId = $data['conversation_id']
            ?? ChatConversation::currentId($user, $rig)
            ?? ChatConversation::newId();

        $imagePath = null;
        if ($image !== null) {
            $imagePath = self::IMAGE_DIR.'/'.Str::random(40).'.'.$image['ext'];
            Storage::disk('local')->put($imagePath, $image['bytes']);
        }

        try {
            $message = DB::transaction(function () use ($user, $rig, $data, $question, $conversationId, $imagePath, $image) {
                $conversation = ChatConversation::withTrashed()->lockForUpdate()->find($conversationId);
                if ($conversation === null) {
                    $conversation = ChatConversation::create([
                        'id' => $conversationId,
                        'user_id' => $user->id,
                        'rig_id' => $rig,
                        'title' => ChatConversation::titleFor($question !== '' ? $question : 'Picture'),
                    ]);
                } else {
                    abort_unless((int) $conversation->user_id === $user->id && $conversation->rig_id === $rig, 403);
                    $conversation->trashed() ? $conversation->restore() : $conversation->touch();
                }

                return ChatMessage::create([
                    'user_id' => $user->id,
                    'rig_id' => $rig,
                    'plc_id' => $data['plc_id'] ?? null,
                    'answer_role' => $data['role'] ?? 'Technician',
                    'response_mode' => $data['response_mode'] ?? 'non_responsive',
                    'conversation_id' => $conversation->id,
                    'question' => $question,
                    'image_path' => $imagePath,
                    'image_mime' => $image['mime'] ?? null,
                    'status' => 'pending',
                ]);
            });
        } catch (Throwable $e) {
            if ($imagePath !== null) {
                Storage::disk('local')->delete($imagePath);
            }
            throw $e;
        }
        $request->session()->put(ChatConversation::sessionKey($rig), $conversationId);
        $requestId = $data['request_id'] ?? (string) Str::uuid();
        $message->rememberRequestId($requestId);
        AskSlicbot::dispatch($message, $requestId);

        return response()->json(['message' => $message->toClient($user)], 202);
    }

    /** The picture attached to a question. Only the conversation's owner can open it. */
    public function image(Request $request, string $rig, ChatMessage $message): Response
    {
        $owner = $message->conversation()->withTrashed()->value('user_id') ?? $message->user_id;
        abort_unless($message->rig_id === $rig && (int) $owner === $request->user()->id, 403);
        $disk = Storage::disk('local');
        abort_if($message->image_path === null || ! $disk->exists($message->image_path), 404);

        return response($disk->get($message->image_path), 200, [
            'Content-Type' => $message->image_mime ?? 'application/octet-stream',
            'Content-Disposition' => 'inline',
            'Cache-Control' => 'private, max-age=3600',
            'X-Content-Type-Options' => 'nosniff',
        ]);
    }

    /**
     * Base64 picture from the chat box: real PNG, JPEG or WebP (checked from the bytes, not the name),
     * at most IMAGE_MAX_BYTES, and it must decode as an image.
     *
     * @return array{bytes: string, mime: string, ext: string}
     */
    private function decodeImage(string $base64): array
    {
        $fail = fn (string $msg) => throw ValidationException::withMessages(['image' => $msg]);

        $bytes = base64_decode(preg_replace('/^data:[^,]*,/', '', $base64) ?? '', true);
        if ($bytes === false || $bytes === '') {
            $fail('The picture could not be read.');
        }
        if (strlen($bytes) > self::IMAGE_MAX_BYTES) {
            $fail(self::IMAGE_TOO_LARGE);
        }

        $mime = (new finfo(FILEINFO_MIME_TYPE))->buffer($bytes);
        $ext = self::IMAGE_TYPES[$mime] ?? null;
        if ($ext === null) {
            $fail('Only PNG, JPEG or WebP pictures can be sent.');
        }

        $size = @getimagesizefromstring($bytes);
        if ($size === false || $size[0] < 1 || $size[1] < 1 || ($size['mime'] ?? '') !== $mime) {
            $fail('The picture is damaged or not a real image.');
        }
        if (function_exists('imagecreatefromstring') && @imagecreatefromstring($bytes) === false) {
            $fail('The picture is damaged or not a real image.');
        }

        return ['bytes' => $bytes, 'mime' => $mime, 'ext' => $ext];
    }

    /** Start a new conversation for this rig. Earlier ones stay in the history. */
    public function clear(Request $request, string $rig): JsonResponse
    {
        $id = ChatConversation::newId();
        $request->session()->put(ChatConversation::sessionKey($rig), $id);

        return response()->json(['conversation_id' => $id]);
    }

    /** Stop a pending answer. The queue job may still finish, but its result is discarded. */
    public function stop(Request $request, string $rig, ChatMessage $message): JsonResponse
    {
        $user = $request->user();
        abort_unless((int) $message->user_id === $user->id && $message->rig_id === $rig, 403);
        abort_unless($message->status === 'pending', 409, 'That question is not waiting for an answer.');

        $message->fill([
            'status' => 'cancelled',
            'answer' => 'Stopped.',
            'tech_notes' => null,
        ])->save();

        ChatMessageUpdated::dispatch($message);

        return response()->json(['message' => $message->toClient($user)]);
    }

    /** This user's conversations on the rig (every user's for an Admin), newest first. */
    public function conversations(Request $request, string $rig): JsonResponse
    {
        $data = $request->validate(['search' => ['nullable', 'string', 'max:200']]);
        $user = $request->user();
        $search = trim($data['search'] ?? '');

        $page = $this->visible($user, $rig)
            ->with('user:id,name,username')
            ->withCount('messages')
            ->withMin('messages', 'created_at')
            ->withMax('messages', 'created_at')
            ->addSelect(['last_answer_role' => ChatMessage::query()
                ->select('answer_role')
                ->whereColumn('conversation_id', 'chat_conversations.id')
                ->latest('id')
                ->limit(1),
            ])
            ->when($search !== '', fn (Builder $q) => $q->whereHas(
                'messages',
                fn (Builder $m) => $m->where('question', 'like', '%'.addcslashes($search, '%_\\').'%'),
            ))
            ->latest('updated_at')
            ->paginate(self::HISTORY_PAGE_SIZE);

        return response()->json([
            'data' => $page->getCollection()->map(fn (ChatConversation $c) => [
                'conversation_id' => $c->id,
                'title' => $c->title,
                'first_at' => $this->iso($c->messages_min_created_at),
                'last_at' => $this->iso($c->messages_max_created_at),
                'message_count' => (int) $c->messages_count,
                'answer_role' => $c->last_answer_role,
                'user' => $user->isAdmin() ? ['id' => $c->user?->id, 'name' => $c->user?->name] : null,
                'own' => (int) $c->user_id === $user->id,
            ])->values(),
            'current_page' => $page->currentPage(),
            'last_page' => $page->lastPage(),
            'total' => $page->total(),
        ]);
    }

    /** One conversation's messages. Opening your own makes it the one the next question continues. */
    public function conversation(Request $request, string $rig, string $conversation): JsonResponse
    {
        $user = $request->user();
        $row = $this->visible($user, $rig)->with('user:id,name')->findOrFail($conversation);
        $own = (int) $row->user_id === $user->id;
        if ($own) {
            $request->session()->put(ChatConversation::sessionKey($rig), $row->id);
        }
        ChatMessage::expireStale((int) $row->user_id, $rig);

        return response()->json([
            'conversation_id' => $row->id,
            'title' => $row->title,
            'own' => $own,
            'user' => ['id' => $row->user?->id, 'name' => $row->user?->name],
            'messages' => $row->messages()->orderBy('id')->get()->map->toClient($user)->values(),
        ]);
    }

    /** Hide a conversation from the history. SLICBOT's question log keeps it. */
    public function destroyConversation(Request $request, string $rig, string $conversation): JsonResponse
    {
        $user = $request->user();
        $row = $this->visible($user, $rig)->findOrFail($conversation);
        $row->delete();
        // Id and owner only: the title is chat text.
        Audit::record('chat_deleted', $row->id, ['rig' => $rig, 'owner_id' => (int) $row->user_id]);
        if ($request->session()->get(ChatConversation::sessionKey($rig)) === $row->id) {
            $request->session()->forget(ChatConversation::sessionKey($rig));
        }

        return response()->json(['ok' => true]);
    }

    /** @return Builder<ChatConversation> */
    private function visible(User $user, string $rig): Builder
    {
        return ChatConversation::query()
            ->where('rig_id', $rig)
            ->when(! $user->isAdmin(), fn (Builder $q) => $q->where('user_id', $user->id));
    }

    private function iso(mixed $value): ?string
    {
        return $value ? Carbon::parse($value)->toIso8601String() : null;
    }
}
