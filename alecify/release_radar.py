"""Módulo 3: Radar Privado de Estrenos (viernes 08:00)."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Set

import spotipy

from alecify.config import get_settings
from alecify.discord_webhook import DiscordWebhook
from alecify.scheduler import add_cron_job
from alecify.spotify_client import SpotifyClient, SpotifyRateLimit

log = logging.getLogger(__name__)
settings = get_settings()
_spotify = SpotifyClient()
_discord = DiscordWebhook(settings.discord_webhook_url)

PLAYLIST_NAME = "Viernes Radar Alec"
PLAYLIST_DESC = "🤖 Actualizado cada viernes: estrenos de tus top artists (últimos 7 días)"


def _is_recent_release(release_date: str, days: int = 7) -> bool:
    try:
        if len(release_date) == 4:
            rd = datetime(int(release_date), 1, 1)
        elif len(release_date) == 7:
            rd = datetime.strptime(release_date, "%Y-%m")
        else:
            rd = datetime.strptime(release_date, "%Y-%m-%d")
        return datetime.utcnow() - rd <= timedelta(days=days)
    except Exception:
        return False


async def _get_top_artists(limit: int = 50) -> List[Dict[str, Any]]:
    try:
        return _spotify.current_user_top_artists(limit=limit, time_range="medium_term")
    except SpotifyRateLimit as e:
        log.warning("Rate limit top_artists: %ds", e.retry_after)
        return []


async def _search_new_releases(artist: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Busca álbumes/singles del artista en últimos 7 días."""
    artist_name = artist["name"]
    results: List[Dict[str, Any]] = []

    try:
        resp = _spotify.search(
            q=f"artist:{artist_name}",
            type="album",
            limit=20,
            market="MX",
        )
    except SpotifyRateLimit as e:
        log.warning("Rate limit search %s: %ds", artist_name, e.retry_after)
        return []
    except Exception as e:
        log.error("Error search %s: %s", artist_name, e)
        return []

    for album in resp.get("albums", {}).get("items", []):
        if album.get("album_type") not in ("album", "single", "ep"):
            continue
        if not _is_recent_release(album.get("release_date", "")):
            continue
        artists = album.get("artists") or []
        if not artists or artists[0]["name"].lower() != artist_name.lower():
            continue

        try:
            full = _spotify.album(album["id"])
        except Exception:
            full = album

        tracks_items = full.get("tracks", {}).get("items", [])
        results.append(
            {
                "id": full["id"],
                "name": full["name"],
                "artist_name": artist_name,
                "release_type": full["album_type"],
                "release_date": full["release_date"],
                "total_tracks": full.get("total_tracks", len(tracks_items)),
                "image_url": full["images"][0]["url"] if full.get("images") else None,
                "spotify_url": full["external_urls"]["spotify"],
                "track_uris": [f"spotify:track:{t['id']}" for t in tracks_items if t.get("id")],
            }
        )
    return results


async def run_release_radar() -> None:
    log.info("Iniciando release_radar...")
    top_artists = await _get_top_artists()
    if not top_artists:
        return

    all_releases: List[Dict[str, Any]] = []
    seen_ids: Set[str] = set()

    for artist in top_artists:
        releases = await _search_new_releases(artist)
        for r in releases:
            if r["id"] not in seen_ids:
                seen_ids.add(r["id"])
                all_releases.append(r)

    playlist_id = await _get_or_create_playlist()

    if not all_releases:
        log.info("No hay estrenos nuevos esta semana")
        if playlist_id:
            await _replace_playlist_tracks(playlist_id, [])
        await _discord.send_release_radar([], "")
        return

    all_releases.sort(key=lambda x: x["release_date"], reverse=True)

    track_uris: List[str] = []
    for r in all_releases:
        track_uris.extend(r["track_uris"])

    if playlist_id:
        await _replace_playlist_tracks(playlist_id, track_uris)
        playlist_url = f"https://open.spotify.com/playlist/{playlist_id}"
    else:
        playlist_url = ""

    await _discord.send_release_radar(all_releases, playlist_url)
    log.info("Release radar completado: %d releases", len(all_releases))


async def _get_or_create_playlist() -> Optional[str]:
    me = _spotify.me()
    playlists = _spotify.current_user_playlists(limit=50)
    for pl in playlists.get("items", []):
        if pl["name"] == PLAYLIST_NAME:
            return pl["id"]
    try:
        created = _spotify.user_playlist_create(
            me["id"], PLAYLIST_NAME, public=False, description=PLAYLIST_DESC
        )
        return created["id"]
    except spotipy.exceptions.SpotifyException as e:
        if e.http_status == 403:
            log.error(
                "Spotify bloqueó crear '%s' (403). Créala vacía manualmente en Spotify con ese nombre exacto.",
                PLAYLIST_NAME,
            )
            return None
        raise


async def _replace_playlist_tracks(playlist_id: str, uris: List[str]) -> None:
    _spotify.playlist_replace_items(playlist_id, uris[:10000])


def register_jobs() -> None:
    add_cron_job(run_release_radar, "0 8 * * 5", id="release_radar")
    log.info("Job 'release_radar' registrado (viernes 08:00)")