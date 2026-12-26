"""Provider-agnostic Voice AI adapters (Groq Whisper + Qwen3.8 + Orpheus TTS, plus bilingual Mock)."""

from __future__ import annotations

import base64
import json
import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.config import Settings

THINK_RE = re.compile(r"<think>.*?</think>", flags=re.DOTALL | re.IGNORECASE)
ORDER_ID_RE = re.compile(r"\bORD-\d{4}\b", flags=re.IGNORECASE)
APT_ID_RE = re.compile(r"\bAPT-[A-Z0-9]{4,8}\b", flags=re.IGNORECASE)
PHONE_RE = re.compile(r"(\+?\d[\d\s\-/]{6,}\d)")
DOB_RE = re.compile(r"\b(\d{1,2}\.\d{1,2}\.\d{4}|\d{4}-\d{2}-\d{2})\b")
SLOT_RE = re.compile(
    r"\b((?:tomorrow|morgen|today|heute|friday|freitag)(?:\s+(?:at|um))?\s+\d{1,2}:\d{2}\s*(?:AM|PM)?)",
    flags=re.IGNORECASE,
)


def _is_german(text: str) -> bool:
    lower = text.lower()
    markers = (
        "termin",
        "morgen",
        "buchen",
        "stornieren",
        "absagen",
        "verschieben",
        "umbuchen",
        "rückruf",
        "guten",
        "bitte",
        "meinen",
        "welche",
        "freie",
        "neupatient",
        "geburtsdatum",
        "frau ",
        "herr ",
    )
    return any(m in lower for m in markers)


def _normalize_slot(raw: str, default: str = "tomorrow 10:30 AM") -> str:
    if not raw:
        return default
    cleaned = (
        raw.replace("morgen", "tomorrow")
        .replace("Morgen", "tomorrow")
        .replace("heute", "today")
        .replace("Heute", "today")
        .replace(" at ", " ")
        .replace(" um ", " ")
    )
    return " ".join(cleaned.split())


class VoiceProviderError(RuntimeError):
    """Raised when STT or LLM upstream calls fail."""


@dataclass(slots=True)
class STTResult:
    text: str
    latency_ms: int
    provider: str
    model: str


@dataclass(slots=True)
class LLMToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(slots=True)
class LLMVoiceResult:
    content: str
    tool_calls: list[LLMToolCall] = field(default_factory=list)
    latency_ms: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    provider: str = "mock"
    model: str = "mock-voice-v2"


@dataclass(slots=True)
class TTSResult:
    audio_base64: str | None
    mime_type: str | None
    latency_ms: int
    engine: str  # "orpheus" | "browser_fallback" | "none"
    fallback_reason: str | None = None


class BaseVoiceProvider(ABC):
    """Abstract voice stack adapter (STT + Tool-Calling LLM + TTS)."""

    provider_name: str
    llm_model: str
    stt_model: str
    tts_model: str
    is_mock: bool = False

    @abstractmethod
    async def transcribe(
        self,
        audio_bytes: bytes,
        filename: str = "speech.webm",
        content_type: str = "audio/webm",
    ) -> STTResult:
        """Transcribe raw audio bytes into text."""

    @abstractmethod
    async def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMVoiceResult:
        """Run a conversational turn optionally returning tool calls."""

    @abstractmethod
    async def synthesize(self, text: str, voice: str = "troy") -> TTSResult:
        """Synthesize spoken audio (or return browser_fallback metadata)."""


