"""Request and response schemas for VoxOps multi-tenant AI receptionist & ops agent."""

from typing import Any, Literal

from pydantic import BaseModel, Field

TenantIndustry = Literal["medical", "agency", "legal_tax", "ops_support"]
TenantLanguage = Literal["de", "en", "bilingual"]


class ConversationTurn(BaseModel):
    """Single message turn in the voice session."""

    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=8000)


class TenantOut(BaseModel):
    """Customer tenant configuration and summary counts."""

    id: str
    name: str
    industry: TenantIndustry
    phone_number: str
    language: TenantLanguage
    greeting: str
    business_hours: str
    intake_fields: list[str]
    enabled_tools: list[str]
    slot_templates: list[str]
    custom_instructions: str
    demo_prompts: list[str]
    created_at: str
    active_appointments: int = 0
    open_callbacks: int = 0


class TenantCreateRequest(BaseModel):
    """Payload for POST /api/tenants to onboard a new customer business."""

    name: str = Field(..., min_length=2, max_length=120)
    industry: TenantIndustry = "medical"
    phone_number: str = Field(default="+49 241 900999", min_length=4, max_length=40)
    language: TenantLanguage = "bilingual"
    greeting: str = Field(default="", max_length=300)
    business_hours: str = Field(default="Mo–Fr 08:00–18:00", max_length=80)
    intake_fields: list[str] = Field(default_factory=list)
    custom_instructions: str = Field(default="", max_length=1000)


class VoiceTurnRequest(BaseModel):
    """JSON payload for POST /api/voice/turn."""

    message: str = Field(..., min_length=1, max_length=2000)
    tenant_id: str = Field(default="praxis-dr-weber", max_length=80)
    session_id: str = Field(default="default-session", max_length=80)
    voice: str = Field(default="troy", max_length=40)
    tts_mode: Literal["auto", "browser", "none"] = "auto"
    history: list[ConversationTurn] = Field(default_factory=list)


class ToolExecutionRecord(BaseModel):
    """Structured tool invocation captured during a voice turn."""

    name: str
    arguments: dict[str, Any]
    result: dict[str, Any]
    latency_ms: int


class LatencyWaterfall(BaseModel):
    """Stage-by-stage latency breakdown in milliseconds."""

    stt_ms: int = 0
    llm_ms: int = 0
    tool_ms: int = 0
    tts_ms: int = 0
    total_ms: int = 0


class VoiceTurnResponse(BaseModel):
    """Complete voice turn result returned over REST or WebSocket."""

    turn_id: str
    tenant_id: str
    session_id: str
    input_mode: Literal["audio", "text"]
    transcript: str
    reply: str
    provider: str
    model: str
    is_mock: bool
    voice: str
    tts_engine: Literal["edge_tts", "orpheus", "browser_fallback", "none"]
    tts_fallback_reason: str | None = None
    audio_base64: str | None = None
    audio_mime_type: str | None = None
    tool_calls: list[ToolExecutionRecord] = Field(default_factory=list)
    latency: LatencyWaterfall
    usage: dict[str, int] = Field(default_factory=dict)


class HealthResponse(BaseModel):
    """Service health and configured voice pipeline models."""

    status: Literal["ok"]
    app: str
    version: str
    active_provider: str
    is_mock: bool
    fallback_reason: str | None = None
    llm_model: str
    stt_model: str
    tts_model: str
    voices: list[str]
    total_turns: int = 0
    total_tenants: int = 0
    twilio_sms_configured: bool = False
    smtp_configured: bool = False


class VoiceEvalCaseResult(BaseModel):
    """Per-case voice benchmark diagnostic."""

    id: str
    tenant_id: str
    query: str
    passed: bool
    expected_tool: str | None = None
    called_tools: list[str]
    concise_ok: bool
    latency_ms: int
    reason: str


class VoiceEvalSummary(BaseModel):
    """Aggregated voice evaluation benchmark report."""

    provider: str
    model: str
    total_cases: int
    passed_cases: int
    pass_rate: float
    avg_total_ms: float
    results: list[VoiceEvalCaseResult]


class TenantIntegrationOut(BaseModel):
    """Per-tenant telephony, calendar sync, SMS, and DSGVO disclosure configuration."""

    tenant_id: str
    telephony_provider: Literal["twilio", "sipgate"] = "twilio"
    calendar_provider: Literal["internal", "google_calendar", "outlook", "calcom", "webhook"] = "google_calendar"
    calendar_webhook_url: str = ""
    calendar_id: str = "primary"
    sms_confirmations: bool = True
    email_confirmations: bool = True
    notification_email: str = ""
    fallback_transfer_number: str = ""
    dsgvo_disclosure: str = ""
    updated_at: str


class TenantIntegrationUpdate(BaseModel):
    """Payload for PUT /api/tenants/{tenant_id}/integrations."""

    telephony_provider: Literal["twilio", "sipgate"] = "twilio"
    calendar_provider: Literal["internal", "google_calendar", "outlook", "calcom", "webhook"] = "google_calendar"
    calendar_webhook_url: str = Field(default="", max_length=300)
    calendar_id: str = Field(default="primary", max_length=120)
    sms_confirmations: bool = True
    email_confirmations: bool = True
    notification_email: str = Field(default="", max_length=160)
    fallback_transfer_number: str = Field(default="", max_length=40)
    dsgvo_disclosure: str = Field(default="", max_length=300)


class NotificationEventOut(BaseModel):
    """Logged outbound SMS, email, calendar sync, or inbound PSTN call event."""

    id: str
    tenant_id: str
    channel: str
    recipient: str
    status: str
    summary: str
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: str


class SimulatedCallRequest(BaseModel):
    """Payload for POST /api/telephony/simulate-call."""

    to_number: str = Field(..., min_length=4, max_length=40)
    from_number: str = Field(default="+49 176 88990011", max_length=40)
    utterance: str = Field(..., min_length=2, max_length=2000)
    tts_mode: Literal["auto", "browser", "none"] = "none"


class SimulatedCallResponse(BaseModel):
    """Result of a simulated inbound Twilio/Sipgate PSTN call routed by DID."""

    matched_tenant: TenantOut
    twiml_preview: str
    voice_turn: VoiceTurnResponse
    notifications: list[NotificationEventOut] = Field(default_factory=list)


class TenantPhoneUpdateRequest(BaseModel):
    """Payload for PATCH /api/tenants/{tenant_id}/phone."""

    phone_number: str = Field(..., min_length=4, max_length=40)


class TestSmsRequest(BaseModel):
    """Payload for POST /api/tenants/{tenant_id}/test-sms."""

    to_number: str = Field(..., min_length=6, max_length=40)
