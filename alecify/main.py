"""Punto de entrada: FastAPI + APScheduler + logging."""
from __future__ import annotations

import logging
import sys
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import ORJSONResponse

from alecify.config import get_settings
from alecify.database import init_mysql
from alecify.history_tracker import router as history_router
from alecify.scheduler import start_scheduler, shutdown_scheduler
from alecify.liked_sorter import register_jobs as register_liked_jobs
from alecify.release_radar import register_jobs as register_radar_jobs
from alecify.mood_dj import register_jobs as register_mood_jobs
from alecify.history_tracker import register_jobs as register_history_jobs

settings = get_settings()

# -------------------------------------------------
# Logging
# -------------------------------------------------
logging.basicConfig(
    level=settings.log_level,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[logging.StreamHandler(sys.stdout)],
)
# Silenciar loggers ruidosos
logging.getLogger("apscheduler").setLevel(logging.WARNING)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("spotipy").setLevel(logging.WARNING)

log = logging.getLogger("alecify")


# -------------------------------------------------
# Lifespan
# -------------------------------------------------
@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info("Iniciando Alecify v%s", "1.0.0")
    init_mysql()
    register_history_jobs()
    register_liked_jobs()
    register_radar_jobs()
    register_mood_jobs()
    start_scheduler()
    yield
    shutdown_scheduler()
    log.info("Alecify detenido")


# -------------------------------------------------
# App
# -------------------------------------------------
app = FastAPI(
    title="Alecify",
    description="Microservicio de automatización musical para Spotify",
    version="1.0.0",
    default_response_class=ORJSONResponse,
    lifespan=lifespan,
)

app.include_router(history_router)


@app.get("/healthz")
async def healthz() -> dict:
    return {"status": "ok", "service": "alecify"}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "alecify.main:app",
        host=settings.app_host,
        port=settings.app_port,
        log_level=settings.log_level.lower(),
    )