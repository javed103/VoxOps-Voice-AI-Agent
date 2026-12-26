# VoxOps Architecture — Multi-Tenant AI Phone Receptionist (Germany / EU)

## Selling One Platform to 10+ Different Customers (Multi-Tenant SaaS)

Every customer (doctor's practice, agency, tax office, or support desk) receives a dedicated inbound German phone number (`+49 241 ...`) via **Sipgate** or **Twilio Germany**. When a call arrives, the telephony webhook looks up the called DID number and resolves `tenant_id` — loading that customer's greeting, business hours, intake fields, emergency rules, calendar slots, and tools with **strict database isolation**.

```mermaid
flowchart LR
    C1["Caller → +49 241 900100<br/>(Doctor Office)"] --> TEL["Telephony Layer<br/>(Twilio / Sipgate / WebRTC)"]
    C2["Caller → +49 241 900200<br/>(Agency)"] --> TEL
    C3["Caller → +49 241 900300<br/>(Tax Office)"] --> TEL
    TEL -->|"Resolve DID → tenant_id"| WS["FastAPI /ws/voice Pipeline"]
    WS --> PROMPT["Per-Tenant Bilingual Prompt<br/>(DE/EN • Intake Fields • 112 Triage)"]
    PROMPT --> TOOLS["Tenant-Scoped Tools<br/>(Book • Find • Reschedule • Cancel • Callback)"]
    TOOLS --> DB["SQLite / Postgres<br/>(WHERE tenant_id = ?)"]
```

## Production Connector & DSGVO / GDPR Checklist
1. **Calendar Connectors:** Swap SQLite slot storage behind `Database` with **Google Calendar**, **Outlook / Microsoft Graph**, **Cal.com**, or **Doctolib / Terminland** (via API/partner bridge) per tenant.
2. **Phone Integration:** Connect Twilio Media Streams or Sipgate WebRTC directly into `/ws/voice` so real PSTN calls execute the exact same pipeline as the browser microphone UI.
3. **DSGVO / GDPR Readiness (Germany):**
   - Announce AI assistant & consent before recording.
   - Host backend/DB in EU (`Frankfurt eu-central-1` / Hetzner DE).
   - Enforce strict `tenant_id` isolation (verified continuously by our 10-case CI benchmark).
   - Set data-retention policies to auto-purge transcripts after confirmation (especially for medical practices).
   - Include a hard emergency guardrail (`112` / `116 117`) for medical tenants.
