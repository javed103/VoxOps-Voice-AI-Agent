"""Multi-tenant REST and WebSocket endpoints for VoxOps AI Phone Receptionist."""

from __future__ import annotations

import base64
from typing import Any, Literal

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    status,
)

from app.config import AVAILABLE_VOICES, Settings, get_settings
from app.db.database import DEFAULT_TENANT_ID, Database
from app.dependencies import get_db, get_ws_db
from app.models.schemas import (
    ConversationTurn,
    HealthResponse,
    NotificationEventOut,
    SimulatedCallRequest,
    SimulatedCallResponse,
    TenantCreateRequest,
    TenantIntegrationOut,
    TenantIntegrationUpdate,
    TenantOut,
    TenantPhoneUpdateRequest,
    TestSmsRequest,
    VoiceEvalCaseResult,
    VoiceEvalSummary,
    VoiceTurnRequest,
    VoiceTurnResponse,
)
from app.voice.pipeline import run_voice_turn
from app.voice.providers import VoiceProviderError, resolve_voice_provider, synthesize_edge_tts
from app.voice.telephony import (
    build_confirmation_email,
    build_twiml_gather_reply,
    build_twiml_greeting,
    detect_call_intent,
    send_smtp_email,
    send_twilio_sms,
)

router = APIRouter()


@router.get("/")
async def root_status() -> dict[str, str]:
    """Friendly root response confirming VoxOps API is reachable behind a tunnel."""
    return {
        "status": "ok",
        "app": "VoxOps",
        "health": "/api/health",
        "twilio_incoming": "/api/telephony/twilio/incoming",
    }


@router.get("/api/health", response_model=HealthResponse)
async def get_health(
    settings: Settings = Depends(get_settings),
    db: Database = Depends(get_db),
) -> HealthResponse:
    """Return service health, configured STT/LLM/TTS models, tenant & turn counts."""
    provider, fallback_reason = resolve_voice_provider(settings)
    tenants = db.list_tenants()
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
        total_turns=db.get_total_turns(),
        total_tenants=len(tenants),
        twilio_sms_configured=settings.twilio_sms_configured,
        smtp_configured=settings.smtp_configured,
    )


@router.get("/api/tenants", response_model=list[TenantOut])
async def list_tenants(db: Database = Depends(get_db)) -> list[TenantOut]:
    """List all onboarded customer tenants with live appointment/callback counts."""
    return [TenantOut(**t) for t in db.list_tenants()]


@router.post("/api/tenants", response_model=TenantOut, status_code=status.HTTP_201_CREATED)
async def create_tenant(
    payload: TenantCreateRequest,
    db: Database = Depends(get_db),
) -> TenantOut:
    """Onboard a new business customer (doctor office, agency, tax office, or ops desk)."""
    created = db.create_tenant(
        name=payload.name,
        industry=payload.industry,
        phone_number=payload.phone_number,
        language=payload.language,
        greeting=payload.greeting,
        business_hours=payload.business_hours,
        intake_fields=payload.intake_fields,
        custom_instructions=payload.custom_instructions,
    )
    return TenantOut(**created)


