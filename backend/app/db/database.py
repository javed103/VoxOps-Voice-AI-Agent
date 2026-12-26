"""Thread-safe multi-tenant SQLite database with seamless legacy schema migration."""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_TENANT_ID = "praxis-dr-weber"

INDUSTRY_DEFAULTS: dict[str, dict[str, Any]] = {
    "medical": {
        "enabled_tools": [
            "list_available_slots",
            "book_appointment",
            "find_appointments",
            "reschedule_appointment",
            "cancel_appointment",
            "leave_callback_message",
        ],
        "intake_fields": [
            "patient_name",
            "phone",
            "date_of_birth",
            "insurance_type (GKV/PKV)",
            "patient_status (Neupatient/Bestandspatient)",
            "reason_for_visit",
        ],
        "slot_templates": ["08:30 AM", "09:30 AM", "10:30 AM", "02:00 PM", "03:30 PM"],
        "custom_instructions": (
            "If the caller mentions chest pain, severe bleeding, breathing difficulty, or a life-threatening "
            "emergency (Notfall), immediately tell them to hang up and dial 112 (or 116 117 for urgent after-hours care). "
            "Ask whether they have public (GKV) or private (PKV) insurance and confirm date of birth before booking."
        ),
    },
    "agency": {
        "enabled_tools": [
            "list_available_slots",
            "book_appointment",
            "find_appointments",
            "reschedule_appointment",
            "cancel_appointment",
            "leave_callback_message",
        ],
        "intake_fields": ["caller_name", "phone", "company_or_role", "inquiry_type"],
        "slot_templates": ["09:00 AM", "10:30 AM", "12:00 PM", "02:30 PM", "04:00 PM"],
        "custom_instructions": (
            "Screen whether the caller is a client project inquiry, recruiting candidate, or vendor. "
            "Offer to schedule a discovery call or take a callback message with urgency level."
        ),
    },
    "legal_tax": {
        "enabled_tools": [
            "list_available_slots",
            "book_appointment",
            "find_appointments",
            "reschedule_appointment",
            "cancel_appointment",
            "leave_callback_message",
        ],
        "intake_fields": [
            "client_name",
            "phone",
            "client_type (Privatperson/GmbH)",
            "tax_topic",
        ],
        "slot_templates": ["09:00 AM", "10:00 AM", "11:30 AM", "02:00 PM", "03:30 PM"],
        "custom_instructions": (
            "Never give binding tax or legal advice over the phone. Collect whether the caller is a "
            "private individual (Privatperson) or company (GmbH/Freelancer) and book an advisor consultation."
        ),
    },
    "ops_support": {
        "enabled_tools": [
            "lookup_order",
            "list_available_slots",
            "book_appointment",
            "find_appointments",
            "reschedule_appointment",
            "cancel_appointment",
            "create_support_ticket",
            "leave_callback_message",
        ],
        "intake_fields": ["customer_name", "order_id_or_service", "priority"],
        "slot_templates": ["09:00 AM", "10:00 AM", "11:30 AM", "02:00 PM", "04:00 PM"],
        "custom_instructions": (
            "Prioritize checking live order status or opening P1/P2/P3 support tickets for outages. "
            "Offer onboarding call slots when requested."
        ),
    },
}

