"""Módulo 1: Historial Infinito + endpoint /api/now-playing."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException

from alecify.config import get_settings
from alecify.database import upsert_play_history, get_last_played
from alecify.scheduler import add_interval_job
from alecify.spotify_client import SpotifyClient, SpotifyRateLimit

log = logging.getLogger(__name__)
settings = get_settings()
router = APIRouter(tags=["now-playing"])
_spotify = SpotifyClient()


def _parse_played_at(played_at_str: str) -> datetime:
    # Spotify devuelve ISO8601 con Z
    return datetime.fromisoformat(played_at_str.replace("Z", "+00:00"))


def _extract_track(item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    track = item.get("track")
    if not track or not track.get("id"):
        return None
    played_at = _parse_played_at(item["played_at"])
    return {
        "track_id": track["id"],
        "track_name": track["name"],
        "artist_name": ", ".join(a["name"] for a in track["artists"]),
        "album_name": track["album"]["name"],
        "duration_ms": track["duration_ms"],
        "played_at": played_at,
    }


async def fetch_and_store_recent() -> None:
    """Job programado cada 25 min."""
    try:
        items = _spotify.current_user_recently_played(limit=50)
    except SpotifyRateLimit as e:
        log.warning("Rate limit Spotify (history): retry after %ds", e.retry_after)
        return
    except Exception as e:
        log.error("Error obteniendo recently_played: %s", e)
        return

    tracks = [_extract_track(it) for it in items]
    tracks = [t for t in tracks if t]
    if tracks:
        inserted = upsert_play_history(tracks)
        log.info("Historial: %d nuevas reproducciones guardadas", inserted)


# -------------------------------------------------
# Endpoint FastAPI
# -------------------------------------------------
@router.get("/api/now-playing")
async def now_playing() -> Dict[str, Any]:
    """Devuelve la canción actual o la última escuchada."""
    # 1. Intento currently playing
    try:
        current = _spotify.current_user_playing_track()
    except SpotifyRateLimit as e:
        raise HTTPException(503, f"Rate limited, retry after {e.retry_after}s") from e
    except Exception as e:
        log.error("Error currently_playing: %s", e)
        current = None

    if current and current.get("is_playing") and current.get("item"):
        track = current["item"]
        return {
            "is_playing": True,
            "track_id": track["id"],
            "track_name": track["name"],
            "artist_name": ", ".join(a["name"] for a in track["artists"]),
            "album_name": track["album"]["name"],
            "album_image": track["album"]["images"][0]["url"] if track["album"]["images"] else None,
            "progress_ms": current.get("progress_ms"),
            "duration_ms": track["duration_ms"],
            "played_at": datetime.utcnow().isoformat() + "Z",
        }

    # 2. Fallback: última en historial
    last = get_last_played(limit=1)
    if last:
        row = last[0]
        return {
            "is_playing": False,
            "track_id": row["track_id"],
            "track_name": row["track_name"],
            "artist_name": row["artist_name"],
            "album_name": row["album_name"],
            "album_image": None,
            "progress_ms": None,
            "duration_ms": row["duration_ms"],
            "played_at": row["played_at"].isoformat() + "Z",
        }

    raise HTTPException(404, "No hay historial de reproducción")


# -------------------------------------------------
# Registro del job
# -------------------------------------------------
def register_jobs() -> None:
    add_interval_job(fetch_and_store_recent, minutes=25, id="history_tracker")
    log.info("Job 'history_tracker' registrado (cada 25 min)")