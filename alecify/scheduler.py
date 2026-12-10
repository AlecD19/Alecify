"""Configuración de APScheduler con zona horaria."""
from __future__ import annotations

import logging
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from alecify.config import get_settings

log = logging.getLogger(__name__)
settings = get_settings()

scheduler = AsyncIOScheduler(timezone=settings.tz)


def start_scheduler() -> None:
    scheduler.start()
    log.info("Scheduler iniciado en zona horaria %s", settings.tz)


def shutdown_scheduler() -> None:
    scheduler.shutdown(wait=False)
    log.info("Scheduler detenido")


# -------------------------------------------------
# Registros de jobs (los módulos importan y añaden sus jobs)
# -------------------------------------------------
def add_interval_job(func, minutes: int, id: str, **kwargs) -> None:
    scheduler.add_job(
        func,
        IntervalTrigger(minutes=minutes, timezone=settings.tz),
        id=id,
        replace_existing=True,
        **kwargs,
    )


def add_cron_job(func, cron: str, id: str, **kwargs) -> None:
    scheduler.add_job(
        func,
        CronTrigger.from_crontab(cron, timezone=settings.tz),
        id=id,
        replace_existing=True,
        **kwargs,
    )