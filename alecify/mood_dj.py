"""Módulo 4: Generador de Playlists Contextuales y Limpiador (06:00 y 22:00)."""
from __future__ import annotations
import unicodedata

import asyncio
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

import spotipy

from alecify.config import get_settings
from alecify.database import save_playlist_snapshot
from alecify.scheduler import add_cron_job
from alecify.spotify_client import SpotifyClient, SpotifyRateLimit

log = logging.getLogger(__name__)
settings = get_settings()
_spotify = SpotifyClient()
rules = settings.load_rules()["mood_dj"]
GENRES_CACHE_FILE: Path = settings.cache_path.parent / "artist_genres_cache.json"


def _load_genres_cache() -> Dict[str, List[str]]:
    if GENRES_CACHE_FILE.exists():
        try:
            return json.loads(GENRES_CACHE_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _signature(track: Dict[str, Any]) -> str:
    artists = track.get("artists") or [{"name": "unknown"}]
    main_artist = artists[0]["name"].lower().strip()
    name = track.get("name", "").lower().strip()
    return f"{main_artist}||{name}"


def _deduplicate(tracks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen: Set[str] = set()
    unique = []
    for t in tracks:
        if not t or not t.get("id"):
            continue
        sig = _signature(t)
        if sig not in seen:
            seen.add(sig)
            unique.append(t)
    return unique


def _strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))

def _matches_keywords(items: Set[str], keywords: Set[str]) -> bool:
    if not items or not keywords:
        return False
    for item in items:
        for kw in keywords:
            a, b = _strip_accents(item), _strip_accents(kw)
            if b in a or a in b:
                return True
    return False


def _filter_tracks(
    tracks: List[Dict[str, Any]],
    seed_keywords: List[str],
    seed_artists: List[str],
    cache: Dict[str, List[str]],
) -> List[Dict[str, Any]]:
    kw_set = {k.lower().strip() for k in seed_keywords if k.strip()}
    art_set = {a.lower().strip() for a in seed_artists if a.strip()}
    if not kw_set and not art_set:
        return [t for t in tracks if t.get("id")]

    filtered = []
    for t in tracks:
        if not t.get("id") or not t.get("artists"):
            continue
        track_artists = {a.get("name", "").lower().strip() for a in t["artists"] if a.get("name")}
        if _matches_keywords(track_artists, art_set):
            filtered.append(t)
            continue

        aid = t["artists"][0].get("id")
        cached_genres = {g.lower() for g in cache.get(aid, [])} if aid else set()
        if _matches_keywords(cached_genres, kw_set):
            filtered.append(t)

    return filtered


