# VoxOps Architecture & Latency Engineering

## Real-Time WebSocket Voice Pipeline

```mermaid
sequenceDiagram
    participant Mic as Browser Mic / AudioContext
    participant UI as React Voice Stage
    participant WS as FastAPI /ws/voice
    participant STT as Whisper Large V3 Turbo
    participant LLM as Qwen3.8-27B + Tools
    participant DB as SQLite Ops DB
    participant TTS as Orpheus TTS / Browser Fallback

    Mic->>UI: MediaRecorder audio chunk + live AnalyserNode waveform
    UI->>WS: audio_turn (base64 audio)
    WS-->>UI: stage_update (stt_start)
    WS->>STT: POST /audio/transcriptions
    STT-->>WS: transcript + stt_ms
    WS-->>UI: stage_update (stt_done)
    WS-->>UI: stage_update (llm_start)
    WS->>LLM: chat/completions + tool schemas
    LLM-->>WS: tool_calls (lookup_order / book_appointment / create_ticket)
    WS->>DB: Execute SQLite operation
    DB-->>WS: JSON result + tool_ms
    WS-->>UI: tool_event
    WS->>LLM: Synthesize concise spoken answer
    LLM-->>WS: Spoken reply + llm_ms
    WS-->>UI: stage_update (tts_start)
    WS->>TTS: POST /audio/speech (auto fallback to browser TTS if 400)
    TTS-->>WS: WAV audio_base64 + tts_ms
    WS-->>UI: turn_complete + latency waterfall
    UI->>Mic: Play audio (Barge-in interrupt cancels playback immediately)
```

## Key Voice Engineering Patterns
1. **Latency Waterfall Instrumentation:** Every turn separates `stt_ms`, `llm_ms`, `tool_ms`, `tts_ms`, and `total_ms` so bottlenecks are immediately visible.
2. **Spoken-Word Prompt Shaping:** The second LLM turn enforces natural, concise spoken English with zero markdown bullets or asterisks so TTS sounds conversational.
3. **Resilient Dual-Mode TTS:** Tries Groq `canopylabs/orpheus-v1-english` first and seamlessly falls back to browser Web Speech Synthesis (`window.speechSynthesis`) if Orpheus terms have not yet been accepted on the Groq org.
4. **Barge-In Interruption:** Pressing **Interrupt / Barge-In** immediately halts `HTMLAudioElement` playback, calls `window.speechSynthesis.cancel()`, and sends `{"type": "interrupt"}` over WebSocket.
