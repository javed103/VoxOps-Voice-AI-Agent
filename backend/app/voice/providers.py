"""Provider-agnostic Voice AI adapters (Groq Whisper + Qwen3.8 + Orpheus TTS, plus Mock)."""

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
    model: str = "mock-voice-v1"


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
                    # Retry once with fallback fast model & explicit instruction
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


class MockVoiceProvider(BaseVoiceProvider):
    """Deterministic offline Voice AI provider for CI and zero-key testing."""

    def __init__(self) -> None:
        self.provider_name = "mock"
        self.llm_model = "mock-voice-llm-v1"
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

        # Pass 2: if tool results are present in recent messages, synthesize spoken answer
        tool_msgs = [m for m in messages if m.get("role") == "tool"]
        if tool_msgs and messages[-1].get("role") == "tool":
            last_tool = tool_msgs[-1]
            tool_name = str(last_tool.get("name") or "")
            try:
                data = json.loads(str(last_tool.get("content") or "{}"))
            except ValueError:
                data = {}

            if tool_name == "lookup_order":
                if data.get("found"):
                    reply = (
                        f"Order {data['order_id']} for {data['customer_name']} is currently "
                        f"{str(data['status']).replace('_', ' ')}. It is shipping via {data['carrier']} "
                        f"with an ETA of {data['eta']}."
                    )
                else:
                    reply = f"I could not find order {data.get('order_id', '')} in our system."
            elif tool_name == "list_available_slots":
                slots = data.get("available_slots") or []
                if slots:
                    reply = f"Open slots for {data.get('date', 'tomorrow')} are {', '.join(slots[:3])}."
                else:
                    reply = "There are no remaining slots available for that day."
            elif tool_name == "book_appointment":
                reply = (
                    f"Confirmed! I booked appointment {data.get('id')} for {data.get('customer_name')} "
                    f"at {data.get('slot')} regarding {data.get('topic')}."
                )
            elif tool_name == "create_support_ticket":
                reply = (
                    f"Done. I opened {data.get('priority')} support ticket {data.get('id')} "
                    f"for {data.get('customer_name')}."
                )
            else:
                reply = "I completed the requested operation."

            latency_ms = max(1, int((time.perf_counter() - started) * 1000))
            return LLMVoiceResult(
                content=reply,
                tool_calls=[],
                latency_ms=latency_ms,
                prompt_tokens=28,
                completion_tokens=len(reply.split()),
                total_tokens=28 + len(reply.split()),
                provider="mock",
                model=self.llm_model,
            )

        # Pass 1: inspect latest user utterance for tool intent
        user_text = ""
        for m in reversed(messages):
            if m.get("role") == "user":
                user_text = str(m.get("content") or "")
                break

        lower = user_text.lower()
        tool_calls: list[LLMToolCall] = []

        order_match = ORDER_ID_RE.search(user_text)
        if order_match or "order" in lower:
            oid = order_match.group(0).upper() if order_match else "ORD-1002"
            tool_calls.append(
                LLMToolCall(
                    id="call_mock_order",
                    name="lookup_order",
                    arguments={"order_id": oid},
                )
            )
        elif any(k in lower for k in ("book", "schedule")) and any(
            k in lower for k in ("call", "appointment", "meeting", "onboarding", "slot")
        ):
            name_match = re.search(r"\bfor\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)", user_text)
            customer = name_match.group(1) if name_match else "Alex Rivera"
            slot_match = re.search(r"((?:tomorrow|today|friday)\s+at\s+\d{1,2}:\d{2}\s*(?:AM|PM))", user_text, re.I)
            slot = slot_match.group(1).replace(" at ", " ") if slot_match else "tomorrow 10:00 AM"
            tool_calls.append(
                LLMToolCall(
                    id="call_mock_book",
                    name="book_appointment",
                    arguments={
                        "customer_name": customer,
                        "slot": slot,
                        "topic": "FDE onboarding call",
                    },
                )
            )
        elif any(k in lower for k in ("slot", "available", "availability", "open times")):
            tool_calls.append(
                LLMToolCall(
                    id="call_mock_slots",
                    name="list_available_slots",
                    arguments={"date": "tomorrow"},
                )
            )
        elif any(k in lower for k in ("ticket", "incident", "escalate", "outage", "p1", "p2")):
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

        latency_ms = max(1, int((time.perf_counter() - started) * 1000))
        if tool_calls:
            return LLMVoiceResult(
                content="",
                tool_calls=tool_calls,
                latency_ms=latency_ms,
                prompt_tokens=30,
                completion_tokens=10,
                total_tokens=40,
                provider="mock",
                model=self.llm_model,
            )

        reply = (
            "Hello! I am VoxOps, your real-time voice operations assistant. "
            "Ask me to check an order like ORD-1002, list open call slots, book an onboarding call, "
            "or open a support ticket."
        )
        return LLMVoiceResult(
            content=reply,
            tool_calls=[],
            latency_ms=latency_ms,
            prompt_tokens=20,
            completion_tokens=len(reply.split()),
            total_tokens=20 + len(reply.split()),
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
