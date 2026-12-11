"""End-to-end API, WebSocket, tool-calling, and Groq provider tests for VoxOps."""

from __future__ import annotations

import io
import wave
from collections.abc import Generator
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.db.database import Database
from app.dependencies import get_db, get_ws_db
from app.main import app
from app.voice.providers import GroqVoiceProvider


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
    db = Database(tmp_path / "voxops_test.db")
    db.seed_demo_data(force=True)
    test_settings = Settings(_env_file=None, voice_provider="mock")
    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_ws_db] = lambda: db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()
    db.close()


def test_health_and_seeded_ops_state(client: TestClient) -> None:
    health = client.get("/api/health")
    assert health.status_code == 200
    h_data = health.json()
    assert h_data["status"] == "ok"
    assert h_data["app"] == "VoxOps"
    assert "troy" in h_data["voices"]

    ops = client.get("/api/ops/state").json()
    assert len(ops["orders"]) == 4
    assert len(ops["appointments"]) >= 2
    assert len(ops["support_tickets"]) >= 1


def test_voice_turn_lookup_and_mutations_persist_in_sqlite(client: TestClient) -> None:
    r_order = client.post(
        "/api/voice/turn",
        json={"message": "Check status of order ORD-1002", "tts_mode": "none"},
    )
    assert r_order.status_code == 200
    d_order = r_order.json()
    assert d_order["tool_calls"][0]["name"] == "lookup_order"
    assert "ORD-1002" in d_order["reply"]
    assert d_order["latency"]["total_ms"] >= 1

    r_book = client.post(
        "/api/voice/turn",
        json={
            "message": "Book an onboarding call for Elena Vance tomorrow at 11:30 AM",
            "tts_mode": "none",
        },
    )
    assert r_book.status_code == 200
    assert r_book.json()["tool_calls"][0]["name"] == "book_appointment"

    r_ticket = client.post(
        "/api/voice/turn",
        json={
            "message": "Open a P1 ticket for webhook timeout outage",
            "tts_mode": "none",
        },
    )
    assert r_ticket.status_code == 200
    assert r_ticket.json()["tool_calls"][0]["name"] == "create_support_ticket"

    ops = client.get("/api/ops/state").json()
    assert any(a["customer_name"] == "Elena Vance" for a in ops["appointments"])
    assert any(t["priority"] == "P1" for t in ops["support_tickets"])


def test_multipart_audio_upload_runs_full_pipeline(client: TestClient) -> None:
    wav_data = _make_wav_bytes()
    resp = client.post(
        "/api/voice/audio",
        files={"file": ("sample.wav", wav_data, "audio/wav")},
        data={"session_id": "audio-test", "voice": "troy", "tts_mode": "auto"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["input_mode"] == "audio"
    assert body["latency"]["stt_ms"] >= 1
    assert body["tool_calls"][0]["name"] == "lookup_order"


def test_websocket_voice_session_and_barge_in_interrupt(client: TestClient) -> None:
    with client.websocket_connect("/ws/voice") as ws:
        ws.send_json(
            {
                "type": "text_turn",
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
        complete = events[-1]["turn"]
        assert "ORD-1003" in complete["reply"]
        assert complete["tts_engine"] == "browser_fallback"

        ws.send_json({"type": "interrupt", "session_id": "ws-test-1"})
        interrupted_ev = ws.receive_json()
        assert interrupted_ev["type"] == "interrupted"


async def test_groq_voice_provider_stt_tools_and_orpheus_400_fallback() -> None:
    settings = Settings(
        _env_file=None,
        voice_provider="groq",
        groq_api_key="gsk_fake_test_key",
    )
    provider = GroqVoiceProvider(settings)

    mock_stt = httpx.Response(status_code=200, json={"text": "Check order ORD-1001"})
    with patch("httpx.AsyncClient.post", new=AsyncMock(return_value=mock_stt)):
        stt_res = await provider.transcribe(_make_wav_bytes(), "test.wav", "audio/wav")
    assert stt_res.text == "Check order ORD-1001"

    mock_llm = httpx.Response(
        status_code=200,
        json={
            "model": "qwen/qwen3.8-27b",
            "choices": [
                {
                    "message": {
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "tc_1",
                                "function": {
                                    "name": "lookup_order",
                                    "arguments": '{"order_id": "ORD-1001"}',
                                },
                            }
                        ],
                    }
                }
            ],
            "usage": {"prompt_tokens": 20, "completion_tokens": 12, "total_tokens": 32},
        },
    )
    with patch("httpx.AsyncClient.post", new=AsyncMock(return_value=mock_llm)):
        llm_res = await provider.chat_with_tools([{"role": "user", "content": "Check ORD-1001"}])
    assert len(llm_res.tool_calls) == 1
    assert llm_res.tool_calls[0].name == "lookup_order"

    # Verify Orpheus 400 terms acceptance gracefully degrades to browser_fallback
    mock_orpheus_400 = httpx.Response(
        status_code=400,
        json={"error": {"message": "The model `canopylabs/orpheus-v1-english` requires terms acceptance."}},
    )
    with patch("httpx.AsyncClient.post", new=AsyncMock(return_value=mock_orpheus_400)):
        tts_res = await provider.synthesize("Hello there.", voice="troy")
    assert tts_res.audio_base64 is None
    assert tts_res.engine == "browser_fallback"
    assert "terms acceptance" in (tts_res.fallback_reason or "").lower()


def test_voice_eval_benchmark_passes_all_cases(client: TestClient) -> None:
    resp = client.post("/api/evals/run?use_live_llm=false")
    assert resp.status_code == 200
    summary = resp.json()
    assert summary["total_cases"] == 6
    assert summary["passed_cases"] == 6
    assert summary["pass_rate"] == 1.0