class GroqVoiceProvider(BaseVoiceProvider):
    """Groq Cloud Voice stack: Whisper Large V3 Turbo + Qwen3.8 + Orpheus TTS."""

    def __init__(self, settings: Settings) -> None:
        self.api_key = settings.groq_api_key.strip()
        self.base_url = settings.groq_base_url.rstrip("/")
        self.llm_model = settings.llm_model
        self.stt_model = settings.stt_model
        self.tts_model = settings.tts_model
        self.timeout = settings.request_timeout_seconds
        self.provider_name = "groq"
        self.is_mock = False

    async def transcribe(
        self,
        audio_bytes: bytes,
        filename: str = "speech.webm",
        content_type: str = "audio/webm",
    ) -> STTResult:
        url = f"{self.base_url}/audio/transcriptions"
        headers = {"Authorization": f"Bearer {self.api_key}"}
        files = {"file": (filename, audio_bytes, content_type)}
        data = {"model": self.stt_model, "response_format": "json"}

        started = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(url, headers=headers, files=files, data=data)
        except httpx.RequestError as exc:
            raise VoiceProviderError(f"Groq STT request failed ({exc.__class__.__name__}).") from exc

        latency_ms = max(1, int((time.perf_counter() - started) * 1000))
        if resp.status_code >= 400:
            raise VoiceProviderError(f"Groq STT error (HTTP {resp.status_code}).")

        try:
            text = str(resp.json().get("text") or "").strip()
        except ValueError as exc:
            raise VoiceProviderError("Unexpected JSON from Groq STT.") from exc

        return STTResult(
            text=text,
            latency_ms=latency_ms,
            provider=self.provider_name,
            model=self.stt_model,
        )

    async def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMVoiceResult:
        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": self.llm_model,
            "messages": messages,
            "temperature": 0.2,
            "max_tokens": 512,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        started = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(url, headers=headers, json=payload)
                if (
                    resp.status_code == 400
                    and tools
                    and "tool call validation failed" in resp.text.lower()
                ):
                    retry_payload = {
                        **payload,
                        "model": "openai/gpt-oss-20b",
                        "max_tokens": 1024,
                    }
                    resp = await client.post(url, headers=headers, json=retry_payload)
        except httpx.RequestError as exc:
            raise VoiceProviderError(f"Groq LLM request failed ({exc.__class__.__name__}).") from exc

        latency_ms = max(1, int((time.perf_counter() - started) * 1000))
        if resp.status_code >= 400:
            detail = f"HTTP {resp.status_code}"
            try:
                msg = resp.json().get("error", {}).get("message")
                if msg:
                    detail = f"{detail}: {msg}"
            except ValueError:
                pass
            raise VoiceProviderError(f"Groq LLM error ({detail}).")

        try:
            data = resp.json()
            msg_obj = data["choices"][0]["message"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise VoiceProviderError("Unexpected response from Groq LLM.") from exc

        raw_content = msg_obj.get("content") or ""
        content = THINK_RE.sub("", str(raw_content)).strip()

        parsed_calls: list[LLMToolCall] = []
        for idx, tc in enumerate(msg_obj.get("tool_calls") or []):
            fn = tc.get("function") or {}
            raw_args = fn.get("arguments") or "{}"
            try:
                args_dict = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except ValueError:
                args_dict = {}
            parsed_calls.append(
                LLMToolCall(
                    id=str(tc.get("id") or f"call_{idx}"),
                    name=str(fn.get("name") or ""),
                    arguments=args_dict,
                )
            )

        usage = data.get("usage") or {}
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)
        total_tokens = int(usage.get("total_tokens") or (prompt_tokens + completion_tokens))

        return LLMVoiceResult(
            content=content,
            tool_calls=parsed_calls,
            latency_ms=latency_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            provider=self.provider_name,
            model=str(data.get("model") or self.llm_model),
        )

    async def synthesize(self, text: str, voice: str = "troy") -> TTSResult:
        url = f"{self.base_url}/audio/speech"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.tts_model,
            "voice": voice,
            "input": text[:1000],
            "response_format": "wav",
        }

        started = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(url, headers=headers, json=payload)
        except httpx.RequestError as exc:
            latency_ms = max(1, int((time.perf_counter() - started) * 1000))
            return TTSResult(
                audio_base64=None,
                mime_type=None,
                latency_ms=latency_ms,
                engine="browser_fallback",
                fallback_reason=f"Groq Orpheus unreachable ({exc.__class__.__name__}); using browser TTS.",
            )

        latency_ms = max(1, int((time.perf_counter() - started) * 1000))
        if resp.status_code >= 400:
            reason = f"Groq Orpheus unavailable (HTTP {resp.status_code}); using browser TTS."
            try:
                err_msg = str(resp.json().get("error", {}).get("message") or "")
                if "terms acceptance" in err_msg.lower():
                    reason = (
                        "Orpheus TTS requires 1-click terms acceptance at "
                        "https://console.groq.com/playground?model=canopylabs%2Forpheus-v1-english "
                        "— using browser TTS."
                    )
                elif err_msg:
                    reason = f"Orpheus TTS fallback ({err_msg[:120]})"
            except ValueError:
                pass
            return TTSResult(
                audio_base64=None,
                mime_type=None,
                latency_ms=latency_ms,
                engine="browser_fallback",
                fallback_reason=reason,
            )

        encoded = base64.b64encode(resp.content).decode("ascii")
        return TTSResult(
            audio_base64=encoded,
            mime_type="audio/wav",
            latency_ms=latency_ms,
            engine="orpheus",
            fallback_reason=None,
        )


