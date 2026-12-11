"""Thread-safe SQLite operations database for orders, appointments, tickets, and voice turns."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


class Database:
    """SQLite WAL-mode database backing VoxOps tools and latency telemetry."""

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

    def init_schema(self) -> None:
        """Create tables if they do not exist."""
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS orders (
                    order_id TEXT PRIMARY KEY,
                    customer_name TEXT NOT NULL,
                    item TEXT NOT NULL,
                    status TEXT NOT NULL,
                    eta TEXT NOT NULL,
                    carrier TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS appointments (
                    id TEXT PRIMARY KEY,
                    customer_name TEXT NOT NULL,
                    slot TEXT NOT NULL,
                    topic TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS support_tickets (
                    id TEXT PRIMARY KEY,
                    customer_name TEXT NOT NULL,
                    priority TEXT NOT NULL,
                    issue_summary TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS voice_turns (
                    id TEXT PRIMARY KEY,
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
            self._conn.commit()

    def seed_demo_data(self, force: bool = False) -> None:
        """Idempotently seed sample orders, appointments, and tickets."""
        now = utc_now_iso()
        with self._lock:
            existing_orders = self._conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
            if existing_orders == 0 or force:
                if force:
                    self._conn.execute("DELETE FROM orders")
                    self._conn.execute("DELETE FROM appointments")
                    self._conn.execute("DELETE FROM support_tickets")

                orders = [
                    ("ORD-1001", "Sarah Jenkins", "Edge Gateway Pro Kit", "delivered", "Delivered Dec 9", "DHL Express", now),
                    ("ORD-1002", "Marcus Chen", "Enterprise GPU Node v2", "in_transit", "Tomorrow by 14:00", "FedEx Priority", now),
                    ("ORD-1003", "Priya Patel", "Sensor Array Bundle", "delayed_customs", "Est. Dec 15 (customs hold)", "UPS Freight", now),
                    ("ORD-1004", "David Miller", "Rack Telemetry Module", "processing", "Ships within 24 hours", "DHL Express", now),
                ]
                self._conn.executemany(
                    """
                    INSERT OR REPLACE INTO orders (order_id, customer_name, item, status, eta, carrier, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    orders,
                )

                self._conn.execute(
                    """
                    INSERT OR IGNORE INTO appointments (id, customer_name, slot, topic, status, created_at)
                    VALUES ('APT-9001', 'Marcus Chen', 'tomorrow 09:00 AM', 'Hardware rack pre-flight check', 'confirmed', ?)
                    """,
                    (now,),
                )
                self._conn.execute(
                    """
                    INSERT OR IGNORE INTO appointments (id, customer_name, slot, topic, status, created_at)
                    VALUES ('APT-9002', 'Priya Patel', 'tomorrow 02:00 PM', 'Customs clearance follow-up', 'confirmed', ?)
                    """,
                    (now,),
                )

                self._conn.execute(
                    """
                    INSERT OR IGNORE INTO support_tickets (id, customer_name, priority, issue_summary, status, created_at)
                    VALUES ('TKT-5001', 'Priya Patel', 'P2', 'ORD-1003 delayed in Frankfurt customs inspection', 'open', ?)
                    """,
                    (now,),
                )
                self._conn.commit()

    # ------------------------------------------------------------------
    # Tool Queries & Mutations
    # ------------------------------------------------------------------
    def get_order(self, order_id: str) -> dict[str, Any] | None:
        normalized = order_id.strip().upper()
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM orders WHERE UPPER(order_id) = ?", (normalized,)
            ).fetchone()
        return dict(row) if row else None

    def list_orders(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM orders ORDER BY order_id ASC").fetchall()
        return [dict(r) for r in rows]

    def list_appointments(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM appointments ORDER BY created_at DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def get_available_slots(self, date_label: str = "tomorrow") -> list[str]:
        candidates = [
            f"{date_label} 09:00 AM",
            f"{date_label} 10:00 AM",
            f"{date_label} 11:30 AM",
            f"{date_label} 02:00 PM",
            f"{date_label} 04:00 PM",
        ]
        with self._lock:
            booked = {
                row["slot"].lower()
                for row in self._conn.execute(
                    "SELECT slot FROM appointments WHERE status = 'confirmed'"
                ).fetchall()
            }
        return [slot for slot in candidates if slot.lower() not in booked]

    def book_appointment(self, customer_name: str, slot: str, topic: str) -> dict[str, Any]:
        apt_id = f"APT-{uuid.uuid4().hex[:6].upper()}"
        now = utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO appointments (id, customer_name, slot, topic, status, created_at)
                VALUES (?, ?, ?, ?, 'confirmed', ?)
                """,
                (apt_id, customer_name.strip(), slot.strip(), topic.strip(), now),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM appointments WHERE id = ?", (apt_id,)
            ).fetchone()
        return dict(row)  # type: ignore[arg-type]

    def create_support_ticket(
        self,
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
                INSERT INTO support_tickets (id, customer_name, priority, issue_summary, status, created_at)
                VALUES (?, ?, ?, ?, 'open', ?)
                """,
                (ticket_id, customer_name.strip(), clean_priority, issue_summary.strip(), now),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM support_tickets WHERE id = ?", (ticket_id,)
            ).fetchone()
        return dict(row)  # type: ignore[arg-type]

    def list_support_tickets(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM support_tickets ORDER BY created_at DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Telemetry & Ops State
    # ------------------------------------------------------------------
    def record_voice_turn(
        self,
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
                    id, session_id, input_mode, transcript, reply, tool_calls_json,
                    stt_ms, llm_ms, tool_ms, tts_ms, total_ms, tts_engine, interrupted, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    turn_id,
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

    def get_ops_state(self) -> dict[str, Any]:
        with self._lock:
            turns_rows = self._conn.execute(
                "SELECT * FROM voice_turns ORDER BY created_at DESC LIMIT 20"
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
                """
            ).fetchone()

        recent_turns: list[dict[str, Any]] = []
        for r in turns_rows:
            item = dict(r)
            item["tool_calls"] = json.loads(item["tool_calls_json"])
            item["interrupted"] = bool(item["interrupted"])
            recent_turns.append(item)

        return {
            "orders": self.list_orders(),
            "appointments": self.list_appointments(),
            "support_tickets": self.list_support_tickets(),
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