@router.get("/api/tenants/{tenant_id}/integrations", response_model=TenantIntegrationOut)
async def get_tenant_integrations(
    tenant_id: str,
    db: Database = Depends(get_db),
) -> TenantIntegrationOut:
    """Return telephony, calendar sync, SMS, and DSGVO settings for a customer tenant."""
    if db.get_tenant(tenant_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant not found.")
    return TenantIntegrationOut(**db.get_tenant_integration(tenant_id))


@router.put("/api/tenants/{tenant_id}/integrations", response_model=TenantIntegrationOut)
async def update_tenant_integrations(
    tenant_id: str,
    payload: TenantIntegrationUpdate,
    db: Database = Depends(get_db),
) -> TenantIntegrationOut:
    """Update telephony, calendar sync, SMS, and DSGVO settings for a customer tenant."""
    if db.get_tenant(tenant_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant not found.")
    updated = db.upsert_tenant_integration(tenant_id, payload.model_dump())
    return TenantIntegrationOut(**updated)


@router.post("/api/tenants/{tenant_id}/test-email", response_model=NotificationEventOut)
async def send_tenant_test_email(
    tenant_id: str,
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> NotificationEventOut:
    """Send a sample booking confirmation email to the tenant's configured notification_email."""
    tenant = db.get_tenant(tenant_id)
    if tenant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant not found.")
    integration = db.get_tenant_integration(tenant_id)
    target = str(integration.get("notification_email") or f"reception@{tenant_id}.de").strip()
    sample_record = {
        "id": "APT-TEST01",
        "customer_name": "Javed Amin",
        "phone": "+49 176 77880390",
        "slot": "tomorrow 10:30 AM",
        "topic": "Test appointment confirmation email",
        "details": {
            "insurance_type": "GKV",
            "date_of_birth": "13.01.1995",
            "patient_status": "Neupatient",
        },
        "notes": "Triggered from VoxOps Telephony tab",
    }
    subject, body = build_confirmation_email(tenant, "booked", sample_record, caller_phone="+49 176 77880390")
    email_status, email_meta = await send_smtp_email(settings, target, subject, body)
    evt = db.record_notification(
        tenant_id=tenant_id,
        channel="email",
        recipient=target,
        status=email_status,
        summary=f"Test confirmation email → {target} ({email_status})",
        payload={"test": True, **email_meta},
    )
    return NotificationEventOut(**evt)


_GREETING_AUDIO_CACHE: dict[tuple[str, str], dict[str, Any]] = {}


@router.get("/api/tenants/{tenant_id}/greeting-audio")
async def get_tenant_greeting_audio(
    tenant_id: str,
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Return cached German/English neural greeting audio for the 1-tap mobile call screen."""
    tenant = db.get_tenant(tenant_id)
    if tenant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant not found.")
    integration = db.get_tenant_integration(tenant_id)
    disclosure = str(integration.get("dsgvo_disclosure") or "").strip()
    greeting = str(tenant.get("greeting") or "Guten Tag!").strip()
    spoken = f"{disclosure} {greeting}".strip()

    cache_key = (tenant_id, spoken)
    cached = _GREETING_AUDIO_CACHE.get(cache_key)
    if cached is not None:
        return cached

    provider, _ = resolve_voice_provider(settings)
    if not provider.is_mock:
        tts_res = await synthesize_edge_tts(spoken, voice_hint="diana")
        if tts_res and tts_res.audio_base64:
            payload = {
                "tenant_id": tenant_id,
                "text": spoken,
                "audio_base64": tts_res.audio_base64,
                "audio_mime_type": tts_res.mime_type or "audio/mpeg",
                "tts_engine": tts_res.engine,
            }
            _GREETING_AUDIO_CACHE[cache_key] = payload
            return payload

    return {
        "tenant_id": tenant_id,
        "text": spoken,
        "audio_base64": None,
        "audio_mime_type": None,
        "tts_engine": "browser_fallback",
    }


@router.post("/api/tenants/{tenant_id}/test-sms", response_model=NotificationEventOut)
async def send_tenant_test_sms(
    tenant_id: str,
    payload: TestSmsRequest,
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> NotificationEventOut:
    """Send a sample booking confirmation SMS via Twilio REST API (or simulate if unconfigured)."""
    tenant = db.get_tenant(tenant_id)
    if tenant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant not found.")
    is_en = tenant.get("language") == "en"
    sms_text = (
        f"{tenant['name']}: Test appointment APT-TEST01 confirmed for tomorrow 10:30 AM."
        if is_en
        else f"{tenant['name']}: Test-Termin APT-TEST01 am tomorrow 10:30 AM bestätigt."
    )
    sms_status, sms_meta = await send_twilio_sms(settings, payload.to_number, sms_text)
    evt = db.record_notification(
        tenant_id=tenant_id,
        channel="sms",
        recipient=payload.to_number.strip(),
        status=sms_status,
        summary=sms_text,
        payload={"test": True, **sms_meta},
    )
    return NotificationEventOut(**evt)


@router.get("/api/tenants/{tenant_id}/notifications", response_model=list[NotificationEventOut])
async def list_tenant_notifications(
    tenant_id: str,
    limit: int = Query(default=25, ge=1, le=100),
    db: Database = Depends(get_db),
) -> list[NotificationEventOut]:
    """List recent inbound calls, calendar syncs, SMS confirmations, and staff emails."""
    if db.get_tenant(tenant_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant not found.")
    return [NotificationEventOut(**evt) for evt in db.list_notifications(tenant_id, limit=limit)]


@router.patch("/api/tenants/{tenant_id}/phone", response_model=TenantOut)
async def update_tenant_phone(
    tenant_id: str,
    payload: TenantPhoneUpdateRequest,
    db: Database = Depends(get_db),
) -> TenantOut:
    """Bind or update a customer tenant's inbound phone number (e.g., live Twilio DID)."""
    updated = db.update_tenant_phone(tenant_id, payload.phone_number)
    if updated is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant not found.")
    return TenantOut(**updated)


def _resolve_twilio_tenant(
    db: Database,
    settings: Settings,
    tenant_id_param: str | None = None,
    to_number: str = "",
    forwarded_from: str = "",
    from_number: str = "",
    direction: str = "",
) -> dict[str, Any] | None:
    """Resolve the owning tenant for inbound calls or Twilio One Console outbound test calls."""
    if tenant_id_param:
        found = db.get_tenant(tenant_id_param)
        if found is not None:
            return found
    if to_number:
        found = db.get_tenant_by_phone(to_number)
        if found is not None:
            return found
    if forwarded_from:
        found = db.get_tenant_by_phone(forwarded_from)
        if found is not None:
            return found
    if direction.startswith("outbound") and from_number:
        found = db.get_tenant_by_phone(from_number)
        if found is not None:
            return found
    if settings.twilio_default_tenant_id.strip():
        return db.get_tenant(settings.twilio_default_tenant_id.strip())
    return None


def _twilio_gather_action_url(request: Request) -> str:
    """Return an absolute HTTPS /api/telephony/twilio/gather URL when behind a public tunnel/proxy."""
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").strip()
    if not host or host.startswith(("testserver", "localhost", "127.0.0.1")):
        return "/api/telephony/twilio/gather"
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "https").split(",")[0].strip().lower()
    if proto not in ("http", "https") or host.endswith(
        (".trycloudflare.com", ".ngrok-free.app", ".ngrok.io", ".lhr.life")
    ):
        proto = "https"
    return f"{proto}://{host}/api/telephony/twilio/gather"


async def _read_twilio_params(request: Request) -> dict[str, str]:
    """Read Twilio webhook parameters from POST form body and/or GET query params."""
    params: dict[str, str] = {k: str(v) for k, v in request.query_params.items()}
    if request.method == "POST":
        try:
            form = await request.form()
            for k, v in form.items():
                params[k] = str(v)
        except Exception:
            pass
    return params


@router.api_route("/api/telephony/twilio/incoming", methods=["GET", "POST"])
async def twilio_incoming_webhook(
    request: Request,
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Twilio-compatible inbound (and outbound Try-It-Out) Voice webhook routing to tenant_id."""
    params = await _read_twilio_params(request)
    to_number = params.get("To", "")
    from_number = params.get("From", "unknown")
    forwarded_from = params.get("ForwardedFrom", "")
    direction = params.get("Direction", "inbound")
    call_sid = params.get("CallSid", "CA-SIM")
    tenant_id = params.get("tenant_id") or None
    gather_url = _twilio_gather_action_url(request)

    print(
        f"[Twilio INCOMING] {request.method} CallSid={call_sid} Direction={direction} "
        f"From={from_number} To={to_number} tenant_id={tenant_id} action={gather_url}",
        flush=True,
    )

    tenant = _resolve_twilio_tenant(
        db,
        settings,
        tenant_id_param=tenant_id,
        to_number=to_number,
        forwarded_from=forwarded_from,
        from_number=from_number,
        direction=direction,
    )
    if tenant is None:
        fallback_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            "<Response><Say language=\"de-DE\">Diese Rufnummer ist keinem VoxOps Konto zugeordnet.</Say></Response>"
        )
        return Response(content=fallback_xml, media_type="application/xml", status_code=404)

    integration = db.get_tenant_integration(tenant["id"])
    db.record_notification(
        tenant_id=tenant["id"],
        channel="pstn_inbound",
        recipient=to_number or tenant["phone_number"],
        status="answered",
        summary=f"Inbound call from {from_number} ({call_sid}) routed to {tenant['name']}",
        payload={
            "from": from_number,
            "to": to_number,
            "forwarded_from": forwarded_from,
            "direction": direction,
            "call_sid": call_sid,
        },
    )
    twiml = build_twiml_greeting(tenant, integration, action_url=gather_url)
    return Response(content=twiml, media_type="application/xml")


@router.api_route("/api/telephony/twilio/gather", methods=["GET", "POST"])
async def twilio_gather_webhook(
    request: Request,
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Multi-turn Twilio <Gather input='speech'> callback executing VoxOps voice turns."""
    params = await _read_twilio_params(request)
    speech_result = params.get("SpeechResult", "")
    call_sid = params.get("CallSid", "CA-LIVE")
    from_number = params.get("From", "")
    to_number = params.get("To", "")
    forwarded_from = params.get("ForwardedFrom", "")
    direction = params.get("Direction", "inbound")
    tenant_id = params.get("tenant_id") or None
    gather_url = _twilio_gather_action_url(request)

    print(
        f"[Twilio GATHER] {request.method} CallSid={call_sid} Direction={direction} "
        f"tenant_id={tenant_id} Speech={speech_result!r}",
        flush=True,
    )

    tenant = _resolve_twilio_tenant(
        db,
        settings,
        tenant_id_param=tenant_id,
        to_number=to_number,
        forwarded_from=forwarded_from,
        from_number=from_number,
        direction=direction,
    )
    if tenant is None:
        fallback_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            "<Response><Say language=\"de-DE\">Diese Rufnummer ist keinem VoxOps Konto zugeordnet.</Say></Response>"
        )
        return Response(content=fallback_xml, media_type="application/xml", status_code=404)

    caller_phone = to_number if direction.startswith("outbound") else from_number
    integration = db.get_tenant_integration(tenant["id"])
    spoken_input = speech_result.strip()
    is_en = tenant.get("language") == "en"

    if not spoken_input:
        retry_msg = (
            "I did not hear anything. How can I help you today?"
            if is_en
            else "Ich habe Sie leider nicht gehört. Wie kann ich Ihnen helfen?"
        )
        return Response(
            content=build_twiml_gather_reply(tenant, integration, retry_msg, action_url=gather_url),
            media_type="application/xml",
        )

    intent = detect_call_intent(spoken_input)
    transfer_number = str(integration.get("fallback_transfer_number") or "").strip()
    if intent == "transfer" and transfer_number:
        db.record_notification(
            tenant_id=tenant["id"],
            channel="pstn_transfer",
            recipient=transfer_number,
            status="transferring",
            summary=f"Transferring caller {caller_phone or 'unknown'} ({call_sid}) to {transfer_number}",
            payload={"from": caller_phone, "direction": direction, "call_sid": call_sid, "utterance": spoken_input},
        )
        transfer_msg = (
            "Of course, I am connecting you to a team member now."
            if is_en
            else "Selbstverständlich, ich verbinde Sie jetzt mit einem Mitarbeiter."
        )
        return Response(
            content=build_twiml_gather_reply(
                tenant,
                integration,
                transfer_msg,
                action_url=gather_url,
                transfer_number=transfer_number,
            ),
            media_type="application/xml",
        )

    session_id = f"twilio-{call_sid}"
    raw_history = db.get_session_history(session_id, tenant_id=tenant["id"], limit=8)
    history = [ConversationTurn(role=item["role"], content=item["content"]) for item in raw_history]  # type: ignore[arg-type]

    try:
        turn = await run_voice_turn(
            db=db,
            settings=settings,
            session_id=session_id,
            tenant_id=tenant["id"],
            voice=settings.tts_voice,
            tts_mode="none",
            text_input=spoken_input,
            history=history,
            caller_phone=caller_phone,
        )
        reply_text = turn.reply
    except Exception as exc:
        print(f"[Twilio GATHER ERROR] {exc}", flush=True)
        reply_text = (
            "Sorry, I had a brief technical issue. Could you please repeat that?"
            if is_en
            else "Entschuldigung, es gab ein kurzes technisches Problem. Könnten Sie das bitte wiederholen?"
        )

    twiml = build_twiml_gather_reply(
        tenant,
        integration,
        reply_text,
        action_url=gather_url,
        end_call=(intent == "hangup"),
        caller_text=spoken_input,
    )
    return Response(content=twiml, media_type="application/xml")


@router.post("/api/telephony/simulate-call", response_model=SimulatedCallResponse)
async def simulate_inbound_call(
    payload: SimulatedCallRequest,
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SimulatedCallResponse:
    """Simulate a real Twilio/Sipgate inbound phone call routed by German DID number."""
    tenant = db.get_tenant_by_phone(payload.to_number)
    if tenant is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No customer tenant is assigned to phone number '{payload.to_number}'.",
        )

    integration = db.get_tenant_integration(tenant["id"])
    db.record_notification(
        tenant_id=tenant["id"],
        channel="pstn_inbound",
        recipient=payload.to_number,
        status="answered_simulated",
        summary=f"Simulated call from {payload.from_number} → {tenant['id']}",
        payload={"from": payload.from_number, "to": payload.to_number},
    )
    twiml_preview = build_twiml_greeting(tenant, integration)

    try:
        turn = await run_voice_turn(
            db=db,
            settings=settings,
            session_id=f"pstn-{tenant['id']}",
            tenant_id=tenant["id"],
            voice=settings.tts_voice,
            tts_mode=payload.tts_mode,
            text_input=payload.utterance,
            caller_phone=payload.from_number,
        )
    except VoiceProviderError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    notifications = [
        NotificationEventOut(**evt) for evt in db.list_notifications(tenant["id"], limit=15)
    ]
    refreshed_tenant = db.get_tenant(tenant["id"]) or tenant
    return SimulatedCallResponse(
        matched_tenant=TenantOut(**refreshed_tenant),
        twiml_preview=twiml_preview,
        voice_turn=turn,
        notifications=notifications,
    )


@router.post("/api/voice/turn", response_model=VoiceTurnResponse)
async def post_voice_turn(
    payload: VoiceTurnRequest,
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> VoiceTurnResponse:
    """Run a tenant-scoped voice turn from a text transcript."""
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
            tenant_id=payload.tenant_id,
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
    tenant_id: str = Form(default=DEFAULT_TENANT_ID),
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
            tenant_id=tenant_id,
            voice=voice,
            tts_mode=tts_mode,
            audio_bytes=audio_bytes,
            audio_filename=file.filename or "speech.wav",
            audio_content_type=file.content_type or "audio/wav",
        )
    except VoiceProviderError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


@router.get("/api/ops/state")
async def get_ops_state(
    tenant_id: str = Query(default=DEFAULT_TENANT_ID),
    db: Database = Depends(get_db),
) -> dict[str, Any]:
    """Return strictly tenant-scoped appointments, callbacks, orders, tickets, and latency KPIs."""
    return db.get_ops_state(tenant_id=tenant_id)


@router.post("/api/evals/run", response_model=VoiceEvalSummary)
async def run_voice_evals(
    use_live_llm: bool = False,
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> VoiceEvalSummary:
    """Run 10-case multi-tenant benchmark covering booking, double-book guard, reschedule, cancel, and tenant isolation."""
    benchmark_cases: list[dict[str, Any]] = [
        {
            "id": "med_book_german_gkv",
            "tenant_id": "praxis-dr-weber",
            "query": "Ich möchte morgen um 10:30 AM einen Termin für Max Mustermann buchen, GKV, Neupatient, Geburtsdatum 12.04.1991, Tel 0176 5551234",
            "expected_tool": "book_appointment",
            "must_contain": ["APT-"],
            "expect_result_flag": ("booked", True),
        },
        {
            "id": "med_double_booking_blocked",
            "tenant_id": "praxis-dr-weber",
            "query": "Book an appointment for Lisa Braun tomorrow at 08:30 AM",
            "expected_tool": "book_appointment",
            "expect_result_flag": ("booked", False),
        },
        {
            "id": "med_find_appointment",
            "tenant_id": "praxis-dr-weber",
            "query": "Meinen Termin APT-MED101 prüfen",
            "expected_tool": "find_appointments",
            "must_contain": ["APT-MED101"],
            "expect_result_flag": ("found", True),
        },
        {
            "id": "med_reschedule_appointment",
            "tenant_id": "praxis-dr-weber",
            "query": "Meinen Termin APT-MED101 verschieben auf tomorrow 03:30 PM",
            "expected_tool": "reschedule_appointment",
            "must_contain": ["APT-MED101"],
            "expect_result_flag": ("rescheduled", True),
        },
        {
            "id": "med_cancel_frees_slot",
            "tenant_id": "praxis-dr-weber",
            "query": "Bitte stornieren Sie Termin APT-MED102",
            "expected_tool": "cancel_appointment",
            "must_contain": ["APT-MED102"],
            "expect_result_flag": ("cancelled", True),
        },
        {
            "id": "tenant_isolation_no_leak",
            "tenant_id": "rheintech-agency",
            "query": "Cancel appointment APT-MED101",
            "expected_tool": "cancel_appointment",
            "expect_result_flag": ("cancelled", False),
        },
        {
            "id": "agency_leave_callback",
            "tenant_id": "rheintech-agency",
            "query": "Leave an urgent callback message for Jonas Klein, +49 170 4442211, needs React devs",
            "expected_tool": "leave_callback_message",
            "must_contain": ["CBK-"],
            "expect_result_flag": ("created", True),
        },
        {
            "id": "tax_book_consultation",
            "tenant_id": "kanzlei-mueller",
            "query": "Termin buchen für Lukas Becker tomorrow at 10:00 AM, GmbH Jahresabschluss",
            "expected_tool": "book_appointment",
            "must_contain": ["APT-"],
            "expect_result_flag": ("booked", True),
        },
        {
            "id": "ops_lookup_order_1002",
            "tenant_id": "acme-ops",
            "query": "Check the shipping status and ETA of order ORD-1002.",
            "expected_tool": "lookup_order",
            "must_contain": ["ORD-1002"],
            "expect_result_flag": ("found", True),
        },
        {
            "id": "ops_create_p1_ticket",
            "tenant_id": "acme-ops",
            "query": "Open a P1 support ticket for webhook timeout spikes on Edge Gateway.",
            "expected_tool": "create_support_ticket",
            "must_contain": ["TKT-"],
            "expect_result_flag": ("created", True),
        },
    ]

    results: list[VoiceEvalCaseResult] = []
    passed_count = 0
    total_latencies: list[int] = []
    used_provider = "mock"
    used_model = "mock-voice-llm-v2"

    for case in benchmark_cases:
        resp = await run_voice_turn(
            db=db,
            settings=settings,
            session_id="eval-benchmark",
            tenant_id=case["tenant_id"],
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

        flag_ok = True
        flag_spec = case.get("expect_result_flag")
        if flag_spec and resp.tool_calls:
            fk, fv = flag_spec
            flag_ok = resp.tool_calls[0].result.get(fk) == fv
        elif flag_spec:
            flag_ok = False

        word_count = len(resp.reply.split())
        concise_ok = word_count <= 80 and "**" not in resp.reply and "\n- " not in resp.reply
        must_contain = case.get("must_contain") or []
        contains_ok = all(tok.lower() in resp.reply.lower() for tok in must_contain)

        case_passed = tool_ok and flag_ok and concise_ok and contains_ok
        if case_passed:
            passed_count += 1

        reasons: list[str] = []
        if not tool_ok:
            reasons.append(f"Expected tool {expected_tool}, got {called_tools}")
        if not flag_ok:
            reasons.append(f"Tool result flag mismatch (expected {flag_spec})")
        if not concise_ok:
            reasons.append(f"Spoken reply not concise/clean ({word_count} words)")
        if not contains_ok:
            reasons.append(f"Missing terms {must_contain}")

        results.append(
            VoiceEvalCaseResult(
                id=case["id"],
                tenant_id=case["tenant_id"],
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
    """Real-time bidirectional WebSocket streaming multi-tenant audio/text turns and barge-in."""
    await websocket.accept()
    history: list[ConversationTurn] = []
    last_tenant_id = ""

    async def emit_event(event: dict[str, Any]) -> None:
        await websocket.send_json(event)

    try:
        while True:
            payload = await websocket.receive_json()
            msg_type = payload.get("type")
            tenant_id = str(payload.get("tenant_id") or DEFAULT_TENANT_ID)
            session_id = str(payload.get("session_id") or "ws-session")
            voice = str(payload.get("voice") or settings.tts_voice)
            tts_mode = payload.get("tts_mode") or "auto"
            if tts_mode not in ("auto", "browser", "none"):
                tts_mode = "auto"

            if tenant_id != last_tenant_id:
                history = []
                last_tenant_id = tenant_id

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
                        tenant_id=tenant_id,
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
                        tenant_id=tenant_id,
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