_GERMAN_TTS_HINTS = (
    "termin",
    "morgen",
    "guten",
    "bitte",
    "praxis",
    "storniert",
    "verschoben",
    "bestätigt",
    "vielen dank",
    "sprechstunde",
    "rückruf",
    "herr",
    "frau",
)


def detect_german_text(text: str) -> bool:
    """Return True if the text appears to be German based on umlauts or common keywords."""
    lower = text.lower()
    if any(ch in lower for ch in "äöüß"):
        return True
    return any(hint in lower for hint in _GERMAN_TTS_HINTS)


async def synthesize_edge_tts(text: str, voice_hint: str = "") -> TTSResult | None:
    """Synthesize free unlimited German/English neural speech via Microsoft Edge TTS."""
    clean_text = text.strip()[:1000]
    if not clean_text:
        return None
    is_german = detect_german_text(clean_text)
    is_male = voice_hint.strip().lower() in ("troy", "daniel", "austin")
    if is_german:
        edge_voice = "de-DE-ConradNeural" if is_male else "de-DE-KatjaNeural"
    else:
        edge_voice = "en-US-GuyNeural" if is_male else "en-US-JennyNeural"

    started = time.perf_counter()
    try:
        import edge_tts

        communicate = edge_tts.Communicate(clean_text, edge_voice)
        audio_chunks: list[bytes] = []
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio":
                data = chunk.get("data")
                if isinstance(data, (bytes, bytearray)):
                    audio_chunks.append(bytes(data))
        if not audio_chunks:
            return None
        audio_bytes = b"".join(audio_chunks)
        latency_ms = max(1, int((time.perf_counter() - started) * 1000))
        return TTSResult(
            audio_base64=base64.b64encode(audio_bytes).decode("ascii"),
            mime_type="audio/mpeg",
            latency_ms=latency_ms,
            engine="edge_tts",
            fallback_reason=None,
        )
    except Exception:
        return None