async def _get_top_tracks(
    limit: int,
    time_range: str,
    cache: Dict[str, List[str]],
    seed_keywords: Optional[List[str]] = None,
    seed_artists: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    try:
        top = _spotify.current_user_top_tracks(limit=limit, time_range=time_range)
    except SpotifyRateLimit as e:
        log.warning("Rate limit top_tracks: %ds", e.retry_after)
        return []
    except Exception as e:
        log.error("Error top_tracks: %s", e)
        return []

    return _filter_tracks(top, seed_keywords or [], seed_artists or [], cache)


async def _get_saved_tracks_matching(
    seed_keywords: List[str],
    seed_artists: List[str],
    cache: Dict[str, List[str]],
    max_scan: int = 1500,
) -> List[Dict[str, Any]]:
    all_saved: List[Dict[str, Any]] = []
    offset = 0
    while offset < max_scan:
        try:
            if offset > 0:
                await asyncio.sleep(0.3)
            batch = _spotify.current_user_saved_tracks(limit=50, offset=offset)
            if not batch:
                break
            all_saved.extend(item["track"] for item in batch if item.get("track"))
            if len(batch) < 50:
                break
            offset += 50
        except SpotifyRateLimit:
            await asyncio.sleep(35)
        except Exception as e:
            log.warning("Error paginando saved_tracks en offset %d: %s", offset, e)
            break

    return _filter_tracks(all_saved, seed_keywords, seed_artists, cache)


async def _search_tracks_by_terms(terms: List[str], per_term: int = 10) -> List[Dict[str, Any]]:
    found: List[Dict[str, Any]] = []
    for term in terms[:6]:
        try:
            await asyncio.sleep(0.35)
            resp = _spotify.search(q=term, type="track", limit=min(per_term, 10), market="MX")
            items = resp.get("tracks", {}).get("items", [])
            found.extend(items)
        except Exception as e:
            log.warning("Error buscando tracks para '%s': %s", term, e)
    return found


async def update_gym_playlist() -> None:
    """06:00 - Alec: Modo Gym"""
    log.info("Actualizando playlist Gym...")
    cfg = rules["gym_morning"]
    src = cfg["source_rules"]
    seed_genres = src.get("seed_genres", ["rock", "electronic", "workout", "metal"])
    seed_artists = src.get("seed_artists", [])
    cache = _load_genres_cache()

    saved_gym = await _get_saved_tracks_matching(seed_genres, seed_artists, cache, max_scan=1500)
    top_short = await _get_top_tracks(50, "short_term", cache, seed_genres, seed_artists)
    top_med = await _get_top_tracks(50, "medium_term", cache, seed_genres, seed_artists)

    combined = _deduplicate(top_short + top_med + saved_gym)

    if len(combined) < 120:
        searched = await _search_tracks_by_terms([f"{g} workout" for g in seed_genres], per_term=10)
        combined = _deduplicate(combined + searched)

    final_tracks = combined[:250]
    await _replace_playlist(cfg["playlist_name"], cfg["description"], final_tracks)
    log.info("Gym playlist actualizada: %d tracks", len(final_tracks))


async def update_code_playlist() -> None:
    """22:00 - Alec: Modo Código / Madrugada"""
    log.info("Actualizando playlist Código...")
    cfg = rules["code_night"]
    src = cfg["source_rules"]
    seed_tags = src.get("seed_tags", ["chill", "indie", "instrumental", "ambient", "bolero"])
    seed_artists = src.get("seed_artists", [])
    cache = _load_genres_cache()

    saved_code = await _get_saved_tracks_matching(seed_tags, seed_artists, cache, max_scan=1500)
    matched_top = await _get_top_tracks(50, "medium_term", cache, seed_tags, seed_artists)
    matched_long = await _get_top_tracks(50, "long_term", cache, seed_tags, seed_artists)

    combined = _deduplicate(matched_top + matched_long + saved_code)

    if len(combined) < 120:
        searched = await _search_tracks_by_terms(seed_tags, per_term=10)
        combined = _deduplicate(combined + searched)

    final_tracks = combined[:250]
    await _replace_playlist(cfg["playlist_name"], cfg["description"], final_tracks)
    log.info("Code playlist actualizada: %d tracks", len(final_tracks))


async def _replace_playlist(name: str, description: str, tracks: List[Dict[str, Any]]) -> None:
    me = _spotify.me()
    playlists = _spotify.current_user_playlists(limit=50)
    playlist_id = None
    for pl in playlists.get("items", []):
        if pl["name"] == name:
            playlist_id = pl["id"]
            break

    if not playlist_id:
        try:
            created = _spotify.user_playlist_create(
                me["id"], name, public=False, description=description
            )
            playlist_id = created["id"]
        except spotipy.exceptions.SpotifyException as e:
            if e.http_status == 403:
                log.error(
                    "Spotify bloqueó crear '%s' (403). Créala vacía manualmente en Spotify con ese nombre exacto.",
                    name,
                )
                return
            raise

    uris = [f"spotify:track:{t['id']}" for t in tracks if t.get("id")]
    try:
        _spotify.playlist_replace_items(playlist_id, uris)
    except spotipy.exceptions.SpotifyException as e:
        if e.http_status == 403:
            log.error(
                "Spotify bloqueó escribir en '%s' (ID: %s). Verifica que sea Privada en Spotify.",
                name,
                playlist_id,
            )
            return
        raise

    signatures = [_signature(t) for t in tracks]
    save_playlist_snapshot(name, signatures)


async def deduplicate_managed_playlists() -> None:
    managed = [
        rules["gym_morning"]["playlist_name"],
        rules["code_night"]["playlist_name"],
        *[v["name"] for v in settings.load_rules()["playlists"].values()],
    ]
    for name in set(managed):
        try:
            playlists = _spotify.current_user_playlists(limit=50)
            pl_id = next((p["id"] for p in playlists.get("items", []) if p["name"] == name), None)
            if not pl_id:
                continue

            all_items = []
            offset = 0
            while True:
                resp = _spotify.playlist_items(pl_id, limit=100, offset=offset)
                items = resp.get("items", [])
                all_items.extend(items)
                if len(items) < 100:
                    break
                offset += 100

            seen: Set[str] = set()
            to_keep = []
            for item in all_items:
                track = item.get("track") or item.get("item")
                if not track or not track.get("id"):
                    continue
                sig = _signature(track)
                if sig not in seen:
                    seen.add(sig)
                    to_keep.append(track["id"])

            if len(to_keep) < len(all_items):
                _spotify.playlist_replace_items(pl_id, [f"spotify:track:{tid}" for tid in to_keep])
                log.info(
                    "Deduplicada playlist '%s': %d -> %d tracks", name, len(all_items), len(to_keep)
                )
        except Exception as e:
            log.error("Error deduplicando %s: %s", name, e)


def register_jobs() -> None:
    add_cron_job(update_gym_playlist, "0 6 * * *", id="mood_dj_gym")
    add_cron_job(update_code_playlist, "0 22 * * *", id="mood_dj_code")
    add_cron_job(deduplicate_managed_playlists, "0 4 * * 0", id="mood_dj_dedup")
    log.info("Jobs 'mood_dj' registrados (06:00, 22:00, dedup domingos 04:00)")