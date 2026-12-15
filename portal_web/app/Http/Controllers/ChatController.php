<?php

namespace App\Http\Controllers;

use App\Jobs\AskSlicbot;
use App\Models\ChatConversation;
use App\Models\ChatMessage;
use App\Models\User;
use App\Services\SlicApi;
use Illuminate\Database\Eloquent\Builder;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Support\Carbon;
use Illuminate\Support\Facades\DB;
use Illuminate\Validation\Rule;

class ChatController extends Controller
{
    public const HISTORY_PAGE_SIZE = 20;

    /** Queue a question; the answer is pushed over the asker's private channel. */
    public function store(Request $request, SlicApi $api, string $rig): JsonResponse
    {
        abort_if($api->rig($rig) === null, 404);
        $data = $request->validate([
            'question' => ['required', 'string', 'max:4000'],
            'plc_id' => ['nullable', 'string', 'max:64'],
            'role' => ['nullable', Rule::in(['Technician', 'Driller', 'Management'])],
            'response_mode' => ['nullable', Rule::in(['responsive', 'non_responsive'])],
            'conversation_id' => ['nullable', 'uuid'],
        ]);
        $user = $request->user();

        $conversationId = $data['conversation_id']
            ?? ChatConversation::currentId($user, $rig)
            ?? ChatConversation::newId();

        $message = DB::transaction(function () use ($user, $rig, $data, $conversationId) {
            $conversation = ChatConversation::withTrashed()->lockForUpdate()->find($conversationId);
            if ($conversation === null) {
                $conversation = ChatConversation::create([
                    'id' => $conversationId,
                    'user_id' => $user->id,
                    'rig_id' => $rig,
                    'title' => ChatConversation::titleFor($data['question']),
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
                'question' => $data['question'],
                'status' => 'pending',
            ]);
        });
        $request->session()->put(ChatConversation::sessionKey($rig), $conversationId);
        AskSlicbot::dispatch($message);

        return response()->json(['message' => $message->toClient($user)], 202);
    }

    /** Start a new conversation for this rig. Earlier ones stay in the history. */
    public function clear(Request $request, string $rig): JsonResponse
    {
        $id = ChatConversation::newId();
        $request->session()->put(ChatConversation::sessionKey($rig), $id);

        return response()->json(['conversation_id' => $id]);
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