SEED_TENANTS: list[dict[str, Any]] = [
    {
        "id": "praxis-dr-weber",
        "name": "Praxis Dr. Weber — Hausarztpraxis Aachen",
        "industry": "medical",
        "phone_number": "+49 241 900100",
        "language": "bilingual",
        "greeting": "Guten Tag, Hausarztpraxis Dr. Weber. Wie kann ich Ihnen helfen?",
        "business_hours": "Mo–Fr 08:00–18:00",
        "intake_fields": INDUSTRY_DEFAULTS["medical"]["intake_fields"],
        "enabled_tools": INDUSTRY_DEFAULTS["medical"]["enabled_tools"],
        "slot_templates": INDUSTRY_DEFAULTS["medical"]["slot_templates"],
        "custom_instructions": INDUSTRY_DEFAULTS["medical"]["custom_instructions"],
        "demo_prompts": [
            "Ich möchte morgen um 10:30 AM einen Termin für Max Mustermann buchen, GKV, Neupatient, Geburtsdatum 12.04.1991, Tel 0176 5551234, Rückenschmerzen",
            "Meinen Termin APT-MED101 verschieben auf tomorrow 03:30 PM wegen Arbeit",
            "Bitte stornieren Sie Termin APT-MED102",
            "Welche freien Termine gibt es morgen?",
        ],
    },
    {
        "id": "rheintech-agency",
        "name": "RheinTech Recruiting & Digital Agency",
        "industry": "agency",
        "phone_number": "+49 241 900200",
        "language": "bilingual",
        "greeting": "Hello, RheinTech Agency reception. How may I route your call today?",
        "business_hours": "Mo–Fr 09:00–19:00",
        "intake_fields": INDUSTRY_DEFAULTS["agency"]["intake_fields"],
        "enabled_tools": INDUSTRY_DEFAULTS["agency"]["enabled_tools"],
        "slot_templates": INDUSTRY_DEFAULTS["agency"]["slot_templates"],
        "custom_instructions": INDUSTRY_DEFAULTS["agency"]["custom_instructions"],
        "demo_prompts": [
            "Leave an urgent callback message for Jonas Klein, phone +49 170 4442211, needs senior React contractors for Q1 project",
            "Schedule a discovery call for Sarah Meyer tomorrow at 10:30 AM regarding AI automation staffing",
            "Find appointment APT-AG201",
            "Reschedule APT-AG201 to tomorrow 04:00 PM",
        ],
    },
    {
        "id": "kanzlei-mueller",
        "name": "Kanzlei Müller & Partner — Steuerberatung",
        "industry": "legal_tax",
        "phone_number": "+49 241 900300",
        "language": "bilingual",
        "greeting": "Guten Tag, Steuerkanzlei Müller und Partner. Möchten Sie einen Beratungstermin vereinbaren?",
        "business_hours": "Mo–Fr 08:30–17:30",
        "intake_fields": INDUSTRY_DEFAULTS["legal_tax"]["intake_fields"],
        "enabled_tools": INDUSTRY_DEFAULTS["legal_tax"]["enabled_tools"],
        "slot_templates": INDUSTRY_DEFAULTS["legal_tax"]["slot_templates"],
        "custom_instructions": INDUSTRY_DEFAULTS["legal_tax"]["custom_instructions"],
        "demo_prompts": [
            "Termin buchen für Lukas Becker tomorrow at 10:00 AM, GmbH Jahresabschluss 2026",
            "Check my appointment APT-TAX301",
            "Welche freien Termine sind morgen verfügbar?",
            "Bitte eine Rückrufnachricht für Frau Hoffmann, 0241 887766, Frage zur Umsatzsteuer",
        ],
    },
    {
        "id": "acme-ops",
        "name": "Acme Cloud Hardware Ops Support",
        "industry": "ops_support",
        "phone_number": "+49 241 900400",
        "language": "en",
        "greeting": "Hello, Acme Cloud Hardware Ops Support. How can I help you today?",
        "business_hours": "24/7 On-Call",
        "intake_fields": INDUSTRY_DEFAULTS["ops_support"]["intake_fields"],
        "enabled_tools": INDUSTRY_DEFAULTS["ops_support"]["enabled_tools"],
        "slot_templates": INDUSTRY_DEFAULTS["ops_support"]["slot_templates"],
        "custom_instructions": INDUSTRY_DEFAULTS["ops_support"]["custom_instructions"],
        "demo_prompts": [
            "Check status and ETA of order ORD-1002",
            "Open a P1 support ticket for webhook latency spikes on Edge Gateway",
            "Book an FDE onboarding call for Alex Rivera tomorrow at 10:00 AM",
            "What call slots are available tomorrow?",
        ],
    },
]


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


