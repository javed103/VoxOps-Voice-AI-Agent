"""REST and WebSocket endpoints for VoxOps real-time voice agent."""

from __future__ import annotations

import base64
from typing import Any, Literal

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    status,
)

from app.config import AVAILABLE_VOICES, Settings, get_settings
from app.db.database import Database
from app.dependencies import get_db, get_ws_db
from app.models.schemas import (
    ConversationTurn,
    HealthResponse,
    VoiceEvalCaseResult,
    VoiceEvalSummary,
    VoiceTurnRequest,
    VoiceTurnResponse,
)
from app.voice.pipeline import run_voice_turn
from app.voice.providers import VoiceProviderError, resolve_voice_provider

router = APIRouter()


@router.get("/api/health", response_model=HealthResponse)
async def get_health(
    settings: Settings = Depends(get_settings),
    db: Database = Depends(get_db),
) -> HealthResponse:
    """Return service health, configured STT/LLM/TTS models, and turn count."""
    provider, fallback_reason = resolve_voice_provider(settings)
    ops = db.get_ops_state()
    return HealthResponse(
        status="ok",
        app=settings.app_name,
        version=settings.app_version,
        active_provider=provider.provider_name,
        is_mock=provider.is_mock,
        fallback_reason=fallback_reason,
        llm_model=provider.llm_model,
        stt_model=provider.stt_model,
        tts_model=provider.tts_model,
        voices=AVAILABLE_VOICES,
        total_turns=ops["metrics"]["total_turns"],
    )


@router.post("/api/voice/turn", response_model=VoiceTurnResponse)
async def post_voice_turn(
    payload: VoiceTurnRequest,
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> VoiceTurnResponse:
    """Run a voice turn from text transcript (useful for typed turns and CI evals)."""
    if not payload.message.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Message cannot be empty.",
        )
    try:
        return await run_voice_turn(
            db=db,
            settings=settings,
            session_id=payload.session_id,
            voice=payload.voice,
            tts_mode=payload.tts_mode,
            text_input=payload.message,
            history=payload.history,
        )
    except VoiceProviderError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


@router.post("/api/voice/audio", response_model=VoiceTurnResponse)
async def post_voice_audio(
    file: UploadFile = File(...),
    session_id: str = Form(default="default-session"),
    voice: str = Form(default="troy"),
    tts_mode: Literal["auto", "browser", "none"] = Form(default="auto"),
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> VoiceTurnResponse:
    """Run a full STT -> LLM/Tools -> TTS turn from an uploaded audio file."""
    audio_bytes = await file.read()
    if not audio_bytes:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Uploaded audio file is empty.",
        )
    try:
        return await run_voice_turn(
            db=db,
            settings=settings,
            session_id=session_id,
            voice=voice,
            tts_mode=tts_mode,
            audio_bytes=audio_bytes,
            audio_filename=file.filename or "speech.wav",
            audio_content_type=file.content_type or "audio/wav",
        )
    except VoiceProviderError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


@router.get("/api/ops/state")
async def get_ops_state(db: Database = Depends(get_db)) -> dict[str, Any]:
    """Return live orders, appointments, support tickets, recent turns, and latency averages."""
    return db.get_ops_state()