class MockVoiceProvider(BaseVoiceProvider):
    """Deterministic bilingual (DE/EN) offline Voice AI provider for CI and testing."""

    def __init__(self) -> None:
        self.provider_name = "mock"
        self.llm_model = "mock-voice-llm-v2"
        self.stt_model = "mock-whisper-v1"
        self.tts_model = "mock-browser-tts"
        self.is_mock = True

    async def transcribe(
        self,
        audio_bytes: bytes,
        filename: str = "speech.webm",
        content_type: str = "audio/webm",
    ) -> STTResult:
        return STTResult(
            text="Check the status of order ORD-1002.",
            latency_ms=12,
            provider="mock",
            model=self.stt_model,
        )

    async def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMVoiceResult:
        started = time.perf_counter()

        user_text = ""
        for m in reversed(messages):
            if m.get("role") == "user":
                user_text = str(m.get("content") or "")
                break
        is_de = _is_german(user_text)

        # Pass 2: synthesize spoken answer from tool result
        tool_msgs = [m for m in messages if m.get("role") == "tool"]
        if tool_msgs and messages[-1].get("role") == "tool":
            last_tool = tool_msgs[-1]
            tool_name = str(last_tool.get("name") or "")
            try:
                data = json.loads(str(last_tool.get("content") or "{}"))
            except ValueError:
                data = {}

            if tool_name == "list_available_slots":
                slots = data.get("available_slots") or []
                if slots:
                    reply = (
                        f"Morgen sind folgende Termine frei: {', '.join(slots[:3])}."
                        if is_de
                        else f"Available slots for {data.get('date', 'tomorrow')} are {', '.join(slots[:3])}."
                    )
                else:
                    reply = "Leider sind keine freien Termine mehr verfügbar." if is_de else "There are no open slots left."

            elif tool_name == "book_appointment":
                if data.get("booked"):
                    reply = (
                        f"Bestätigt! Termin {data['id']} für {data['customer_name']} am {data['slot']} wurde gebucht."
                        if is_de
                        else f"Confirmed! Appointment {data['id']} for {data['customer_name']} at {data['slot']} is booked."
                    )
                else:
                    reply = (
                        f"Dieser Termin ist leider schon belegt. {data.get('message', '')}"
                        if is_de
                        else f"That slot is already booked. {data.get('message', '')}"
                    )

            elif tool_name == "find_appointments":
                if data.get("found"):
                    first = (data.get("appointments") or [{}])[0]
                    reply = (
                        f"Ich habe Termin {first.get('id')} für {first.get('customer_name')} am {first.get('slot')} gefunden, Status {first.get('status')}."
                        if is_de
                        else f"I found appointment {first.get('id')} for {first.get('customer_name')} at {first.get('slot')}, status {first.get('status')}."
                    )
                else:
                    reply = (
                        "Für diese Praxis wurde kein passender Termin gefunden."
                        if is_de
                        else "No matching appointment was found for this office."
                    )

            elif tool_name == "reschedule_appointment":
                if data.get("rescheduled"):
                    reply = (
                        f"Erledigt! Termin {data['id']} wurde von {data.get('previous_slot')} auf {data.get('slot')} verschoben."
                        if is_de
                        else f"Done! Appointment {data['id']} has been rescheduled from {data.get('previous_slot')} to {data.get('slot')}."
                    )
                else:
                    reply = str(data.get("message") or "Appointment could not be rescheduled.")

            elif tool_name == "cancel_appointment":
                if data.get("cancelled"):
                    reply = (
                        f"Termin {data['id']} wurde storniert und der Slot {data.get('freed_slot')} ist wieder frei."
                        if is_de
                        else f"Appointment {data['id']} has been cancelled and {data.get('freed_slot')} is now open again."
                    )
                else:
                    reply = str(data.get("message") or "Appointment could not be cancelled.")

            elif tool_name == "leave_callback_message":
                reply = (
                    f"Vielen Dank! Rückruf {data.get('id')} für {data.get('caller_name')} wurde gespeichert."
                    if is_de
                    else f"Got it! Callback request {data.get('id')} for {data.get('caller_name')} has been logged for our team."
                )

            elif tool_name == "lookup_order":
                if data.get("found"):
                    reply = (
                        f"Order {data['order_id']} for {data['customer_name']} is currently "
                        f"{str(data['status']).replace('_', ' ')} via {data['carrier']}, ETA {data['eta']}."
                    )
                else:
                    reply = f"I could not find order {data.get('order_id', '')} for this account."

            elif tool_name == "create_support_ticket":
                reply = (
                    f"Done. I opened {data.get('priority')} support ticket {data.get('id')} for {data.get('customer_name')}."
                )
            else:
                reply = "Operation completed."

            latency_ms = max(1, int((time.perf_counter() - started) * 1000))
            return LLMVoiceResult(
                content=reply,
                tool_calls=[],
                latency_ms=latency_ms,
                prompt_tokens=32,
                completion_tokens=len(reply.split()),
                total_tokens=32 + len(reply.split()),
                provider="mock",
                model=self.llm_model,
            )

        # Pass 1: route user intent to exact tool
        lower = user_text.lower()
        apt_match = APT_ID_RE.search(user_text)
        slot_match = SLOT_RE.search(user_text)
        phone_match = PHONE_RE.search(user_text)
        dob_match = DOB_RE.search(user_text)
        order_match = ORDER_ID_RE.search(user_text)

        tool_calls: list[LLMToolCall] = []

        if any(k in lower for k in ("cancel", "absagen", "stornieren")) and apt_match:
            tool_calls.append(
                LLMToolCall(
                    id="call_mock_cancel",
                    name="cancel_appointment",
                    arguments={"appointment_id": apt_match.group(0).upper(), "reason": "Caller requested"},
                )
            )
        elif any(k in lower for k in ("reschedule", "verschieben", "umbuchen")) and apt_match:
            target_slot = _normalize_slot(slot_match.group(1) if slot_match else "", "tomorrow 03:30 PM")
            tool_calls.append(
                LLMToolCall(
                    id="call_mock_reschedule",
                    name="reschedule_appointment",
                    arguments={
                        "appointment_id": apt_match.group(0).upper(),
                        "new_slot": target_slot,
                        "reason": "Caller requested",
                    },
                )
            )
        elif any(k in lower for k in ("find", "check my appointment", "meinen termin", "wann ist mein termin", "termin prüfen")) and apt_match:
            tool_calls.append(
                LLMToolCall(
                    id="call_mock_find",
                    name="find_appointments",
                    arguments={"query": apt_match.group(0).upper()},
                )
            )
        elif any(k in lower for k in ("callback", "rückruf", "rueckruf", "nachricht hinterlassen", "leave a")):
            name_m = re.search(r"\b(?:for|für)\s+([A-ZÄÖÜ][a-zäöüß]+(?:\s+[A-ZÄÖÜ][a-zäöüß]+)?)", user_text)
            caller = name_m.group(1) if name_m else "Caller"
            urgency = "urgent" if any(u in lower for u in ("urgent", "dringend", "asap")) else "normal"
            tool_calls.append(
                LLMToolCall(
                    id="call_mock_callback",
                    name="leave_callback_message",
                    arguments={
                        "caller_name": caller,
                        "phone": phone_match.group(1).strip() if phone_match else "+49 170 000000",
                        "summary": user_text.strip()[:140],
                        "department": "reception",
                        "urgency": urgency,
                    },
                )
            )
        elif order_match or ("order" in lower and "bestell" not in lower):
            oid = order_match.group(0).upper() if order_match else "ORD-1002"
            tool_calls.append(
                LLMToolCall(id="call_mock_order", name="lookup_order", arguments={"order_id": oid})
            )
        elif any(k in lower for k in ("ticket", "incident", "outage", "p1", "p2")):
            priority = "P1" if "p1" in lower else ("P3" if "p3" in lower else "P2")
            tool_calls.append(
                LLMToolCall(
                    id="call_mock_ticket",
                    name="create_support_ticket",
                    arguments={
                        "customer_name": "Voice Caller",
                        "issue_summary": user_text.strip()[:120],
                        "priority": priority,
                    },
                )
            )
        elif any(k in lower for k in ("book", "schedule", "buchen", "vereinbaren")):
            name_m = re.search(r"\b(?:for|für)\s+([A-ZÄÖÜ][a-zäöüß]+(?:\s+[A-ZÄÖÜ][a-zäöüß]+)?)", user_text)
            customer = name_m.group(1) if name_m else "Max Mustermann"
            slot = _normalize_slot(slot_match.group(1) if slot_match else "", "tomorrow 10:30 AM")
            ins = "PKV" if "pkv" in lower else ("GKV" if "gkv" in lower else "")
            pstatus = "Neupatient" if "neupatient" in lower else ("Bestandspatient" if "bestandspatient" in lower else "")
            comp = "GmbH" if "gmbh" in lower else ("Privatperson" if "privatperson" in lower else "")
            tool_calls.append(
                LLMToolCall(
                    id="call_mock_book",
                    name="book_appointment",
                    arguments={
                        "customer_name": customer,
                        "slot": slot,
                        "topic": "Consultation / Termin",
                        "phone": phone_match.group(1).strip() if phone_match else "",
                        "insurance_type": ins,
                        "date_of_birth": dob_match.group(1) if dob_match else "",
                        "patient_status": pstatus,
                        "company_or_role": comp,
                    },
                )
            )
        elif any(k in lower for k in ("slot", "available", "frei", "freie termine")):
            tool_calls.append(
                LLMToolCall(id="call_mock_slots", name="list_available_slots", arguments={"date": "tomorrow"})
            )

        latency_ms = max(1, int((time.perf_counter() - started) * 1000))
        if tool_calls:
            return LLMVoiceResult(
                content="",
                tool_calls=tool_calls,
                latency_ms=latency_ms,
                prompt_tokens=36,
                completion_tokens=14,
                total_tokens=50,
                provider="mock",
                model=self.llm_model,
            )

        reply = (
            "Guten Tag! Ich bin VoxOps. Sie können einen Termin buchen, verschieben, stornieren oder einen Rückruf hinterlassen."
            if is_de
            else "Hello! I am VoxOps. Ask me to check open slots, book, reschedule, or cancel an appointment, leave a callback message, check an order, or open a support ticket."
        )
        return LLMVoiceResult(
            content=reply,
            tool_calls=[],
            latency_ms=latency_ms,
            prompt_tokens=22,
            completion_tokens=len(reply.split()),
            total_tokens=22 + len(reply.split()),
            provider="mock",
            model=self.llm_model,
        )

    async def synthesize(self, text: str, voice: str = "troy") -> TTSResult:
        return TTSResult(
            audio_base64=None,
            mime_type=None,
            latency_ms=1,
            engine="browser_fallback",
            fallback_reason="Running in Mock mode; using browser speech synthesis.",
        )


def resolve_voice_provider(settings: Settings) -> tuple[BaseVoiceProvider, str | None]:
    """Return `(provider, fallback_reason)` based on configuration."""
    mode = settings.voice_provider.strip().lower()
    if mode == "mock":
        return MockVoiceProvider(), None
    if mode == "groq":
        if not settings.groq_api_key.strip():
            return (
                MockVoiceProvider(),
                "GROQ_API_KEY not configured — running in Mock mode",
            )
        return GroqVoiceProvider(settings), None
    raise ValueError(f"Unsupported VOICE_PROVIDER: {settings.voice_provider!r}")
