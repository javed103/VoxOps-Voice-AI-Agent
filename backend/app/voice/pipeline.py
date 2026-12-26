"""Multi-tenant real-time Voice AI turn pipeline (STT -> LLM + Lifecycle Tools -> TTS)."""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from typing import Any, Literal

from app.config import Settings
from app.db.database import DEFAULT_TENANT_ID, Database
from app.models.schemas import (
    ConversationTurn,
    LatencyWaterfall,
    ToolExecutionRecord,
    VoiceTurnResponse,
)
from app.voice.providers import resolve_voice_provider, synthesize_edge_tts
from app.voice.telephony import dispatch_post_turn_events
from app.voice.tools import execute_tool, get_tools_schema

StageEmitter = Callable[[dict[str, Any]], Awaitable[None]]


def build_tenant_system_prompt(tenant: dict[str, Any], caller_phone: str = "") -> str:
    """Construct a tenant-specific bilingual system prompt for German/EU phone reception."""
    enabled_tools: list[str] = tenant.get("enabled_tools") or []
    intake_fields: list[str] = tenant.get("intake_fields") or []
    tools_list = ", ".join(enabled_tools)
    intake_list = ", ".join(intake_fields) if intake_fields else "name, phone, reason"
    lang = tenant.get("language", "bilingual")

    if lang == "bilingual":
        lang_rule = (
            "Reply in the EXACT language the caller speaks. If the caller says 'English' or asks to speak English "
            "(even mixed with German), switch IMMEDIATELY to 100% pure English with zero German words."
        )
    elif lang == "de":
        lang_rule = "Always respond in polite German (Sie-Form)."
    else:
        lang_rule = "Always respond in clear, friendly English."

    caller_id_line = ""
    clean_caller = caller_phone.strip()
    if clean_caller and clean_caller.lower() != "unknown":
        caller_id_line = (
            f"Caller Phone Number (from Caller ID): {clean_caller}. "
            "You may use this number automatically for booking or callback unless the caller gives another number.\n"
        )

    return (
        f"You are the AI Phone Receptionist for {tenant['name']} (industry={tenant['industry']}, hours={tenant['business_hours']}).\n"
        f"Tenant ID: {tenant['id']}\n"
        f"Inbound Phone: {tenant['phone_number']}\n"
        f"{caller_id_line}"
        f"Language Rule: {lang_rule}\n"
        f"Key Intake Fields to collect/record when relevant: {intake_list}.\n"
        f"Office-Specific Instructions: {tenant.get('custom_instructions', '')}\n\n"
        "Voice formatting & live call efficiency rules (CRITICAL):\n"
        "- Speak in concise, natural, polite sentences (1 to 3 sentences maximum).\n"
        "- NEVER use markdown formatting, bullet points, asterisks, backticks, or tables because your reply is spoken aloud.\n"
        "- Finish bookings in 2 to 3 short turns — NEVER ask 5 separate one-by-one questions.\n"
        "- As soon as the caller mentions wanting an appointment, IMMEDIATELY call list_available_slots and read out the open times while asking for any missing essentials (full name, chosen slot, and for medical: insurance GKV/PKV and date of birth) in ONE brief grouped question.\n"
        "- NEVER re-ask any detail the caller already stated earlier in the conversation (for example, if they already said 'fever', do NOT ask for the reason for visit again).\n"
        "- Once you have full name, chosen slot, and reason (using Caller ID automatically if available), IMMEDIATELY call book_appointment and store any collected intake info (insurance, date of birth, new/existing status) inside details.\n"
        f"- Use ONLY these exact tool names: {tools_list}. Never invent or alter tool names.\n"
        "- Strictly use normalized slot format like 'tomorrow 10:30 AM' when calling booking/rescheduling tools.\n"
        "- Never invent appointment IDs, order statuses, callback IDs, or ticket IDs — rely strictly on tool results."
    )


async def _emit(emitter: StageEmitter | None, event: dict[str, Any]) -> None:
    if emitter is not None:
        await emitter(event)


async def run_voice_turn(
    db: Database,
    settings: Settings,
    session_id: str,
    tenant_id: str = DEFAULT_TENANT_ID,
    voice: str = "troy",
    tts_mode: Literal["auto", "browser", "none"] = "auto",
    text_input: str | None = None,
    audio_bytes: bytes | None = None,
    audio_filename: str = "speech.webm",
    audio_content_type: str = "audio/webm",
    history: list[ConversationTurn] | None = None,
    emitter: StageEmitter | None = None,
    force_mock: bool = False,
    caller_phone: str = "",
) -> VoiceTurnResponse:
    """Execute one tenant-scoped voice turn and record latency waterfall metrics."""
    overall_started = time.perf_counter()

    tenant = db.get_tenant(tenant_id)
    if tenant is None:
        all_tenants = db.list_tenants()
        tenant = all_tenants[0] if all_tenants else {
            "id": DEFAULT_TENANT_ID,
            "name": "VoxOps Reception",
            "industry": "medical",
            "phone_number": "+49 241 900100",
            "language": "bilingual",
            "business_hours": "Mo–Fr 08:00–18:00",
            "intake_fields": ["name", "phone", "reason"],
            "enabled_tools": ["list_available_slots", "book_appointment", "find_appointments", "reschedule_appointment", "cancel_appointment", "leave_callback_message"],
            "custom_instructions": "",
        }
    active_tenant_id = str(tenant["id"])
    enabled_tools_schema = get_tools_schema(tenant.get("enabled_tools"))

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

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": build_tenant_system_prompt(tenant, caller_phone=caller_phone)}
    ]
    for turn in (history or [])[-8:]:
        messages.append({"role": turn.role, "content": turn.content})
    messages.append({"role": "user", "content": transcript})

    await _emit(
        emitter,
        {"type": "stage_update", "stage": "reasoning", "label": f"Reasoning ({tenant['name']})..."},
    )
    first_llm = await provider.chat_with_tools(messages=messages, tools=enabled_tools_schema)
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
            result_dict, single_tool_ms = execute_tool(db, active_tenant_id, tc.name, tc.arguments)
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

        await dispatch_post_turn_events(
            db=db,
            tenant=tenant,
            tool_calls=tool_records,
            caller_phone=caller_phone,
            settings=settings,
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
    tts_engine: Literal["edge_tts", "orpheus", "browser_fallback", "none"] = "none"
    tts_fallback_reason: str | None = None
    audio_base64: str | None = None
    audio_mime_type: str | None = None

    if tts_mode == "auto":
        await _emit(emitter, {"type": "stage_update", "stage": "synthesizing", "label": f"Synthesizing speech ({voice})..."})
        tts_res = None
        if not provider.is_mock:
            tts_res = await synthesize_edge_tts(final_reply, voice_hint=voice)
        if tts_res is None:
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
        tenant_id=active_tenant_id,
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
        tenant_id=active_tenant_id,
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
