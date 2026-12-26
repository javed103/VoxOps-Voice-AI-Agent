export type TtsMode = "auto" | "browser" | "none";
export type TenantIndustry = "medical" | "agency" | "legal_tax" | "ops_support";
export type TenantLanguage = "de" | "en" | "bilingual";

export interface TenantInfo {
  id: string;
  name: string;
  industry: TenantIndustry;
  phone_number: string;
  language: TenantLanguage;
  greeting: string;
  business_hours: string;
  intake_fields: string[];
  enabled_tools: string[];
  slot_templates: string[];
  custom_instructions: string;
  demo_prompts: string[];
  created_at: string;
  active_appointments: number;
  open_callbacks: number;
}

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
  tenant_id: string;
  session_id: string;
  input_mode: "audio" | "text";
  transcript: string;
  reply: string;
  provider: string;
  model: string;
  is_mock: boolean;
  voice: string;
  tts_engine: "edge_tts" | "orpheus" | "browser_fallback" | "none";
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
  total_tenants: number;
  twilio_sms_configured?: boolean;
  smtp_configured?: boolean;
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
  tenant_id: string;
  customer_name: string;
  phone: string;
  slot: string;
  topic: string;
  status: "confirmed" | "rescheduled" | "cancelled";
  details: Record<string, unknown>;
  notes: string;
}

export interface CallbackRecord {
  id: string;
  tenant_id: string;
  caller_name: string;
  phone: string;
  department: string;
  urgency: "low" | "normal" | "urgent";
  summary: string;
  status: string;
  created_at: string;
}

export interface SupportTicketRecord {
  id: string;
  customer_name: string;
  priority: string;
  issue_summary: string;
  status: string;
}

export interface OpsStateResponse {
  tenant: TenantInfo | null;
  appointments: AppointmentRecord[];
  callbacks: CallbackRecord[];
  orders: OrderRecord[];
  support_tickets: SupportTicketRecord[];
  recent_turns: Array<{
    id: string;
    tenant_id: string;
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
    tenant_id: string;
    query: string;
    passed: boolean;
    expected_tool: string | null;
    called_tools: string[];
    concise_ok: boolean;
    latency_ms: number;
    reason: string;
  }>;
}

export interface TenantIntegration {
  tenant_id: string;
  telephony_provider: "twilio" | "sipgate";
  calendar_provider: "internal" | "google_calendar" | "outlook" | "calcom" | "webhook";
  calendar_webhook_url: string;
  calendar_id: string;
  sms_confirmations: boolean;
  email_confirmations: boolean;
  notification_email: string;
  fallback_transfer_number: string;
  dsgvo_disclosure: string;
  updated_at: string;
}

export interface NotificationEvent {
  id: string;
  tenant_id: string;
  channel: string;
  recipient: string;
  status: string;
  summary: string;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface SimulatedCallResponse {
  matched_tenant: TenantInfo;
  twiml_preview: string;
  voice_turn: VoiceTurn;
  notifications: NotificationEvent[];
}
