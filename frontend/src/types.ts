export type TtsMode = "auto" | "browser" | "none";

export interface ToolExecutionRecord {
  name: string;
  arguments: Record<string, unknown>;
  result: Record<string, unknown>;
  latency_ms: number;
}

export interface LatencyWaterfall {
  stt_ms: number;
  llm_ms: number;
  tool_ms: number;
  tts_ms: number;
  total_ms: number;
}

export interface VoiceTurn {
  turn_id: string;
  session_id: string;
  input_mode: "audio" | "text";
  transcript: string;
  reply: string;
  provider: string;
  model: string;
  is_mock: boolean;
  voice: string;
  tts_engine: "orpheus" | "browser_fallback" | "none";
  tts_fallback_reason: string | null;
  audio_base64: string | null;
  audio_mime_type: string | null;
  tool_calls: ToolExecutionRecord[];
  latency: LatencyWaterfall;
  usage: Record<string, number>;
}

export interface HealthResponse {
  status: "ok";
  app: string;
  version: string;
  active_provider: string;
  is_mock: boolean;
  fallback_reason: string | null;
  llm_model: string;
  stt_model: string;
  tts_model: string;
  voices: string[];
  total_turns: number;
}

export interface OrderRecord {
  order_id: string;
  customer_name: string;
  item: string;
  status: string;
  eta: string;
  carrier: string;
}

export interface AppointmentRecord {
  id: string;
  customer_name: string;
  slot: string;
  topic: string;
  status: string;
}

export interface SupportTicketRecord {
  id: string;
  customer_name: string;
  priority: string;
  issue_summary: string;
  status: string;
}

export interface OpsStateResponse {
  orders: OrderRecord[];
  appointments: AppointmentRecord[];
  support_tickets: SupportTicketRecord[];
  recent_turns: Array<{
    id: string;
    transcript: string;
    reply: string;
    stt_ms: number;
    llm_ms: number;
    tool_ms: number;
    tts_ms: number;
    total_ms: number;
    tts_engine: string;
    interrupted: boolean;
    tool_calls: ToolExecutionRecord[];
    created_at: string;
  }>;
  metrics: {
    total_turns: number;
    avg_stt_ms: number;
    avg_llm_ms: number;
    avg_tool_ms: number;
    avg_tts_ms: number;
    avg_total_ms: number;
  };
}

export interface VoiceEvalSummary {
  provider: string;
  model: string;
  total_cases: number;
  passed_cases: number;
  pass_rate: number;
  avg_total_ms: number;
  results: Array<{
    id: string;
    query: string;
    passed: boolean;
    expected_tool: string | null;
    called_tools: string[];
    concise_ok: boolean;
    latency_ms: number;
    reason: string;
  }>;
}
