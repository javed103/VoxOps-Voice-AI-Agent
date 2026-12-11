"""FastAPI dependency providers."""

from fastapi import Request, WebSocket

from app.config import get_settings
from app.db.database import Database

_fallback_db: Database | None = None


def get_db(request: Request) -> Database:
    """Return active SQLite Database instance attached to `app.state`."""
    db = getattr(request.app.state, "db", None)
    if db is not None:
        return db
    global _fallback_db
    if _fallback_db is None:
        _fallback_db = Database(get_settings().database_path)
    return _fallback_db


def get_ws_db(websocket: WebSocket) -> Database:
    """Return active Database instance for WebSocket handlers."""
    db = getattr(websocket.app.state, "db", None)
    if db is not None:
        return db
    global _fallback_db
    if _fallback_db is None:
        _fallback_db = Database(get_settings().database_path)
    return _fallback_db
