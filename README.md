# VoxOps — Real-Time Streaming Voice AI Ops & Support Agent

![CI](https://img.shields.io/badge/CI-pytest%20%2B%20voice%20evals%20%2B%20vite-indigo)
![Voice Pipeline](https://img.shields.io/badge/Voice-Whisper%20%2B%20Qwen3.8%20%2B%20Orpheus-emerald)
![License](https://img.shields.io/badge/license-MIT-blue)

**VoxOps** is an open-source **Real-Time Streaming Voice AI Agent** built over **WebSockets**, **FastAPI**, **React**, and **Groq** (`whisper-large-v3-turbo` STT + `qwen/qwen3.8-27b` tool-calling LLM + `canopylabs/orpheus-v1-english` TTS with automatic Browser Web Speech fallback).

Designed for **low-latency live demos** and **8 GB RAM laptops**, VoxOps executes real SQLite database tool calls (`lookup_order`, `list_available_slots`, `book_appointment`, `create_support_ticket`) mid-conversation and streams a per-turn **Latency Waterfall (`STT ms → LLM ms → Tool ms → TTS ms`)** directly into the Operator UI.

---

## Architecture

```mermaid
flowchart LR
    MIC["Browser Mic + Waveform"] -->|WebSocket /ws/voice| API["FastAPI Voice Pipeline"]
    API --> STT["Groq Whisper Large V3 Turbo"]
    STT --> LLM["Qwen3.8-27B + Tool Calling"]
    LLM <--> DB["SQLite Ops DB (Orders, Slots, Tickets)"]
    LLM --> TTS["Groq Orpheus TTS / Browser Fallback"]
    TTS --> UI["React Voice Stage + Latency Waterfall + Live Ops DB"]
```

See [docs/architecture.md](docs/architecture.md) for the full WebSocket sequence diagram and barge-in handling details.

---

## Key Features

- **Real-Time WebSocket Streaming (`/ws/voice`):** Streams live pipeline stage updates (`Transcribing → Reasoning & Tools → Synthesizing Speech → Complete`) plus instant **Barge-In Interruption**.
- **Live Audio Waveform Visualizer:** Uses Web Audio API (`AudioContext` + `AnalyserNode`) for real-time microphone waveform rendering.
- **Real Operational Tool Calling:** Voice turns read and mutate live SQLite tables (`orders`, `appointments`, `support_tickets`), visible in real time in the **Live Ops DB** panel.
- **Latency Waterfall Telemetry:** Tracks `stt_ms`, `llm_ms`, `tool_ms`, `tts_ms`, and `total_ms` for every turn.
- **Auto Dual-Mode TTS:** Uses Groq Orpheus WAV synthesis out of the box (once model terms are accepted at `console.groq.com`), and automatically falls back to browser Web Speech Synthesis if terms are pending or in offline Mock mode.
- **Voice Benchmark Evals & CI:** 6-case automated evaluation suite (`evals/run_voice_evals.py --ci`) verifying tool-call accuracy, DB persistence, spoken conciseness, and latency budgets.

---

## Quickstart (Windows CMD / PowerShell / macOS / Linux)

### 1. Configure Environment
```cmd
copy .env.example .env
notepad .env
```
Add your Groq API key (`GROQ_API_KEY=gsk_...`). Leave blank to run in deterministic offline **Mock Mode**.

*(Optional for cloud Orpheus voice: accept terms once at `https://console.groq.com/playground?model=canopylabs%2Forpheus-v1-english` — otherwise VoxOps automatically speaks via browser TTS.)*

### 2. Start the Backend (Terminal 1)
```cmd
cd backend
python -m venv .venv
.venv\Scripts\pip.exe install -r requirements.txt
.venv\Scripts\uvicorn.exe app.main:app --reload --port 8001
```

### 3. Start the Frontend (Terminal 2)
```cmd
cd frontend
npm install
npm run dev
```
Open `http://localhost:5174` (runs cleanly alongside OpenFDE on `5173`/`8000`).

---

## Running Tests & Voice Benchmarks

```bash
cd backend && .venv\Scripts\pytest.exe -v
cd .. && backend\.venv\Scripts\python.exe evals\run_voice_evals.py --ci
cd frontend && npm run build
```

---

## License
MIT — see [LICENSE](LICENSE).
