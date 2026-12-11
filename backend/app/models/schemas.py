"""Request and response schemas for VoxOps voice turns, ops state, and evals."""

from typing import Any, Literal

from pydantic import BaseModel, Field


class ConversationTurn(BaseModel):
    """Single message turn in the voice session."""

    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=8000)


class VoiceTurnRequest(BaseModel):
    """JSON payload for POST /api/voice/turn."""

    message: str = Field(..., min_length=1, max_length=2000)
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
    session_id: str
    input_mode: Literal["audio", "text"]
    transcript: str
    reply: str
    provider: str
    model: str
    is_mock: bool
    voice: str
    tts_engine: Literal["orpheus", "browser_fallback", "none"]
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


class VoiceEvalCaseResult(BaseModel):
    """Per-case voice benchmark diagnostic."""

    id: str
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
