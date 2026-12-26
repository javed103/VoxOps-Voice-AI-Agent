# VoxOps — Multi-Tenant AI Phone Receptionist & Voice Ops Agent

![CI](https://img.shields.io/badge/CI-pytest%20%2B%2010--case%20multi--tenant%20evals-indigo)
![Voice Pipeline](https://img.shields.io/badge/Voice-Whisper%20%2B%20Qwen3.8%20%2B%20Orpheus-emerald)
![License](https://img.shields.io/badge/license-MIT-blue)

**VoxOps** is an open-source **Multi-Tenant AI Phone Receptionist & Streaming Voice Agent** designed for selling one platform to **10+ German/EU businesses** — doctors' offices (*Arztpraxen*), recruiting/digital agencies, tax/legal offices (*Steuerkanzleien*), and ops support desks.

Each business gets its own phone line (`+49 241 ...`), bilingual German/English prompt, required intake fields (`GKV/PKV`, `Neupatient`, DOB, phone, company), emergency rules (`112` triage for medical practices), double-booking protection, and full appointment lifecycle (**book, find, reschedule, cancel, and callback messages**) — all strictly isolated by `tenant_id`.

---

## Pre-Seeded Customer Tenants (Live Switcher)

| Customer Tenant | Industry | Phone (DID) | Highlights |
| :--- | :--- | :--- | :--- |
| **Praxis Dr. Weber** | `medical` | `+49 241 900100` | Bilingual DE/EN, `GKV/PKV`, `Neupatient`, DOB, `112` emergency triage, `APT-MED101/102` |
| **RheinTech Agency** | `agency` | `+49 241 900200` | High-volume call intake, discovery call booking, urgent callbacks (`CBK-AG101`) |
| **Kanzlei Müller & Partner** | `legal_tax` | `+49 241 900300` | `Privatperson/GmbH` intake, no-binding-advice guardrail, consultation booking |
| **Acme Cloud Ops** | `ops_support` | `+49 241 900400` | Order lookup (`ORD-1001`–`ORD-1004`), P1/P2/P3 support tickets, onboarding calls |

Plus click **"+ Onboard Customer"** in the UI to add a brand-new doctor's office, agency, or office live in seconds!

---

## Core Capabilities

- **Full Appointment Lifecycle Tools:** `list_available_slots`, `book_appointment` (with double-booking conflict protection), `find_appointments`, `reschedule_appointment`, `cancel_appointment` (frees slot immediately), `leave_callback_message`, `lookup_order`, `create_support_ticket`.
- **Strict Multi-Tenant Isolation:** Every SQLite query and tool call scopes strictly by `WHERE tenant_id = ?`, verified in CI so Tenant B can never view or cancel Tenant A's appointments.
- **Bilingual Streaming Voice Pipeline (`/ws/voice`):** Groq `whisper-large-v3-turbo` STT + `qwen/qwen3.8-27b` tool calling + dual-mode Orpheus / Browser TTS (`de-DE` / `en-US` auto-detected) + live waveform & barge-in interruption + **Latency Waterfall**.
- **Seamless Schema Migration:** Automatically upgrades legacy single-tenant `voxops.db` files on startup.
- **10-Case Multi-Tenant Benchmark (`evals/run_voice_evals.py --ci`):** Tests German booking, double-booking guard, reschedule, cancel + slot freeing, cross-tenant leak prevention, agency callbacks, tax booking, orders, and P1 tickets.

See [docs/architecture.md](docs/architecture.md) for the SaaS multi-tenant DID routing design and German **DSGVO/GDPR** production checklist.

---

## Quickstart (Windows CMD / PowerShell / macOS / Linux)

### 1. Configure Environment
```cmd
copy .env.example .env
notepad .env
```
Add your `GROQ_API_KEY=gsk_...` (leave blank to run in deterministic offline **Mock Mode**).

### 2. Start Backend (Terminal 1 — port `8001`)
```cmd
cd backend
python -m venv .venv
.venv\Scripts\pip.exe install -r requirements.txt
.venv\Scripts\uvicorn.exe app.main:app --reload --port 8001
```

### 3. Start Frontend (Terminal 2 — port `5174`)
```cmd
cd frontend
npm install
npm run dev
```
Open `http://localhost:5174` (runs cleanly alongside OpenFDE on `5173`/`8000` and ExtractFDE on `5175`/`8002`).

---

## Verification Commands

```bash
cd backend && .venv\Scripts\pytest.exe -v
cd .. && backend\.venv\Scripts\python.exe evals\run_voice_evals.py --ci
cd frontend && npm run build
```

---

## License
MIT — see [LICENSE](LICENSE).