@router.post("/api/evals/run", response_model=VoiceEvalSummary)
async def run_voice_evals(
    use_live_llm: bool = False,
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> VoiceEvalSummary:
    """Run a 6-case voice agent benchmark measuring tool accuracy, spoken conciseness, and latency."""
    benchmark_cases = [
        {
            "id": "voice_order_lookup_1002",
            "query": "Check the shipping status and ETA of order ORD-1002.",
            "expected_tool": "lookup_order",
            "must_contain": ["ORD-1002"],
        },
        {
            "id": "voice_order_lookup_1003",
            "query": "What is happening with order ORD-1003?",
            "expected_tool": "lookup_order",
            "must_contain": ["ORD-1003"],
        },
        {
            "id": "voice_list_slots",
            "query": "What call slots are available tomorrow?",
            "expected_tool": "list_available_slots",
            "must_contain": ["tomorrow"],
        },
        {
            "id": "voice_book_appointment",
            "query": "Book an FDE onboarding call for Elena Vance tomorrow at 11:30 AM.",
            "expected_tool": "book_appointment",
            "must_contain": ["APT-"],
        },
        {
            "id": "voice_create_p1_ticket",
            "query": "Open a P1 support ticket for webhook timeout spikes on Edge Gateway.",
            "expected_tool": "create_support_ticket",
            "must_contain": ["TKT-"],
        },
        {
            "id": "voice_greeting_concise",
            "query": "Hello, what can you help me with?",
            "expected_tool": None,
            "must_contain": ["VoxOps"],
        },
    ]

    results: list[VoiceEvalCaseResult] = []
    passed_count = 0
    total_latencies: list[int] = []
    used_provider = "mock"
    used_model = "mock-voice-llm-v1"

    for case in benchmark_cases:
        resp = await run_voice_turn(
            db=db,
            settings=settings,
            session_id="eval-benchmark",
            tts_mode="none",
            text_input=case["query"],
            force_mock=not use_live_llm,
        )
        used_provider = resp.provider
        used_model = resp.model
        total_latencies.append(resp.latency.total_ms)

        called_tools = [t.name for t in resp.tool_calls]
        expected_tool = case["expected_tool"]
        tool_ok = (expected_tool in called_tools) if expected_tool else (len(called_tools) == 0)

        # Voice conciseness check: spoken reply <= 80 words and no markdown bullet lists
        word_count = len(resp.reply.split())
        concise_ok = word_count <= 80 and "**" not in resp.reply and "\n- " not in resp.reply
        contains_ok = all(tok.lower() in resp.reply.lower() for tok in case["must_contain"])

        case_passed = tool_ok and concise_ok and contains_ok
        if case_passed:
            passed_count += 1

        reasons: list[str] = []
        if not tool_ok:
            reasons.append(f"Expected tool {expected_tool}, got {called_tools}")
        if not concise_ok:
            reasons.append(f"Spoken reply not concise/clean ({word_count} words)")
        if not contains_ok:
            reasons.append(f"Missing expected terms {case['must_contain']}")

        results.append(
            VoiceEvalCaseResult(
                id=case["id"],
                query=case["query"],
                passed=case_passed,
                expected_tool=expected_tool,
                called_tools=called_tools,
                concise_ok=concise_ok,
                latency_ms=resp.latency.total_ms,
                reason="; ".join(reasons) if reasons else "OK",
            )
        )

    total_cases = len(benchmark_cases)
    avg_total_ms = round(sum(total_latencies) / total_cases, 1) if total_cases else 0.0
    return VoiceEvalSummary(
        provider=used_provider,
        model=used_model,
        total_cases=total_cases,
        passed_cases=passed_count,
        pass_rate=round(passed_count / total_cases, 3),
        avg_total_ms=avg_total_ms,
        results=results,
    )


@router.websocket("/ws/voice")
async def websocket_voice_endpoint(
    websocket: WebSocket,
    db: Database = Depends(get_ws_db),
    settings: Settings = Depends(get_settings),
) -> None:
    """Real-time bidirectional WebSocket streaming audio/text turns and barge-in interrupts."""
    await websocket.accept()
    history: list[ConversationTurn] = []

    async def emit_event(event: dict[str, Any]) -> None:
        await websocket.send_json(event)

    try:
        while True:
            payload = await websocket.receive_json()
            msg_type = payload.get("type")
            session_id = str(payload.get("session_id") or "ws-session")
            voice = str(payload.get("voice") or settings.tts_voice)
            tts_mode = payload.get("tts_mode") or "auto"
            if tts_mode not in ("auto", "browser", "none"):
                tts_mode = "auto"

            if msg_type == "interrupt":
                db.mark_last_turn_interrupted(session_id)
                await websocket.send_json({"type": "interrupted", "session_id": session_id})
                continue

            try:
                if msg_type == "audio_turn":
                    b64 = str(payload.get("audio_base64") or "")
                    if not b64:
                        await websocket.send_json({"type": "error", "detail": "Empty audio payload."})
                        continue
                    audio_bytes = base64.b64decode(b64)
                    mime_type = str(payload.get("mime_type") or "audio/webm")
                    ext = "wav" if "wav" in mime_type else "webm"
                    turn = await run_voice_turn(
                        db=db,
                        settings=settings,
                        session_id=session_id,
                        voice=voice,
                        tts_mode=tts_mode,
                        audio_bytes=audio_bytes,
                        audio_filename=f"mic.{ext}",
                        audio_content_type=mime_type,
                        history=history,
                        emitter=emit_event,
                    )
                elif msg_type == "text_turn":
                    text = str(payload.get("text") or "").strip()
                    if not text:
                        await websocket.send_json({"type": "error", "detail": "Empty text message."})
                        continue
                    turn = await run_voice_turn(
                        db=db,
                        settings=settings,
                        session_id=session_id,
                        voice=voice,
                        tts_mode=tts_mode,
                        text_input=text,
                        history=history,
                        emitter=emit_event,
                    )
                else:
                    await websocket.send_json({"type": "error", "detail": f"Unknown message type: {msg_type}"})
                    continue

                history.append(ConversationTurn(role="user", content=turn.transcript))
                history.append(ConversationTurn(role="assistant", content=turn.reply))
                history = history[-12:]

                await websocket.send_json({"type": "turn_complete", "turn": turn.model_dump()})
            except VoiceProviderError as exc:
                await websocket.send_json({"type": "error", "detail": str(exc)})
            except Exception as exc:
                await websocket.send_json({"type": "error", "detail": f"Voice turn error: {exc}"})
    except WebSocketDisconnect:
        return
