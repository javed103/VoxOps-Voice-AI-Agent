"""Multi-tenant API, migration, appointment-lifecycle, isolation, WS, and eval tests for VoxOps."""

from __future__ import annotations

import io
import sqlite3
import wave
from collections.abc import Generator
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import DEFAULT_DB_PATH, Settings, get_settings
from app.db.database import Database
from app.dependencies import get_db, get_ws_db
from app.main import app
from app.voice.pipeline import build_tenant_system_prompt
from app.voice.providers import (
    GroqVoiceProvider,
    TTSResult,
    detect_german_text,
    synthesize_edge_tts,
)
from app.voice.telephony import (
    build_confirmation_email,
    build_twiml_gather_reply,
    send_smtp_email,
    send_twilio_sms,
)


def _make_wav_bytes() -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * 4000)
    return buf.getvalue()


@pytest.fixture()
def client(tmp_path: Path) -> Generator[TestClient, None, None]:
    db = Database(tmp_path / "voxops_mt_test.db")
    db.seed_demo_data(force=True)
    test_settings = Settings(_env_file=None, voice_provider="mock")
    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_ws_db] = lambda: db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()
    db.close()


def test_legacy_v1_database_auto_migrates_cleanly(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_v1.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE orders (order_id TEXT PRIMARY KEY, customer_name TEXT, item TEXT, status TEXT, eta TEXT, carrier TEXT, updated_at TEXT);
        CREATE TABLE appointments (id TEXT PRIMARY KEY, customer_name TEXT, slot TEXT, topic TEXT, status TEXT, created_at TEXT);
        CREATE TABLE support_tickets (id TEXT PRIMARY KEY, customer_name TEXT, priority TEXT, issue_summary TEXT, status TEXT, created_at TEXT);
        CREATE TABLE voice_turns (id TEXT PRIMARY KEY, session_id TEXT, input_mode TEXT, transcript TEXT, reply TEXT, tool_calls_json TEXT, stt_ms INTEGER, llm_ms INTEGER, tool_ms INTEGER, tts_ms INTEGER, total_ms INTEGER, tts_engine TEXT, interrupted INTEGER, created_at TEXT);
        INSERT INTO appointments VALUES ('APT-OLD1', 'Legacy User', 'tomorrow 10:00 AM', 'Old Call', 'confirmed', '2026-01-01T00:00:00Z');
        """
    )
    conn.commit()
    conn.close()

    db = Database(db_path)
    try:
        db.seed_demo_data(force=False)
        acme_apts = db.list_appointments("acme-ops")
        assert any(a["id"] == "APT-OLD1" for a in acme_apts)
        assert len(db.list_tenants()) == 4
    finally:
        db.close()


def test_seeded_tenants_and_onboarding_new_customer(client: TestClient) -> None:
    health = client.get("/api/health").json()
    assert health["total_tenants"] == 4

    tenants = client.get("/api/tenants").json()
    ids = [t["id"] for t in tenants]
    assert "praxis-dr-weber" in ids
    assert "rheintech-agency" in ids
    assert "kanzlei-mueller" in ids
    assert "acme-ops" in ids

    created = client.post(
        "/api/tenants",
        json={
            "name": "Zahnarztpraxis Dr. Klein Köln",
            "industry": "medical",
            "phone_number": "+49 221 900888",
            "language": "bilingual",
            "business_hours": "Mo–Fr 08:00–17:00",
        },
    )
    assert created.status_code == 201
    data = created.json()
    assert "zahnarztpraxis-dr-klein" in data["id"]
    assert "cancel_appointment" in data["enabled_tools"]


def test_doctor_appointment_lifecycle_and_double_book_guard(client: TestClient) -> None:
    # 1. Book a new German GKV patient appointment
    book = client.post(
        "/api/voice/turn",
        json={
            "tenant_id": "praxis-dr-weber",
            "message": "Ich möchte morgen um 10:30 AM einen Termin für Max Mustermann buchen, GKV, Neupatient, Geburtsdatum 12.04.1991, Tel 0176 5551234",
            "tts_mode": "none",
        },
    ).json()
    assert book["tool_calls"][0]["name"] == "book_appointment"
    assert book["tool_calls"][0]["result"]["booked"] is True
    assert book["tool_calls"][0]["result"]["details"]["insurance_type"] == "GKV"
    assert book["tool_calls"][0]["result"]["details"]["patient_status"] == "Neupatient"
    apt_id = book["tool_calls"][0]["result"]["id"]

    # 2. Attempt double-booking the exact same slot -> must be blocked!
    dup = client.post(
        "/api/voice/turn",
        json={
            "tenant_id": "praxis-dr-weber",
            "message": "Book an appointment for Lisa Braun tomorrow at 10:30 AM",
            "tts_mode": "none",
        },
    ).json()
    assert dup["tool_calls"][0]["result"]["booked"] is False
    assert dup["tool_calls"][0]["result"]["conflict"] is True

    # 3. Reschedule APT-MED101
    resched = client.post(
        "/api/voice/turn",
        json={
            "tenant_id": "praxis-dr-weber",
            "message": "Meinen Termin APT-MED101 verschieben auf tomorrow 03:30 PM",
            "tts_mode": "none",
        },
    ).json()
    assert resched["tool_calls"][0]["result"]["rescheduled"] is True
    assert resched["tool_calls"][0]["result"]["slot"] == "tomorrow 03:30 PM"

    # 4. Cancel the newly booked appointment -> frees tomorrow 10:30 AM
    cancel = client.post(
        "/api/voice/turn",
        json={
            "tenant_id": "praxis-dr-weber",
            "message": f"Bitte stornieren Sie Termin {apt_id}",
            "tts_mode": "none",
        },
    ).json()
    assert cancel["tool_calls"][0]["result"]["cancelled"] is True
    assert cancel["tool_calls"][0]["result"]["freed_slot"] == "tomorrow 10:30 AM"

    # 5. Re-book freed slot succeeds
    rebook = client.post(
        "/api/voice/turn",
        json={
            "tenant_id": "praxis-dr-weber",
            "message": "Book an appointment for Lisa Braun tomorrow at 10:30 AM",
            "tts_mode": "none",
        },
    ).json()
    assert rebook["tool_calls"][0]["result"]["booked"] is True


def test_cross_tenant_isolation_and_agency_callback(client: TestClient) -> None:
    # Agency cannot find or cancel Doctor's appointment APT-MED101
    find_cross = client.post(
        "/api/voice/turn",
        json={
            "tenant_id": "rheintech-agency",
            "message": "Find appointment APT-MED101",
            "tts_mode": "none",
        },
    ).json()
    assert find_cross["tool_calls"][0]["result"]["found"] is False

    cancel_cross = client.post(
        "/api/voice/turn",
        json={
            "tenant_id": "rheintech-agency",
            "message": "Cancel appointment APT-MED101",
            "tts_mode": "none",
        },
    ).json()
    assert cancel_cross["tool_calls"][0]["result"]["cancelled"] is False

    # Doctor's appointment APT-MED101 must remain confirmed
    med_state = client.get("/api/ops/state?tenant_id=praxis-dr-weber").json()
    med_101 = next(a for a in med_state["appointments"] if a["id"] == "APT-MED101")
    assert med_101["status"] == "confirmed"

    # Agency callback capture works & is isolated to rheintech-agency
    cb = client.post(
        "/api/voice/turn",
        json={
            "tenant_id": "rheintech-agency",
            "message": "Leave an urgent callback message for Jonas Klein, +49 170 4442211, needs React devs",
            "tts_mode": "none",
        },
    ).json()
    assert cb["tool_calls"][0]["name"] == "leave_callback_message"
    assert cb["tool_calls"][0]["result"]["urgency"] == "urgent"
    assert len(client.get("/api/ops/state?tenant_id=rheintech-agency").json()["callbacks"]) >= 2
    assert len(client.get("/api/ops/state?tenant_id=praxis-dr-weber").json()["callbacks"]) == 0


def test_multipart_audio_and_websocket_with_tenant(client: TestClient) -> None:
    wav_data = _make_wav_bytes()
    resp = client.post(
        "/api/voice/audio",
        files={"file": ("sample.wav", wav_data, "audio/wav")},
        data={"tenant_id": "acme-ops", "session_id": "audio-test", "voice": "troy", "tts_mode": "auto"},
    )
    assert resp.status_code == 200
    assert resp.json()["tool_calls"][0]["name"] == "lookup_order"

    with client.websocket_connect("/ws/voice") as ws:
        ws.send_json(
            {
                "type": "text_turn",
                "tenant_id": "acme-ops",
                "text": "What is the status of order ORD-1003?",
                "session_id": "ws-test-1",
                "voice": "troy",
                "tts_mode": "browser",
            }
        )
        events = []
        while True:
            ev = ws.receive_json()
            events.append(ev)
            if ev.get("type") == "turn_complete":
                break
        assert any(e["type"] == "stage_update" for e in events)
        assert any(e["type"] == "tool_event" for e in events)
        assert "ORD-1003" in events[-1]["turn"]["reply"]

        ws.send_json({"type": "interrupt", "tenant_id": "acme-ops", "session_id": "ws-test-1"})
        assert ws.receive_json()["type"] == "interrupted"


async def test_groq_voice_provider_stt_tools_and_orpheus_400_fallback() -> None:
    provider = GroqVoiceProvider(Settings(_env_file=None, voice_provider="groq", groq_api_key="gsk_fake"))

    with patch("httpx.AsyncClient.post", new=AsyncMock(return_value=httpx.Response(200, json={"text": "Hallo"}))):
        stt_res = await provider.transcribe(_make_wav_bytes(), "test.wav", "audio/wav")
    assert stt_res.text == "Hallo"

    mock_orpheus_400 = httpx.Response(
        status_code=400,
        json={"error": {"message": "The model `canopylabs/orpheus-v1-english` requires terms acceptance."}},
    )
    with patch("httpx.AsyncClient.post", new=AsyncMock(return_value=mock_orpheus_400)):
        tts_res = await provider.synthesize("Guten Tag.", voice="troy")
    assert tts_res.engine == "browser_fallback"


def test_multitenant_10_case_voice_eval_passes(client: TestClient) -> None:
    resp = client.post("/api/evals/run?use_live_llm=false")
    assert resp.status_code == 200
    summary = resp.json()
    assert summary["total_cases"] == 10
    assert summary["passed_cases"] == 10
    assert summary["pass_rate"] == 1.0


def test_twilio_incoming_webhook_returns_twiml_xml(client: TestClient) -> None:
    resp = client.post(
        "/api/telephony/twilio/incoming",
        data={"To": "+49 241 900100", "From": "+49 176 5550001", "CallSid": "CA12345"},
    )
    assert resp.status_code == 200
    assert "application/xml" in resp.headers.get("content-type", "")
    assert "<Response>" in resp.text
    assert "Hausarztpraxis Dr. Weber" in resp.text
    assert "digitalen Telefonassistenten" in resp.text

    not_found = client.post(
        "/api/telephony/twilio/incoming",
        data={"To": "+49 999 000000"},
    )
    assert not_found.status_code == 404


def test_simulate_inbound_call_and_post_turn_dispatch(client: TestClient) -> None:
    resp = client.post(
        "/api/telephony/simulate-call",
        json={
            "to_number": "+49241900100",
            "from_number": "+49 176 88990011",
            "utterance": "Ich möchte morgen um 10:30 AM einen Termin für Julia Weber buchen, GKV, Neupatient, Tel 0176 88990011",
            "tts_mode": "none",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["matched_tenant"]["id"] == "praxis-dr-weber"
    assert "<Gather" in data["twiml_preview"]
    assert data["voice_turn"]["tool_calls"][0]["name"] == "book_appointment"
    channels = {n["channel"] for n in data["notifications"]}
    assert "pstn_inbound" in channels
    assert "calendar_sync" in channels
    assert "sms" in channels


def test_tenant_integrations_get_and_update(client: TestClient) -> None:
    get_res = client.get("/api/tenants/praxis-dr-weber/integrations")
    assert get_res.status_code == 200
    assert get_res.json()["telephony_provider"] == "twilio"

    put_res = client.put(
        "/api/tenants/praxis-dr-weber/integrations",
        json={
            "telephony_provider": "sipgate",
            "calendar_provider": "calcom",
            "calendar_webhook_url": "https://example.de/cal-hook",
            "calendar_id": "dr-weber-main",
            "sms_confirmations": False,
            "email_confirmations": True,
            "fallback_transfer_number": "+49 241 900188",
            "dsgvo_disclosure": "DSGVO Hinweis Praxis Dr. Weber.",
        },
    )
    assert put_res.status_code == 200
    updated = put_res.json()
    assert updated["telephony_provider"] == "sipgate"
    assert updated["calendar_provider"] == "calcom"
    assert updated["calendar_id"] == "dr-weber-main"
    assert updated["sms_confirmations"] is False
    assert updated["fallback_transfer_number"] == "+49 241 900188"


def test_update_tenant_phone_and_forwarded_from_routing(client: TestClient) -> None:
    patch_res = client.patch(
        "/api/tenants/praxis-dr-weber/phone",
        json={"phone_number": "+49 176 77880390"},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["phone_number"] == "+49 176 77880390"

    # German local format 0176... matches stored +49 176...
    incoming_local = client.post(
        "/api/telephony/twilio/incoming",
        data={"To": "017677880390", "From": "+49 170 1112233", "CallSid": "CA-LOCAL-1"},
    )
    assert incoming_local.status_code == 200
    assert "Hausarztpraxis Dr. Weber" in incoming_local.text
    assert "tenant_id=praxis-dr-weber" in incoming_local.text

    # ForwardedFrom routes call even if Twilio To is a separate trunk number
    incoming_fwd = client.post(
        "/api/telephony/twilio/incoming",
        data={
            "To": "+15551234567",
            "ForwardedFrom": "0049 176 77880390",
            "From": "+49 170 1112233",
            "CallSid": "CA-FWD-1",
        },
    )
    assert incoming_fwd.status_code == 200
    assert "Hausarztpraxis Dr. Weber" in incoming_fwd.text

    missing = client.patch("/api/tenants/does-not-exist/phone", json={"phone_number": "+49 176 000"})
    assert missing.status_code == 404


def test_twilio_live_gather_multiturn_transfer_and_hangup(client: TestClient) -> None:
    call_sid = "CA-MULTI-42"
    caller = "+49 176 99887766"

    # Turn 1: Ask for available slots
    t1 = client.post(
        "/api/telephony/twilio/gather?tenant_id=praxis-dr-weber",
        data={
            "CallSid": call_sid,
            "From": caller,
            "To": "+49 241 900100",
            "SpeechResult": "Welche Termine sind morgen frei?",
        },
    )
    assert t1.status_code == 200
    assert "application/xml" in t1.headers.get("content-type", "")
    assert "<Gather" in t1.text
    assert "Polly." in t1.text

    # Turn 2: Book appointment in the same CallSid session (history + Caller ID)
    t2 = client.post(
        "/api/telephony/twilio/gather?tenant_id=praxis-dr-weber",
        data={
            "CallSid": call_sid,
            "From": caller,
            "To": "+49 241 900100",
            "SpeechResult": "Ich möchte morgen um 10:30 AM einen Termin für Anna Schmidt buchen, GKV, Tel 0176 99887766",
        },
    )
    assert t2.status_code == 200
    assert "APT-" in t2.text
    assert "<Gather" in t2.text

    # Verify history recorded for this CallSid & appointment saved
    ops = client.get("/api/ops/state?tenant_id=praxis-dr-weber").json()
    session_turns = [t for t in ops["recent_turns"] if t["session_id"] == f"twilio-{call_sid}"]
    assert len(session_turns) == 2

    # Turn 3: Request human transfer -> emits <Dial> to fallback_transfer_number
    t3 = client.post(
        "/api/telephony/twilio/gather?tenant_id=praxis-dr-weber",
        data={
            "CallSid": call_sid,
            "From": caller,
            "To": "+49 241 900100",
            "SpeechResult": "Bitte verbinden Sie mich mit einem Mitarbeiter",
        },
    )
    assert t3.status_code == 200
    assert "<Dial>+49 241 900199</Dial>" in t3.text

    # Turn 4: Goodbye -> emits <Hangup/>
    t4 = client.post(
        "/api/telephony/twilio/gather?tenant_id=praxis-dr-weber",
        data={
            "CallSid": call_sid,
            "From": caller,
            "To": "+49 241 900100",
            "SpeechResult": "Vielen Dank, das war alles, auf Wiederhören!",
        },
    )
    assert t4.status_code == 200
    assert "<Hangup/>" in t4.text


async def test_send_twilio_sms_live_rest_call() -> None:
    cfg = Settings(
        _env_file=None,
        twilio_account_sid="AC1234567890",
        twilio_auth_token="secret_token",
        twilio_sms_from="+15005550006",
    )
    captured: dict[str, object] = {}

    async def fake_post(self, url, auth=None, data=None):  # type: ignore[no-untyped-def]
        captured["url"] = url
        captured["auth"] = auth
        captured["data"] = data
        return httpx.Response(201, json={"sid": "SM999888"})

    with patch("httpx.AsyncClient.post", new=fake_post):
        status_label, meta = await send_twilio_sms(
            settings=cfg,
            to_number="0176 77880390",
            body="Ihr Termin ist bestätigt.",
        )

    assert status_label == "sent_twilio"
    assert meta["twilio_sid"] == "SM999888"
    assert meta["to"] == "+4917677880390"
    assert captured["url"] == "https://api.twilio.com/2010-04-01/Accounts/AC1234567890/Messages.json"
    assert captured["auth"] == ("AC1234567890", "secret_token")
    assert captured["data"] == {
        "From": "+15005550006",
        "To": "+4917677880390",
        "Body": "Ihr Termin ist bestätigt.",
    }


def test_twilio_outbound_try_it_out_call_routing(client: TestClient) -> None:
    # Simulate Twilio One Console "Try out Voice -> Start a call -> Custom"
    incoming = client.post(
        "/api/telephony/twilio/incoming?tenant_id=praxis-dr-weber",
        data={
            "To": "+4917677880390",
            "From": "+4915888623971",
            "Direction": "outbound-api",
            "CallSid": "CA-OUTBOUND-1",
        },
    )
    assert incoming.status_code == 200
    assert "Hausarztpraxis Dr. Weber" in incoming.text
    assert "<Gather" in incoming.text
    assert "tenant_id=praxis-dr-weber" in incoming.text

    # Also resolve outbound call via From DID when tenant_id query param is omitted
    client.patch("/api/tenants/praxis-dr-weber/phone", json={"phone_number": "+4915888623971"})
    gather = client.post(
        "/api/telephony/twilio/gather",
        data={
            "To": "+4917677880390",
            "From": "+4915888623971",
            "Direction": "outbound-api",
            "CallSid": "CA-OUTBOUND-1",
            "SpeechResult": "Welche Termine sind morgen frei?",
        },
    )
    assert gather.status_code == 200
    assert "application/xml" in gather.headers.get("content-type", "")
    assert "<Gather" in gather.text


def test_twilio_twiml_german_compatible_and_get_webhook(client: TestClient) -> None:
    root = client.get("/")
    assert root.status_code == 200
    assert root.json()["status"] == "ok"

    incoming = client.get("/api/telephony/twilio/incoming?tenant_id=praxis-dr-weber")
    assert incoming.status_code == 200
    assert "application/xml" in incoming.headers.get("content-type", "")
    assert "<Gather" in incoming.text
    assert 'speechModel="phone_call"' not in incoming.text

    cfg = Settings(_env_file=None, database_path="")
    assert cfg.database_path == DEFAULT_DB_PATH


def test_twilio_absolute_https_gather_action_behind_tunnel(client: TestClient) -> None:
    tunnel_headers = {
        "Host": "portions-cindy-sku-paper.trycloudflare.com",
        "X-Forwarded-Proto": "https",
    }
    expected_action = (
        'action="https://portions-cindy-sku-paper.trycloudflare.com'
        '/api/telephony/twilio/gather?tenant_id=praxis-dr-weber"'
    )

    incoming = client.post(
        "/api/telephony/twilio/incoming?tenant_id=praxis-dr-weber",
        data={
            "To": "+4917677880390",
            "From": "+4915888623971",
            "Direction": "outbound-api",
            "CallSid": "CA-TUNNEL-1",
        },
        headers=tunnel_headers,
    )
    assert incoming.status_code == 200
    assert expected_action in incoming.text

    gather = client.post(
        "/api/telephony/twilio/gather?tenant_id=praxis-dr-weber",
        data={
            "To": "+4917677880390",
            "From": "+4915888623971",
            "Direction": "outbound-api",
            "CallSid": "CA-TUNNEL-1",
            "SpeechResult": "Do you speak English?",
        },
        headers=tunnel_headers,
    )
    assert gather.status_code == 200
    assert expected_action in gather.text


def test_bilingual_instant_english_switch_twiml_and_prompt() -> None:
    tenant = {
        "id": "praxis-dr-weber",
        "name": "Praxis Dr. Weber",
        "industry": "medical",
        "phone_number": "+49 15888 623971",
        "language": "bilingual",
        "business_hours": "Mo-Fr 08:00-18:00",
        "intake_fields": ["patient_name", "insurance_type", "date_of_birth", "reason_for_visit"],
        "enabled_tools": ["list_available_slots", "book_appointment"],
        "custom_instructions": "",
    }
    twiml = build_twiml_gather_reply(
        tenant=tenant,
        integration={},
        reply_text="Hallo, I can help in English.",
        caller_text="Hallo, wie heißt das speak english?",
    )
    assert 'voice="Polly.Joanna"' in twiml
    assert 'language="en-US"' in twiml

    prompt = build_tenant_system_prompt(tenant, caller_phone="+4917677880390")
    assert "100% pure English" in prompt
    assert "2 to 3 short turns" in prompt
    assert "NEVER re-ask any detail" in prompt
    assert "IMMEDIATELY call list_available_slots" in prompt


async def test_send_smtp_email_live_and_confirmation_body() -> None:
    tenant = {
        "id": "praxis-dr-weber",
        "name": "Praxis Dr. Weber",
        "phone_number": "+49 15888 623971",
        "business_hours": "Mo-Fr 08:00-18:00",
    }
    record = {
        "id": "APT-EMAIL1",
        "customer_name": "Javed Amin",
        "phone": "+4917677880390",
        "slot": "tomorrow 10:30 AM",
        "topic": "Fever",
        "details": {"insurance_type": "GKV", "date_of_birth": "13.01.1995", "patient_status": "Neupatient"},
    }
    subject, body = build_confirmation_email(tenant, "booked", record)
    assert "APT-EMAIL1" in subject
    assert "Javed Amin" in body
    assert "GKV" in body
    assert "13.01.1995" in body
    assert "tomorrow 10:30 AM" in body

    cfg = Settings(
        _env_file=None,
        smtp_host="smtp.gmail.com",
        smtp_port=587,
        smtp_username="sender@gmail.com",
        smtp_password="app_password_1234",
        smtp_from_email="sender@gmail.com",
        smtp_use_tls=True,
    )
    called: list[str] = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=10):  # type: ignore[no-untyped-def]
            called.append(f"init:{host}:{port}")

        def __enter__(self):  # type: ignore[no-untyped-def]
            return self

        def __exit__(self, *args):  # type: ignore[no-untyped-def]
            return False

        def starttls(self) -> None:
            called.append("starttls")

        def login(self, user: str, pwd: str) -> None:
            called.append(f"login:{user}")

        def send_message(self, msg) -> None:  # type: ignore[no-untyped-def]
            called.append(f"send:{msg['To']}")

    with patch("app.voice.telephony.smtplib.SMTP", FakeSMTP):
        status_label, meta = await send_smtp_email(cfg, "javed@example.com", subject, body)

    assert status_label == "sent_smtp"
    assert meta["to"] == "javed@example.com"
    assert called == [
        "init:smtp.gmail.com:587",
        "starttls",
        "login:sender@gmail.com",
        "send:javed@example.com",
    ]


def test_notification_email_setting_and_test_email_endpoint(client: TestClient) -> None:
    put_res = client.put(
        "/api/tenants/praxis-dr-weber/integrations",
        json={
            "telephony_provider": "twilio",
            "calendar_provider": "google_calendar",
            "calendar_webhook_url": "",
            "calendar_id": "primary",
            "sms_confirmations": True,
            "email_confirmations": True,
            "notification_email": "javed.amin@example.com",
            "fallback_transfer_number": "+49 241 900199",
            "dsgvo_disclosure": "Hinweis: Digitaler Assistent.",
        },
    )
    assert put_res.status_code == 200
    assert put_res.json()["notification_email"] == "javed.amin@example.com"

    test_res = client.post("/api/tenants/praxis-dr-weber/test-email")
    assert test_res.status_code == 200
    evt = test_res.json()
    assert evt["channel"] == "email"
    assert evt["recipient"] == "javed.amin@example.com"
    assert evt["status"] in ("sent_simulated", "sent_smtp")


def test_send_test_sms_endpoint(client: TestClient) -> None:
    res = client.post(
        "/api/tenants/praxis-dr-weber/test-sms",
        json={"to_number": "+4917677880390"},
    )
    assert res.status_code == 200
    evt = res.json()
    assert evt["channel"] == "sms"
    assert evt["recipient"] == "+4917677880390"
    assert evt["status"] in ("sent_simulated", "sent_twilio")

    missing = client.post(
        "/api/tenants/no-such-tenant/test-sms",
        json={"to_number": "+4917677880390"},
    )
    assert missing.status_code == 404


async def test_edge_tts_language_selection_and_mocked_synthesis() -> None:
    assert detect_german_text("Guten Tag, Ihr Termin ist morgen bestätigt.") is True
    assert detect_german_text("Your appointment is confirmed for tomorrow.") is False

    chosen_voices: list[str] = []

    class FakeCommunicate:
        def __init__(self, text: str, voice: str) -> None:
            chosen_voices.append(voice)

        async def stream(self):  # type: ignore[no-untyped-def]
            yield {"type": "audio", "data": b"FAKE_MP3_BYTES"}

    with patch("edge_tts.Communicate", FakeCommunicate):
        de_res = await synthesize_edge_tts("Guten Tag, Ihr Termin ist morgen.", voice_hint="diana")
        en_res = await synthesize_edge_tts("Hello, your slot is open tomorrow.", voice_hint="troy")

    assert de_res is not None
    assert de_res.engine == "edge_tts"
    assert de_res.mime_type == "audio/mpeg"
    assert de_res.audio_base64 is not None
    assert en_res is not None
    assert chosen_voices == ["de-DE-KatjaNeural", "en-US-GuyNeural"]


def test_tenant_greeting_audio_endpoint(client: TestClient) -> None:
    fake_tts = TTSResult(
        audio_base64="RkFLRV9NUDM=",
        mime_type="audio/mpeg",
        latency_ms=42,
        engine="edge_tts",
        fallback_reason=None,
    )
    with patch("app.api.routes.synthesize_edge_tts", new=AsyncMock(return_value=fake_tts)):
        res = client.get("/api/tenants/praxis-dr-weber/greeting-audio")
    assert res.status_code == 200
    data = res.json()
    assert data["tenant_id"] == "praxis-dr-weber"
    assert "Hausarztpraxis Dr. Weber" in data["text"]
    assert data["tts_engine"] in ("edge_tts", "browser_fallback")

    missing = client.get("/api/tenants/does-not-exist/greeting-audio")
    assert missing.status_code == 404
