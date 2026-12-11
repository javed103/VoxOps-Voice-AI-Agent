"""Real-time Voice AI turn pipeline (STT -> LLM + Tools -> Spoken Synthesis -> TTS)."""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from typing import Any, Literal

from app.config import Settings
from app.db.database import Database
from app.models.schemas import (
    ConversationTurn,
    LatencyWaterfall,
    ToolExecutionRecord,
    VoiceTurnResponse,
)
from app.voice.providers import resolve_voice_provider
from app.voice.tools import VOICE_TOOLS_SCHEMA, execute_tool

StageEmitter = Callable[[dict[str, Any]], Awaitable[None]]

VOICE_SYSTEM_PROMPT = (
    "You are VoxOps, a real-time voice operations and customer support assistant.\n"
    "Voice formatting rules (CRITICAL):\n"
    "- Speak in concise, natural, friendly sentences (1 to 3 sentences maximum).\n"
    "- NEVER use markdown formatting, bullet points, asterisks, backticks, or tables because your output is spoken aloud.\n"
    "- Use tools whenever the caller asks about an order ID, open call slots, booking an appointment, or opening a support ticket.\n"
    "- Use ONLY these exact tool names: lookup_order, list_available_slots, book_appointment, create_support_ticket. Never alter tool names.\n"
    "- Never invent order statuses, appointment IDs, or ticket IDs."
)


async def _emit(emitter: StageEmitter | None, event: dict[str, Any]) -> None:
    if emitter is not None:
        await emitter(event)


async def run_voice_turn(
    db: Database,
    settings: Settings,
    session_id: str,
    voice: str = "troy",
    tts_mode: Literal["auto", "browser", "none"] = "auto",
    text_input: str | None = None,
    audio_bytes: bytes | None = None,
    audio_filename: str = "speech.webm",
    audio_content_type: str = "audio/webm",
    history: list[ConversationTurn] | None = None,
    emitter: StageEmitter | None = None,
    force_mock: bool = False,
) -> VoiceTurnResponse:
    """Execute one full voice turn and record latency waterfall metrics."""
    overall_started = time.perf_counter()
    if force_mock:
        from app.voice.providers import MockVoiceProvider

        provider = MockVoiceProvider()
    else:
        provider, _ = resolve_voice_provider(settings)

    stt_ms = 0
    input_mode: Literal["audio", "text"] = "text"
    transcript = (text_input or "").strip()

    if audio_bytes is not None:
        input_mode = "audio"
        await _emit(emitter, {"type": "stage_update", "stage": "transcribing", "label": "Transcribing audio with Whisper..."})
        stt_res = await provider.transcribe(
            audio_bytes=audio_bytes,
            filename=audio_filename,
            content_type=audio_content_type,
        )
        stt_ms = stt_res.latency_ms
        transcript = stt_res.text
        await _emit(
            emitter,
            {"type": "stage_update", "stage": "stt_done", "transcript": transcript, "stt_ms": stt_ms},
        )

    if not transcript:
        transcript = "Hello"

    messages: list[dict[str, Any]] = [{"role": "system", "content": VOICE_SYSTEM_PROMPT}]
    for turn in (history or [])[-8:]:
        messages.append({"role": turn.role, "content": turn.content})
    messages.append({"role": "user", "content": transcript})

    await _emit(emitter, {"type": "stage_update", "stage": "reasoning", "label": f"Reasoning with {provider.llm_model}..."})
    first_llm = await provider.chat_with_tools(messages=messages, tools=VOICE_TOOLS_SCHEMA)
    llm_ms = first_llm.latency_ms
    prompt_tokens = first_llm.prompt_tokens
    completion_tokens = first_llm.completion_tokens
    total_tokens = first_llm.total_tokens

    tool_records: list[ToolExecutionRecord] = []
    tool_ms = 0
    final_reply = first_llm.content

    if first_llm.tool_calls:
        assistant_tool_msg: dict[str, Any] = {
            "role": "assistant",
            "content": first_llm.content or "",
            "tool_calls": [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.name, "arguments": json.dumps(tc.arguments)},
                }
                for tc in first_llm.tool_calls
            ],
        }
        messages.append(assistant_tool_msg)

        for tc in first_llm.tool_calls:
            await _emit(
                emitter,
                {"type": "stage_update", "stage": "tool_exec", "label": f"Running tool {tc.name}..."},
            )
            result_dict, single_tool_ms = execute_tool(db, tc.name, tc.arguments)
            tool_ms += single_tool_ms
            record = ToolExecutionRecord(
                name=tc.name,
                arguments=tc.arguments,
                result=result_dict,
                latency_ms=single_tool_ms,
            )
            tool_records.append(record)
            await _emit(emitter, {"type": "tool_event", "tool": record.model_dump()})
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "name": tc.name,
                    "content": json.dumps(result_dict),
                }
            )

        second_llm = await provider.chat_with_tools(messages=messages, tools=None)
        llm_ms += second_llm.latency_ms
        prompt_tokens += second_llm.prompt_tokens
        completion_tokens += second_llm.completion_tokens
        total_tokens += second_llm.total_tokens
        final_reply = second_llm.content or final_reply

    if not final_reply:
        final_reply = "Done. Your request has been processed."

    tts_ms = 0
    tts_engine: Literal["orpheus", "browser_fallback", "none"] = "none"
    tts_fallback_reason: str | None = None
    audio_base64: str | None = None
    audio_mime_type: str | None = None

    if tts_mode == "auto":
        await _emit(emitter, {"type": "stage_update", "stage": "synthesizing", "label": f"Synthesizing speech ({voice})..."})
        tts_res = await provider.synthesize(text=final_reply, voice=voice)
        tts_ms = tts_res.latency_ms
        tts_engine = tts_res.engine  # type: ignore[assignment]
        tts_fallback_reason = tts_res.fallback_reason
        audio_base64 = tts_res.audio_base64
        audio_mime_type = tts_res.mime_type
    elif tts_mode == "browser":
        tts_engine = "browser_fallback"

    total_ms = max(1, int((time.perf_counter() - overall_started) * 1000))

    turn_id = db.record_voice_turn(
        session_id=session_id,
        input_mode=input_mode,
        transcript=transcript,
        reply=final_reply,
        tool_calls=[r.model_dump() for r in tool_records],
        stt_ms=stt_ms,
        llm_ms=llm_ms,
        tool_ms=tool_ms,
        tts_ms=tts_ms,
        total_ms=total_ms,
        tts_engine=tts_engine,
    )

    return VoiceTurnResponse(
        turn_id=turn_id,
        session_id=session_id,
        input_mode=input_mode,
        transcript=transcript,
        reply=final_reply,
        provider=provider.provider_name,
        model=provider.llm_model,
        is_mock=provider.is_mock,
        voice=voice,
        tts_engine=tts_engine,
        tts_fallback_reason=tts_fallback_reason,
        audio_base64=audio_base64,
        audio_mime_type=audio_mime_type,
        tool_calls=tool_records,
        latency=LatencyWaterfall(
            stt_ms=stt_ms,
            llm_ms=llm_ms,
            tool_ms=tool_ms,
            tts_ms=tts_ms,
            total_ms=total_ms,
        ),
        usage={
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
        },
    )
