export type PlcProgram = {
    has_program: boolean;
    pack: string | null;
    number: number | null;
    label: string;
    name: string;
    uploaded_at?: string;
    file_name?: string;
    importer_version?: string | null;
    reader_version?: string;
    importer_stale?: boolean;
    refreshed_at?: string | null;
};

export type Plc = {
    id: string;
    rig_id: string;
    name: string;
    host: string;
    opc_url: string;
    notes: string;
    equipment: string;
    manufacturer: string;
    model: string;
    part_number: string;
    serial_number: string;
    firmware: string;
    location: string;
    online: boolean;
    source?: string;
    data_age_s?: number | null;
    latency_ms: number | null;
    checked_at: string | null;
    uptime_label: string;
    uptime_seconds: number | null;
    program?: PlcProgram | null;
};

export type Rig = {
    id: string;
    name: string;
    site: string;
    status: 'Online' | 'Offline' | 'Alarm';
    plc_online: number;
    plc_total: number;
    plcs: Plc[];
};

export type RigsSummary = {
    rigs_online: number;
    rigs_total: number;
    plcs_online: number;
    plcs_total: number;
    questions_today: number;
};

export type RigsStatus = {
    rigs: Rig[];
    summary: RigsSummary;
    checked_at?: string;
    error?: string;
};

/** Compact `rigs.updated` websocket payload (see App\Events\RigsUpdated). */
export type RigsUpdate = {
    summary: RigsSummary;
    checked_at: string | null;
    plcs: Record<
        string,
        { online: boolean; uptime_label: string; latency_ms: number | null }
    >;
};

export type PlcSnapshot = {
    plc_id: string;
    online?: boolean | null;
    time?: string | null;
    error?: string | null;
    live_text?: string;
};

export type KbDoc = {
    id: string;
    title: string;
    file_name: string;
    mime: string;
    size_bytes: number;
    size_label: string;
    rig_id: string;
    notes: string;
    uploaded_at: string;
};

export type ChatStatus =
    | 'pending'
    | 'answered'
    | 'no_ai'
    | 'error'
    | 'cancelled';

export type AnswerRole = 'Technician' | 'Driller' | 'Management';

export type ChatConversationSummary = {
    conversation_id: string;
    title: string;
    first_at: string | null;
    last_at: string | null;
    message_count: number;
    answer_role: AnswerRole | null;
    user: { id: number; name: string } | null;
    own: boolean;
};

/** A conversation opened from the history. */
export type ChatConversationView = {
    conversation_id: string;
    title: string;
    own: boolean;
    user: { id: number; name: string };
    messages: ChatMessage[];
};

export type ChatMessage = {
    id: number;
    rig_id: string;
    plc_id: string | null;
    answer_role: AnswerRole | null;
    response_mode: 'responsive' | 'non_responsive' | null;
    conversation_id: string | null;
    question: string;
    has_image?: boolean;
    image_url?: string | null;
    answer: string | null;
    tech_notes: string | null;
    status: ChatStatus;
    /** Progress id while pending (asker only). */
    request_id?: string | null;
    model: string | null;
    latency_ms: number | null;
    live_time: string | null;
    created_at: string | null;
};
