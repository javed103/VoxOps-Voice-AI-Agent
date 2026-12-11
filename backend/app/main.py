"""FastAPI entrypoint for VoxOps Real-Time Voice AI Ops Agent."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import router as voice_router
from app.config import get_settings
from app.db.database import Database


@asynccontextmanager
async def lifespan(application: FastAPI):
    """Initialize SQLite Ops database and seed sample orders/appointments/tickets."""
    settings = get_settings()
    db = Database(settings.database_path)
    if settings.auto_seed:
        db.seed_demo_data(force=False)
    application.state.db = db
    try:
        yield
    finally:
        db.close()


def create_app() -> FastAPI:
    """Create and configure the VoxOps FastAPI application."""
    settings = get_settings()
    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description="Real-Time Streaming Voice AI Ops & Support Agent",
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    application.include_router(voice_router)
    return application


app = create_app()