def slugify_tenant_id(name: str) -> str:
    """Convert a customer business name into a safe tenant slug."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug[:40] or f"tenant-{uuid.uuid4().hex[:6]}"


class Database:
    """Multi-tenant SQLite WAL-mode database backing VoxOps."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.execute("PRAGMA foreign_keys=ON")
        self.init_schema()

    def close(self) -> None:
        """Close the SQLite connection cleanly."""
        with self._lock:
            self._conn.close()

    def _table_columns(self, table_name: str) -> set[str]:
        rows = self._conn.execute(f"PRAGMA table_info({table_name})").fetchall()
        return {str(r["name"]) for r in rows}

    def _ensure_column(self, table_name: str, column_name: str, definition: str) -> None:
        if column_name not in self._table_columns(table_name):
            self._conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {definition}")

    def init_schema(self) -> None:
        """Create tables and safely migrate legacy v1 VoxOps databases."""
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS tenants (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    industry TEXT NOT NULL,
                    phone_number TEXT NOT NULL,
                    language TEXT NOT NULL DEFAULT 'bilingual',
                    greeting TEXT NOT NULL DEFAULT '',
                    business_hours TEXT NOT NULL DEFAULT 'Mo–Fr 08:00–18:00',
                    intake_fields_json TEXT NOT NULL DEFAULT '[]',
                    enabled_tools_json TEXT NOT NULL DEFAULT '[]',
                    slot_templates_json TEXT NOT NULL DEFAULT '[]',
                    custom_instructions TEXT NOT NULL DEFAULT '',
                    demo_prompts_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS orders (
                    order_id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL DEFAULT 'acme-ops',
                    customer_name TEXT NOT NULL,
                    item TEXT NOT NULL,
                    status TEXT NOT NULL,
                    eta TEXT NOT NULL,
                    carrier TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS appointments (
                    id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL DEFAULT 'acme-ops',
                    customer_name TEXT NOT NULL,
                    phone TEXT NOT NULL DEFAULT '',
                    slot TEXT NOT NULL,
                    topic TEXT NOT NULL,
                    status TEXT NOT NULL,
                    details_json TEXT NOT NULL DEFAULT '{}',
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS callbacks (
                    id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    caller_name TEXT NOT NULL,
                    phone TEXT NOT NULL,
                    department TEXT NOT NULL DEFAULT 'reception',
                    urgency TEXT NOT NULL DEFAULT 'normal',
                    summary TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS support_tickets (
                    id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL DEFAULT 'acme-ops',
                    customer_name TEXT NOT NULL,
                    priority TEXT NOT NULL,
                    issue_summary TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS voice_turns (
                    id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL DEFAULT 'acme-ops',
                    session_id TEXT NOT NULL,
                    input_mode TEXT NOT NULL,
                    transcript TEXT NOT NULL,
                    reply TEXT NOT NULL,
                    tool_calls_json TEXT NOT NULL DEFAULT '[]',
                    stt_ms INTEGER NOT NULL DEFAULT 0,
                    llm_ms INTEGER NOT NULL DEFAULT 0,
                    tool_ms INTEGER NOT NULL DEFAULT 0,
                    tts_ms INTEGER NOT NULL DEFAULT 0,
                    total_ms INTEGER NOT NULL DEFAULT 0,
                    tts_engine TEXT NOT NULL,
                    interrupted INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                """
            )

            # Seamless migrations for existing local voxops.db created before multi-tenancy
            self._ensure_column("orders", "tenant_id", "TEXT NOT NULL DEFAULT 'acme-ops'")
            self._ensure_column("appointments", "tenant_id", "TEXT NOT NULL DEFAULT 'acme-ops'")
            self._ensure_column("appointments", "phone", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column("appointments", "details_json", "TEXT NOT NULL DEFAULT '{}'")
            self._ensure_column("appointments", "notes", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column("appointments", "updated_at", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column("support_tickets", "tenant_id", "TEXT NOT NULL DEFAULT 'acme-ops'")
            self._ensure_column("voice_turns", "tenant_id", "TEXT NOT NULL DEFAULT 'acme-ops'")
            self._conn.commit()

    def seed_demo_data(self, force: bool = False) -> None:
        """Idempotently seed 4 German/EU customer tenants and realistic records."""
        now = utc_now_iso()
        with self._lock:
            if force:
                self._conn.execute("DELETE FROM callbacks")
                self._conn.execute("DELETE FROM appointments")
                self._conn.execute("DELETE FROM orders")
                self._conn.execute("DELETE FROM support_tickets")
                self._conn.execute("DELETE FROM tenants")

            for t in SEED_TENANTS:
                exists = self._conn.execute(
                    "SELECT id FROM tenants WHERE id = ?", (t["id"],)
                ).fetchone()
                if not exists:
                    self._conn.execute(
                        """
                        INSERT INTO tenants (
                            id, name, industry, phone_number, language, greeting,
                            business_hours, intake_fields_json, enabled_tools_json,
                            slot_templates_json, custom_instructions, demo_prompts_json, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            t["id"],
                            t["name"],
                            t["industry"],
                            t["phone_number"],
                            t["language"],
                            t["greeting"],
                            t["business_hours"],
                            json.dumps(t["intake_fields"]),
                            json.dumps(t["enabled_tools"]),
                            json.dumps(t["slot_templates"]),
                            t["custom_instructions"],
                            json.dumps(t["demo_prompts"]),
                            now,
                        ),
                    )

            # Seed medical appointments
            if self._conn.execute(
                "SELECT COUNT(*) FROM appointments WHERE tenant_id = 'praxis-dr-weber'"
            ).fetchone()[0] == 0:
                self._conn.execute(
                    """
                    INSERT OR IGNORE INTO appointments (
                        id, tenant_id, customer_name, phone, slot, topic, status, details_json, notes, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 'confirmed', ?, '', ?, ?)
                    """,
                    (
                        "APT-MED101",
                        "praxis-dr-weber",
                        "Anna Schmidt",
                        "+49 176 22334455",
                        "tomorrow 08:30 AM",
                        "Vorsorgeuntersuchung / Check-up",
                        json.dumps({
                            "insurance_type": "GKV",
                            "date_of_birth": "14.08.1988",
                            "patient_status": "Bestandspatient",
                        }),
                        now,
                        now,
                    ),
                )
                self._conn.execute(
                    """
                    INSERT OR IGNORE INTO appointments (
                        id, tenant_id, customer_name, phone, slot, topic, status, details_json, notes, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 'confirmed', ?, '', ?, ?)
                    """,
                    (
                        "APT-MED102",
                        "praxis-dr-weber",
                        "Thomas Wagner",
                        "+49 151 99887766",
                        "tomorrow 02:00 PM",
                        "Grippeimpfung",
                        json.dumps({
                            "insurance_type": "PKV",
                            "date_of_birth": "03.02.1979",
                            "patient_status": "Bestandspatient",
                        }),
                        now,
                        now,
                    ),
                )

            # Seed agency appointment + callback
            if self._conn.execute(
                "SELECT COUNT(*) FROM appointments WHERE tenant_id = 'rheintech-agency'"
            ).fetchone()[0] == 0:
                self._conn.execute(
                    """
                    INSERT OR IGNORE INTO appointments (
                        id, tenant_id, customer_name, phone, slot, topic, status, details_json, notes, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 'confirmed', ?, '', ?, ?)
                    """,
                    (
                        "APT-AG201",
                        "rheintech-agency",
                        "Katrin Wolf",
                        "+49 171 33445566",
                        "tomorrow 09:00 AM",
                        "Recruiting discovery call",
                        json.dumps({"company_or_role": "NordCloud GmbH"}),
                        now,
                        now,
                    ),
                )
            if self._conn.execute(
                "SELECT COUNT(*) FROM callbacks WHERE tenant_id = 'rheintech-agency'"
            ).fetchone()[0] == 0:
                self._conn.execute(
                    """
                    INSERT OR IGNORE INTO callbacks (
                        id, tenant_id, caller_name, phone, department, urgency, summary, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?)
                    """,
                    (
                        "CBK-AG101",
                        "rheintech-agency",
                        "Martin Bauer",
                        "+49 160 11223344",
                        "sales",
                        "urgent",
                        "Looking for 2 Python/FastAPI engineers starting January.",
                        now,
                    ),
                )

            # Seed tax office appointment
            if self._conn.execute(
                "SELECT COUNT(*) FROM appointments WHERE tenant_id = 'kanzlei-mueller'"
            ).fetchone()[0] == 0:
                self._conn.execute(
                    """
                    INSERT OR IGNORE INTO appointments (
                        id, tenant_id, customer_name, phone, slot, topic, status, details_json, notes, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 'confirmed', ?, '', ?, ?)
                    """,
                    (
                        "APT-TAX301",
                        "kanzlei-mueller",
                        "Markus Richter",
                        "+49 241 445566",
                        "tomorrow 09:00 AM",
                        "Einkommensteuer 2026 Beratung",
                        json.dumps({"client_type": "Privatperson"}),
                        now,
                        now,
                    ),
                )

            # Seed Acme Ops orders, appointments, and ticket
            if self._conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0:
                orders = [
                    ("ORD-1001", "acme-ops", "Sarah Jenkins", "Edge Gateway Pro Kit", "delivered", "Delivered Dec 9", "DHL Express", now),
                    ("ORD-1002", "acme-ops", "Marcus Chen", "Enterprise GPU Node v2", "in_transit", "Tomorrow by 14:00", "FedEx Priority", now),
                    ("ORD-1003", "acme-ops", "Priya Patel", "Sensor Array Bundle", "delayed_customs", "Est. Dec 15 (customs hold)", "UPS Freight", now),
                    ("ORD-1004", "acme-ops", "David Miller", "Rack Telemetry Module", "processing", "Ships within 24 hours", "DHL Express", now),
                ]
                self._conn.executemany(
                    """
                    INSERT OR REPLACE INTO orders (order_id, tenant_id, customer_name, item, status, eta, carrier, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    orders,
                )

            if self._conn.execute(
                "SELECT COUNT(*) FROM appointments WHERE tenant_id = 'acme-ops'"
            ).fetchone()[0] == 0:
                self._conn.execute(
                    """
                    INSERT OR IGNORE INTO appointments (
                        id, tenant_id, customer_name, phone, slot, topic, status, details_json, notes, created_at, updated_at
                    ) VALUES ('APT-9001', 'acme-ops', 'Marcus Chen', '', 'tomorrow 09:00 AM', 'Hardware rack pre-flight check', 'confirmed', '{}', '', ?, ?)
                    """,
                    (now, now),
                )
            if self._conn.execute(
                "SELECT COUNT(*) FROM support_tickets WHERE tenant_id = 'acme-ops'"
            ).fetchone()[0] == 0:
                self._conn.execute(
                    """
                    INSERT OR IGNORE INTO support_tickets (id, tenant_id, customer_name, priority, issue_summary, status, created_at)
                    VALUES ('TKT-5001', 'acme-ops', 'Priya Patel', 'P2', 'ORD-1003 delayed in Frankfurt customs inspection', 'open', ?)
                    """,
                    (now,),
                )
            self._conn.commit()

    # ------------------------------------------------------------------
    # Tenant Management
    # ------------------------------------------------------------------
    def _decode_tenant(self, row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["intake_fields"] = json.loads(item["intake_fields_json"])
        item["enabled_tools"] = json.loads(item["enabled_tools_json"])
        item["slot_templates"] = json.loads(item["slot_templates_json"])
        item["demo_prompts"] = json.loads(item["demo_prompts_json"])

        apt_cnt = self._conn.execute(
            "SELECT COUNT(*) FROM appointments WHERE tenant_id = ? AND status IN ('confirmed', 'rescheduled')",
            (item["id"],),
        ).fetchone()[0]
        cb_cnt = self._conn.execute(
            "SELECT COUNT(*) FROM callbacks WHERE tenant_id = ? AND status = 'open'",
            (item["id"],),
        ).fetchone()[0]
        item["active_appointments"] = int(apt_cnt)
        item["open_callbacks"] = int(cb_cnt)
        return item

    def list_tenants(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM tenants ORDER BY created_at ASC, name ASC").fetchall()
            return [self._decode_tenant(r) for r in rows]

    def get_tenant(self, tenant_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM tenants WHERE id = ?", (tenant_id,)).fetchone()
            return self._decode_tenant(row) if row else None

    def create_tenant(
        self,
        name: str,
        industry: str,
        phone_number: str,
        language: str = "bilingual",
        greeting: str = "",
        business_hours: str = "Mo–Fr 08:00–18:00",
        intake_fields: list[str] | None = None,
        custom_instructions: str = "",
    ) -> dict[str, Any]:
        defaults = INDUSTRY_DEFAULTS.get(industry, INDUSTRY_DEFAULTS["medical"])
        base_slug = slugify_tenant_id(name)
        tenant_id = base_slug
        now = utc_now_iso()

        with self._lock:
            counter = 2
            while self._conn.execute("SELECT id FROM tenants WHERE id = ?", (tenant_id,)).fetchone():
                tenant_id = f"{base_slug}-{counter}"
                counter += 1

            final_greeting = greeting.strip() or (
                f"Guten Tag, {name}. Wie kann ich Ihnen helfen?"
                if language != "en"
                else f"Hello, {name}. How can I help you today?"
            )
            final_intake = intake_fields if intake_fields else defaults["intake_fields"]
            final_instructions = custom_instructions.strip() or defaults["custom_instructions"]
            demo_prompts = [
                f"Book an appointment for Max Weber tomorrow at {defaults['slot_templates'][1]}",
                "Which appointment slots are available tomorrow?",
                "Leave a callback message for Anna Berg, +49 176 99887766, urgent question",
                "Find appointment APT-",
            ]

            self._conn.execute(
                """
                INSERT INTO tenants (
                    id, name, industry, phone_number, language, greeting,
                    business_hours, intake_fields_json, enabled_tools_json,
                    slot_templates_json, custom_instructions, demo_prompts_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tenant_id,
                    name.strip(),
                    industry,
                    phone_number.strip(),
                    language,
                    final_greeting,
                    business_hours.strip(),
                    json.dumps(final_intake),
                    json.dumps(defaults["enabled_tools"]),
                    json.dumps(defaults["slot_templates"]),
                    final_instructions,
                    json.dumps(demo_prompts),
                    now,
                ),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM tenants WHERE id = ?", (tenant_id,)).fetchone()
            return self._decode_tenant(row)  # type: ignore[arg-type]

    # ------------------------------------------------------------------
    # Tenant-Scoped Tool Queries & Mutations
    # ------------------------------------------------------------------
    def get_order(self, tenant_id: str, order_id: str) -> dict[str, Any] | None:
        normalized = order_id.strip().upper()
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM orders WHERE tenant_id = ? AND UPPER(order_id) = ?",
                (tenant_id, normalized),
            ).fetchone()
        return dict(row) if row else None

    def list_orders(self, tenant_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM orders WHERE tenant_id = ? ORDER BY order_id ASC",
                (tenant_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def _decode_appointment(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["details"] = json.loads(item["details_json"]) if item.get("details_json") else {}
        return item

    def list_appointments(self, tenant_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM appointments WHERE tenant_id = ? ORDER BY created_at DESC",
                (tenant_id,),
            ).fetchall()
        return [self._decode_appointment(r) for r in rows]

    def find_appointments(self, tenant_id: str, query: str) -> list[dict[str, Any]]:
        q = query.strip().lower()
        with self._lock:
            if not q:
                rows = self._conn.execute(
                    "SELECT * FROM appointments WHERE tenant_id = ? ORDER BY created_at DESC LIMIT 10",
                    (tenant_id,),
                ).fetchall()
            else:
                like = f"%{q}%"
                rows = self._conn.execute(
                    """
                    SELECT * FROM appointments
                    WHERE tenant_id = ?
                      AND (LOWER(id) LIKE ? OR LOWER(customer_name) LIKE ? OR LOWER(phone) LIKE ?)
                    ORDER BY created_at DESC
                    LIMIT 10
                    """,
                    (tenant_id, like, like, like),
                ).fetchall()
        return [self._decode_appointment(r) for r in rows]

    def get_available_slots(self, tenant_id: str, date_label: str = "tomorrow") -> list[str]:
        tenant = self.get_tenant(tenant_id)
        templates = tenant["slot_templates"] if tenant else ["09:00 AM", "10:00 AM", "11:30 AM", "02:00 PM", "04:00 PM"]
        clean_date = date_label.strip() or "tomorrow"
        candidates = [f"{clean_date} {t}" for t in templates]
        with self._lock:
            booked = {
                str(row["slot"]).strip().lower()
                for row in self._conn.execute(
                    """
                    SELECT slot FROM appointments
                    WHERE tenant_id = ? AND status IN ('confirmed', 'rescheduled')
                    """,
                    (tenant_id,),
                ).fetchall()
            }
        return [slot for slot in candidates if slot.strip().lower() not in booked]

    def book_appointment(
        self,
        tenant_id: str,
        customer_name: str,
        slot: str,
        topic: str,
        phone: str = "",
        details: dict[str, Any] | None = None,
        notes: str = "",
    ) -> dict[str, Any]:
        clean_slot = slot.strip()
        with self._lock:
            conflict = self._conn.execute(
                """
                SELECT id, customer_name, slot FROM appointments
                WHERE tenant_id = ?
                  AND LOWER(TRIM(slot)) = LOWER(?)
                  AND status IN ('confirmed', 'rescheduled')
                """,
                (tenant_id, clean_slot),
            ).fetchone()
            if conflict:
                return {
                    "booked": False,
                    "conflict": True,
                    "message": f"Slot '{clean_slot}' is already booked ({conflict['id']}).",
                    "available_slots": self.get_available_slots(tenant_id, clean_slot.split()[0] if clean_slot else "tomorrow"),
                }

            apt_id = f"APT-{uuid.uuid4().hex[:6].upper()}"
            now = utc_now_iso()
            clean_details = {k: v for k, v in (details or {}).items() if str(v).strip()}
            self._conn.execute(
                """
                INSERT INTO appointments (
                    id, tenant_id, customer_name, phone, slot, topic,
                    status, details_json, notes, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'confirmed', ?, ?, ?, ?)
                """,
                (
                    apt_id,
                    tenant_id,
                    customer_name.strip(),
                    phone.strip(),
                    clean_slot,
                    topic.strip(),
                    json.dumps(clean_details),
                    notes.strip(),
                    now,
                    now,
                ),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM appointments WHERE id = ?", (apt_id,)
            ).fetchone()
        return {"booked": True, **self._decode_appointment(row)}  # type: ignore[arg-type]

    def reschedule_appointment(
        self,
        tenant_id: str,
        appointment_id: str,
        new_slot: str,
        reason: str = "",
    ) -> dict[str, Any]:
        apt_id = appointment_id.strip().upper()
        clean_slot = new_slot.strip()
        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM appointments WHERE tenant_id = ? AND UPPER(id) = ?",
                (tenant_id, apt_id),
            ).fetchone()
            if not existing:
                return {
                    "rescheduled": False,
                    "message": f"Appointment '{apt_id}' not found for this office.",
                }
            if existing["status"] == "cancelled":
                return {
                    "rescheduled": False,
                    "message": f"Appointment '{apt_id}' is cancelled and cannot be rescheduled.",
                }

            conflict = self._conn.execute(
                """
                SELECT id FROM appointments
                WHERE tenant_id = ?
                  AND UPPER(id) != ?
                  AND LOWER(TRIM(slot)) = LOWER(?)
                  AND status IN ('confirmed', 'rescheduled')
                """,
                (tenant_id, apt_id, clean_slot),
            ).fetchone()
            if conflict:
                return {
                    "rescheduled": False,
                    "conflict": True,
                    "message": f"Target slot '{clean_slot}' is already occupied ({conflict['id']}).",
                }

            old_slot = existing["slot"]
            now = utc_now_iso()
            note = existing["notes"]
            if reason.strip():
                note = f"{note} | Rescheduled: {reason.strip()}".strip(" |")

            self._conn.execute(
                """
                UPDATE appointments
                SET slot = ?, status = 'rescheduled', notes = ?, updated_at = ?
                WHERE id = ? AND tenant_id = ?
                """,
                (clean_slot, note, now, existing["id"], tenant_id),
            )
            self._conn.commit()
            updated = self._conn.execute(
                "SELECT * FROM appointments WHERE id = ?", (existing["id"],)
            ).fetchone()
        return {
            "rescheduled": True,
            "previous_slot": old_slot,
            **self._decode_appointment(updated),  # type: ignore[arg-type]
        }

    def cancel_appointment(
        self,
        tenant_id: str,
        appointment_id: str,
        reason: str = "",
    ) -> dict[str, Any]:
        apt_id = appointment_id.strip().upper()
        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM appointments WHERE tenant_id = ? AND UPPER(id) = ?",
                (tenant_id, apt_id),
            ).fetchone()
            if not existing:
                return {
                    "cancelled": False,
                    "message": f"Appointment '{apt_id}' not found for this office.",
                }
            if existing["status"] == "cancelled":
                return {
                    "cancelled": False,
                    "message": f"Appointment '{apt_id}' is already cancelled.",
                }

            now = utc_now_iso()
            note = existing["notes"]
            if reason.strip():
                note = f"{note} | Cancelled: {reason.strip()}".strip(" |")

            self._conn.execute(
                """
                UPDATE appointments
                SET status = 'cancelled', notes = ?, updated_at = ?
                WHERE id = ? AND tenant_id = ?
                """,
                (note, now, existing["id"], tenant_id),
            )
            self._conn.commit()
            updated = self._conn.execute(
                "SELECT * FROM appointments WHERE id = ?", (existing["id"],)
            ).fetchone()
        return {"cancelled": True, "freed_slot": existing["slot"], **self._decode_appointment(updated)}  # type: ignore[arg-type]

    def create_callback(
        self,
        tenant_id: str,
        caller_name: str,
        phone: str,
        summary: str,
        department: str = "reception",
        urgency: str = "normal",
    ) -> dict[str, Any]:
        cb_id = f"CBK-{uuid.uuid4().hex[:6].upper()}"
        now = utc_now_iso()
        clean_urgency = urgency.strip().lower()
        if clean_urgency not in ("low", "normal", "urgent"):
            clean_urgency = "normal"
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO callbacks (
                    id, tenant_id, caller_name, phone, department, urgency, summary, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?)
                """,
                (cb_id, tenant_id, caller_name.strip(), phone.strip(), department.strip(), clean_urgency, summary.strip(), now),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM callbacks WHERE id = ?", (cb_id,)).fetchone()
        return {"created": True, **dict(row)}  # type: ignore[arg-type]

    def list_callbacks(self, tenant_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM callbacks WHERE tenant_id = ? ORDER BY created_at DESC",
                (tenant_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def create_support_ticket(
        self,
        tenant_id: str,
        customer_name: str,
        issue_summary: str,
        priority: str = "P2",
    ) -> dict[str, Any]:
        ticket_id = f"TKT-{uuid.uuid4().hex[:6].upper()}"
        now = utc_now_iso()
        clean_priority = priority.strip().upper()
        if clean_priority not in ("P1", "P2", "P3"):
            clean_priority = "P2"
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO support_tickets (id, tenant_id, customer_name, priority, issue_summary, status, created_at)
                VALUES (?, ?, ?, ?, ?, 'open', ?)
                """,
                (ticket_id, tenant_id, customer_name.strip(), clean_priority, issue_summary.strip(), now),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM support_tickets WHERE id = ?", (ticket_id,)
            ).fetchone()
        return {"created": True, **dict(row)}  # type: ignore[arg-type]

    def list_support_tickets(self, tenant_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM support_tickets WHERE tenant_id = ? ORDER BY created_at DESC",
                (tenant_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Telemetry & Ops State
    # ------------------------------------------------------------------
    def record_voice_turn(
        self,
        tenant_id: str,
        session_id: str,
        input_mode: str,
        transcript: str,
        reply: str,
        tool_calls: list[dict[str, Any]],
        stt_ms: int,
        llm_ms: int,
        tool_ms: int,
        tts_ms: int,
        total_ms: int,
        tts_engine: str,
    ) -> str:
        turn_id = f"trn_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO voice_turns (
                    id, tenant_id, session_id, input_mode, transcript, reply, tool_calls_json,
                    stt_ms, llm_ms, tool_ms, tts_ms, total_ms, tts_engine, interrupted, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    turn_id,
                    tenant_id,
                    session_id,
                    input_mode,
                    transcript,
                    reply,
                    json.dumps(tool_calls),
                    stt_ms,
                    llm_ms,
                    tool_ms,
                    tts_ms,
                    total_ms,
                    tts_engine,
                    now,
                ),
            )
            self._conn.commit()
        return turn_id

    def mark_last_turn_interrupted(self, session_id: str) -> None:
        with self._lock:
            row = self._conn.execute(
                "SELECT id FROM voice_turns WHERE session_id = ? ORDER BY created_at DESC LIMIT 1",
                (session_id,),
            ).fetchone()
            if row:
                self._conn.execute(
                    "UPDATE voice_turns SET interrupted = 1 WHERE id = ?", (row["id"],)
                )
                self._conn.commit()

    def get_total_turns(self) -> int:
        with self._lock:
            return int(self._conn.execute("SELECT COUNT(*) FROM voice_turns").fetchone()[0])

    def get_ops_state(self, tenant_id: str | None = None) -> dict[str, Any]:
        target_id = tenant_id or DEFAULT_TENANT_ID
        tenant = self.get_tenant(target_id)
        if tenant is None:
            all_tenants = self.list_tenants()
            tenant = all_tenants[0] if all_tenants else None
            target_id = tenant["id"] if tenant else DEFAULT_TENANT_ID

        with self._lock:
            turns_rows = self._conn.execute(
                "SELECT * FROM voice_turns WHERE tenant_id = ? ORDER BY created_at DESC LIMIT 20",
                (target_id,),
            ).fetchall()
            stats = self._conn.execute(
                """
                SELECT
                    COUNT(*) AS total_turns,
                    COALESCE(AVG(stt_ms), 0) AS avg_stt_ms,
                    COALESCE(AVG(llm_ms), 0) AS avg_llm_ms,
                    COALESCE(AVG(tool_ms), 0) AS avg_tool_ms,
                    COALESCE(AVG(tts_ms), 0) AS avg_tts_ms,
                    COALESCE(AVG(total_ms), 0) AS avg_total_ms
                FROM voice_turns
                WHERE tenant_id = ?
                """,
                (target_id,),
            ).fetchone()

        recent_turns: list[dict[str, Any]] = []
        for r in turns_rows:
            item = dict(r)
            item["tool_calls"] = json.loads(item["tool_calls_json"])
            item["interrupted"] = bool(item["interrupted"])
            recent_turns.append(item)

        return {
            "tenant": tenant,
            "appointments": self.list_appointments(target_id),
            "callbacks": self.list_callbacks(target_id),
            "orders": self.list_orders(target_id),
            "support_tickets": self.list_support_tickets(target_id),
            "recent_turns": recent_turns,
            "metrics": {
                "total_turns": int(stats["total_turns"]),
                "avg_stt_ms": round(float(stats["avg_stt_ms"]), 1),
                "avg_llm_ms": round(float(stats["avg_llm_ms"]), 1),
                "avg_tool_ms": round(float(stats["avg_tool_ms"]), 1),
                "avg_tts_ms": round(float(stats["avg_tts_ms"]), 1),
                "avg_total_ms": round(float(stats["avg_total_ms"]), 1),
            },
        }
