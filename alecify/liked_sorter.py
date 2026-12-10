"""Módulo 2: Clasificador Inteligente de Me Gusta con Auto-Aprendizaje (cada 6h)."""
from __future__ import annotations

import asyncio
import json
import logging
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Set

import spotipy

from alecify.config import get_settings
from alecify.database import (
    get_processed_set,
    mark_track_processed,
)
from alecify.musicbrainz_client import MusicBrainzClient
from alecify.scheduler import add_interval_job
from alecify.spotify_client import SpotifyClient, SpotifyRateLimit

log = logging.getLogger(__name__)
settings = get_settings()
_spotify = SpotifyClient()
_mb = MusicBrainzClient()

DATA_DIR: Path = settings.cache_path.parent
GENRES_CACHE_FILE: Path = DATA_DIR / "artist_genres_cache.json"
ARTIST_TRACKER_FILE: Path = DATA_DIR / "artist_tracker.json"
LEARNED_ARTISTS_FILE: Path = DATA_DIR / "learned_artists.json"
AUTO_LEARN_THRESHOLD = 2
FALLBACK_PLAYLIST_KEY = "auto_pop_hits"


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in s if not unicodedata.combining(c)).lower().strip()


def _load_json(path: Path) -> Dict[str, Any]:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _save_json(path: Path, data: Dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        log.warning("No se pudo guardar %s: %s", path.name, e)


def _get_merged_rules() -> tuple[Set[str], Set[str], Dict[str, Any]]:
    """Carga rules.json y le suma los artistas auto-aprendidos en /app/data/learned_artists.json."""
    base = settings.load_rules()
    neg_genres = {_norm(s) for s in base["negative_filters"]["artist_genres"] if s}
    neg_tags = {_norm(s) for s in base["negative_filters"]["track_tags"] if s}
    playlists = base["playlists"]

    learned = _load_json(LEARNED_ARTISTS_FILE)
    for pl_key, extra_artists in learned.items():
        if pl_key in playlists and isinstance(extra_artists, list):
            current = playlists[pl_key]["rules"].setdefault("any_of_artists", [])
            existing_norm = {_norm(a) for a in current}
            for art in extra_artists:
                if _norm(art) not in existing_norm:
                    current.append(art)
                    existing_norm.add(_norm(art))

    return neg_genres, neg_tags, playlists


def _matches_any_keyword(items: Set[str], keywords: Set[str]) -> bool:
    if not items or not keywords:
        return False
    for item in items:
        for kw in keywords:
            if kw in item or item in kw:
                return True
    return False


def _evaluate_rules(
    playlist_rules: Dict[str, Any],
    artist_names: List[str],
    artist_genres: List[str],
    track_tags: List[str],
    popularity: int = 0,
    track_name: str = "",
) -> List[str]:
    matched: List[str] = []
    an = {_norm(a) for a in artist_names if a}
    ag = {_norm(g) for g in artist_genres if g}
    tt = {_norm(t) for t in track_tags if t}
    title = _norm(track_name)

    for key, conf in playlist_rules.items():
        r = conf["rules"]
        ok = False

        if "any_of_artists" in r:
            target_artists = {_norm(a) for a in r["any_of_artists"] if a}
            if _matches_any_keyword(an, target_artists):
                ok = True

        if not ok and "any_of_genres" in r:
            target_genres = {_norm(g) for g in r["any_of_genres"] if g}
            if _matches_any_keyword(ag, target_genres):
                ok = True

        if not ok and "any_of_tags" in r:
            target_tags = {_norm(t) for t in r["any_of_tags"] if t}
            if _matches_any_keyword(tt, target_tags):
                ok = True

        if not ok and title and "any_of_title_keywords" in r:
            title_kws = {_norm(k) for k in r["any_of_title_keywords"] if k}
            if any(kw in title for kw in title_kws):
                ok = True

        if not ok:
            continue

        if "min_popularity" in r and popularity < r["min_popularity"]:
            continue

        matched.append(key)

    return matched


async def _get_or_create_playlist(playlist_rules: Dict[str, Any], playlist_key: str) -> str | None:
    conf = playlist_rules[playlist_key]
    me = _spotify.me()
    user_id = me["id"]

    playlists = _spotify.current_user_playlists(limit=50)
    for pl in playlists.get("items", []):
        if pl["name"] == conf["name"]:
            return pl["id"]

    try:
        created = _spotify.user_playlist_create(
            user_id, conf["name"], public=False, description=conf["description"]
        )
        return created["id"]
    except spotipy.exceptions.SpotifyException as e:
        if e.http_status == 403:
            log.error(
                "Spotify bloqueó crear '%s' (403). Créala vacía en Spotify con ese nombre exacto.",
                conf["name"],
            )
            return None
        raise


async def _add_tracks_to_playlist(playlist_id: str, track_uris: List[str]) -> None:
    existing: Set[str] = set()
    offset = 0
    try:
        while True:
            resp = _spotify.playlist_items(playlist_id, limit=100, offset=offset)
            items = resp.get("items", [])
            for it in items:
                track = it.get("track") or it.get("item")
                if track and track.get("uri"):
                    existing.add(track["uri"])
            if len(items) < 100:
                break
            offset += 100
    except Exception:
        pass

    # Deduplicar manteniendo orden
    unique_new = list(dict.fromkeys(u for u in track_uris if u not in existing))
    if unique_new:
        _spotify.playlist_add_items(playlist_id, unique_new)
        log.info("Añadidos %d tracks a playlist %s", len(unique_new), playlist_id)


async def _infer_playlists_for_artist(
    artist_norm: str,
    info: Dict[str, Any],
    playlist_rules: Dict[str, Any],
    genres_cache: Dict[str, List[str]],
    allow_api: bool = True,
) -> List[str]:
    """Deduce a qué playlist(s) mandar un artista nuevo que ya juntó >= 2 Me Gusta."""
    artist_id = info.get("artist_id")
    genres: List[str] = list(genres_cache.get(artist_id, [])) if artist_id else []
    tags: List[str] = []

    if allow_api and artist_id:
        if not genres and artist_id not in genres_cache:
            try:
                await asyncio.sleep(1.0)
                art_obj = _spotify.artist(artist_id)
                genres = art_obj.get("genres", [])
                genres_cache[artist_id] = genres
            except Exception:
                genres_cache[artist_id] = []

        if not genres:
            try:
                tags = await asyncio.wait_for(_mb.get_artist_tags(artist_id), timeout=3.0)
            except Exception:
                tags = []

    # Evaluar contra géneros, tags, colaboraciones y títulos históricos del artista
    sample_titles = " ".join(info.get("titles", []))
    co_artists = info.get("co_artists", [])
    matched = _evaluate_rules(
        playlist_rules,
        artist_names=co_artists,
        artist_genres=genres,
        track_tags=tags,
        track_name=sample_titles,
    )

    if matched:
        return matched

    # Respaldo inteligente para asegurar >= 75% de clasificación en artistas sin metadatos
    return [FALLBACK_PLAYLIST_KEY] if FALLBACK_PLAYLIST_KEY in playlist_rules else []


async def process_liked_tracks(full_scan: bool = False) -> None:
    """Clasifica Me Gusta y auto-aprende artistas al llegar a 2 canciones guardadas."""
    log.info("Iniciando liked_sorter (full_scan=%s)...", full_scan)
    neg_genres, neg_tags, playlist_rules = _get_merged_rules()
    processed = get_processed_set("liked_sorter")

    new_tracks: List[Dict[str, Any]] = []
    offset = 0
    max_items = 5000 if full_scan else 200

    while offset < max_items:
        try:
            if offset > 0:
                await asyncio.sleep(0.3)
            saved = _spotify.current_user_saved_tracks(limit=50, offset=offset)
        except SpotifyRateLimit:
            log.info("Rate limit en saved_tracks; esperando 35s...")
            await asyncio.sleep(35)
            continue
        except Exception as e:
            log.error("Error saved_tracks en offset %d: %s", offset, e)
            break

        if not saved:
            break

        page_new = 0
        for item in saved:
            track = item.get("track")
            if not track or not track.get("id"):
                continue
            if track["id"] in processed:
                continue
            new_tracks.append(track)
            page_new += 1

        if len(saved) < 50:
            break
        if not full_scan and page_new == 0:
            break
        offset += 50

    total = len(new_tracks)
    if not total:
        log.info("No hay tracks nuevos para evaluar")
        return

    log.info("Evaluando %d tracks nuevos...", total)
    playlist_buckets: Dict[str, List[str]] = {}
    genres_cache = _load_json(GENRES_CACHE_FILE)
    tracker = _load_json(ARTIST_TRACKER_FILE)
    learned = _load_json(LEARNED_ARTISTS_FILE)
    evaluated_ids: List[str] = []
    cooldown_used = False
    artist_api_blocked = False

    for idx, track in enumerate(new_tracks, 1):
        if idx % 200 == 0 or idx == total:
            log.info("Progreso: %d/%d tracks evaluados...", idx, total)
            _save_json(GENRES_CACHE_FILE, genres_cache)

        tid = track["id"]
        tname = track.get("name", "")
        artists = track.get("artists") or []
        artist_names = [a.get("name", "") for a in artists if a.get("name")]
        primary_id = artists[0]["id"] if artists and artists[0].get("id") else None

        cached_genres = genres_cache.get(primary_id, []) if primary_id else []
        track_tags: List[str] = []

        matched = _evaluate_rules(
            playlist_rules,
            artist_names,
            cached_genres,
            track_tags,
            popularity=track.get("popularity", 0),
            track_name=tname,
        )

        # En revisiones incrementales (pocas rolas cada 6h), consultar géneros si no hubo match
        if not matched and not full_scan and primary_id and not artist_api_blocked:
            if primary_id not in genres_cache:
                try:
                    await asyncio.sleep(1.0)
                    art_obj = _spotify.artist(primary_id)
                    genres_cache[primary_id] = art_obj.get("genres", [])
                except SpotifyRateLimit:
                    if not cooldown_used:
                        cooldown_used = True
                        await asyncio.sleep(35)
                        try:
                            art_obj = _spotify.artist(primary_id)
                            genres_cache[primary_id] = art_obj.get("genres", [])
                        except Exception:
                            artist_api_blocked = True
                    else:
                        artist_api_blocked = True
                except Exception:
                    genres_cache[primary_id] = []

            cached_genres = genres_cache.get(primary_id, [])
            if not cached_genres:
                try:
                    track_tags = await asyncio.wait_for(_mb.get_artist_tags(primary_id), timeout=3.0)
                except Exception:
                    track_tags = []

            if cached_genres or track_tags:
                matched = _evaluate_rules(
                    playlist_rules,
                    artist_names,
                    cached_genres,
                    track_tags,
                    popularity=track.get("popularity", 0),
                    track_name=tname,
                )

        ag = {_norm(g) for g in cached_genres if g}
        tt = {_norm(t) for t in track_tags if t}
        if _matches_any_keyword(ag, neg_genres) or _matches_any_keyword(tt, neg_tags):
            evaluated_ids.append(tid)
            continue

        # Registrar historial por artista para detectar cuando llegue a 2 canciones
        for a in artists:
            aname = a.get("name", "")
            anorm = _norm(aname)
            if not anorm:
                continue
            entry = tracker.setdefault(
                anorm,
                {
                    "display_name": aname,
                    "artist_id": a.get("id"),
                    "track_ids": [],
                    "titles": [],
                    "co_artists": [],
                    "resolved_playlists": [],
                },
            )
            if tid not in entry["track_ids"]:
                entry["track_ids"].append(tid)
            if tname and tname not in entry["titles"]:
                entry["titles"].append(tname)
            for other in artist_names:
                if _norm(other) != anorm and other not in entry["co_artists"]:
                    entry["co_artists"].append(other)
            if matched and not entry["resolved_playlists"]:
                entry["resolved_playlists"] = list(dict.fromkeys(matched))

        for pl_key in matched:
            playlist_buckets.setdefault(pl_key, []).append(f"spotify:track:{tid}")

        evaluated_ids.append(tid)

    # Auto-aprendizaje: cualquier artista nuevo con >= 2 Me Gusta se clasifica y rescata su rola #1
    newly_learned_count = 0
    for anorm, entry in tracker.items():
        if entry.get("resolved_playlists"):
            continue
        if len(entry.get("track_ids", [])) >= AUTO_LEARN_THRESHOLD:
            inferred = await _infer_playlists_for_artist(
                anorm,
                entry,
                playlist_rules,
                genres_cache,
                allow_api=not artist_api_blocked,
            )
            if inferred:
                entry["resolved_playlists"] = inferred
                newly_learned_count += 1
                for pl_key in inferred:
                    learned.setdefault(pl_key, [])
                    if anorm not in {_norm(x) for x in learned[pl_key]}:
                        learned[pl_key].append(anorm)
                    # Rescatar retroactivamente TODAS sus canciones (incluida la #1)
                    for saved_tid in entry["track_ids"]:
                        playlist_buckets.setdefault(pl_key, []).append(f"spotify:track:{saved_tid}")
                log.info(
                    "Auto-aprendido artista '%s' (%d rolas) -> %s",
                    entry.get("display_name", anorm),
                    len(entry["track_ids"]),
                    inferred,
                )

    _save_json(GENRES_CACHE_FILE, genres_cache)
    _save_json(ARTIST_TRACKER_FILE, tracker)
    _save_json(LEARNED_ARTISTS_FILE, learned)

    for pl_key, uris in playlist_buckets.items():
        if not uris:
            continue
        pl_id = await _get_or_create_playlist(playlist_rules, pl_key)
        if pl_id:
            await _add_tracks_to_playlist(pl_id, uris)

    for tid in evaluated_ids:
        mark_track_processed(tid, "liked_sorter")

    log.info(
        "liked_sorter finalizado (artistas nuevos auto-aprendidos: %d). Buckets: %s",
        newly_learned_count,
        {k: len(set(v)) for k, v in playlist_buckets.items()},
    )


def register_jobs() -> None:
    add_interval_job(process_liked_tracks, minutes=360, id="liked_sorter")
    log.info("Job 'liked_sorter' registrado (cada 6h)")