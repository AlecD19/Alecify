"""Cliente Spotify con rate-limit controlado, sin bloqueos silenciosos y refresh automático."""
from __future__ import annotations

import logging
from functools import wraps
from typing import Any, Callable, Dict, List, Optional, TypeVar

import spotipy
from spotipy.oauth2 import SpotifyOAuth
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_fixed,
)

from alecify.config import get_settings

log = logging.getLogger(__name__)
T = TypeVar("T")
settings = get_settings()

# Evita spam de 'Max Retries reached' en consola cuando manejamos el 429 manualmente
logging.getLogger("spotipy.client").setLevel(logging.CRITICAL)


class SpotifyRateLimit(Exception):
    """Excepción 429 con header Retry-After."""

    def __init__(self, retry_after: int):
        self.retry_after = retry_after
        super().__init__(f"Rate limited, retry after {retry_after}s")


def _handle_429(exc: BaseException) -> bool:
    if isinstance(exc, spotipy.exceptions.SpotifyException) and exc.http_status == 429:
        retry_after = int(exc.headers.get("Retry-After", "3")) if exc.headers else 3
        raise SpotifyRateLimit(retry_after) from exc
    return False


def spotify_retry(func: Callable[..., T]) -> Callable[..., T]:
    @wraps(func)
    @retry(
        reraise=True,
        stop=stop_after_attempt(2),
        wait=wait_fixed(2),
        retry=retry_if_exception_type(SpotifyRateLimit),
    )
    def wrapper(*args: Any, **kwargs: Any) -> T:
        try:
            return func(*args, **kwargs)
        except spotipy.exceptions.SpotifyException as e:
            _handle_429(e)
            raise

    return wrapper


class SpotifyClient:
    """Wrapper alrededor de spotipy.Spotify con OAuth persistente y sin sleeps largos."""

    def __init__(self) -> None:
        self._auth = SpotifyOAuth(
            client_id=settings.spotify_client_id,
            client_secret=settings.spotify_client_secret,
            redirect_uri=settings.spotify_redirect_uri,
            scope=settings.spotify_scopes,
            cache_path=str(settings.cache_path),
            open_browser=False,
        )
        self._sp: Optional[spotipy.Spotify] = None

    @property
    def sp(self) -> spotipy.Spotify:
        if self._sp is None:
            self._sp = spotipy.Spotify(
                auth_manager=self._auth,
                requests_timeout=10,
                retries=0,
                status_retries=0,
                backoff_factor=0,
            )
        return self._sp

    @spotify_retry
    def current_user_recently_played(self, limit: int = 50) -> List[Dict[str, Any]]:
        return self.sp.current_user_recently_played(limit=limit)["items"]

    @spotify_retry
    def current_user_playing_track(self) -> Optional[Dict[str, Any]]:
        return self.sp.current_user_playing_track()

    @spotify_retry
    def current_user_saved_tracks(self, limit: int = 50, offset: int = 0) -> List[Dict[str, Any]]:
        return self.sp.current_user_saved_tracks(limit=limit, offset=offset)["items"]

    @spotify_retry
    def current_user_top_artists(
        self, limit: int = 50, time_range: str = "medium_term"
    ) -> List[Dict[str, Any]]:
        return self.sp.current_user_top_artists(limit=limit, time_range=time_range)["items"]

    @spotify_retry
    def current_user_top_tracks(
        self, limit: int = 50, time_range: str = "medium_term"
    ) -> List[Dict[str, Any]]:
        return self.sp.current_user_top_tracks(limit=limit, time_range=time_range)["items"]

    @spotify_retry
    def current_user_playlists(self, limit: int = 50, offset: int = 0) -> Dict[str, Any]:
        return self.sp.current_user_playlists(limit=limit, offset=offset)

    @spotify_retry
    def artist(self, artist_id: str) -> Dict[str, Any]:
        return self.sp.artist(artist_id)

    @spotify_retry
    def album(self, album_id: str) -> Dict[str, Any]:
        return self.sp.album(album_id)

    @spotify_retry
    def search(
        self,
        q: str,
        type: str = "album",
        limit: int = 10,
        market: str = "MX",
    ) -> Dict[str, Any]:
        safe_limit = max(1, min(limit, 10))
        return self.sp.search(q=q, type=type, limit=safe_limit, market=market)

    @spotify_retry
    def playlist(self, playlist_id: str) -> Dict[str, Any]:
        return self.sp.playlist(playlist_id)

    @spotify_retry
    def user_playlist_create(
        self, user: str, name: str, public: bool = False, description: str = ""
    ) -> Dict[str, Any]:
        payload = {
            "name": name,
            "public": public,
            "description": description,
        }
        return self.sp._post("me/playlists", payload=payload)

    @spotify_retry
    def playlist_replace_items(self, playlist_id: str, items: List[str]) -> None:
        try:
            self.sp._put(f"playlists/{playlist_id}/items", payload={"uris": items[:100]})
            if len(items) > 100:
                self.playlist_add_items(playlist_id, items[100:])
        except spotipy.exceptions.SpotifyException as e:
            if e.http_status in (400, 404):
                self.sp.playlist_replace_items(playlist_id, items)
            else:
                raise

    @spotify_retry
    def playlist_add_items(self, playlist_id: str, items: List[str]) -> None:
        for i in range(0, len(items), 100):
            chunk = items[i : i + 100]
            try:
                self.sp._post(f"playlists/{playlist_id}/items", payload={"uris": chunk})
            except spotipy.exceptions.SpotifyException as e:
                if e.http_status in (400, 404):
                    self.sp.playlist_add_items(playlist_id, chunk)
                else:
                    raise

    @spotify_retry
    def playlist_items(
        self,
        playlist_id: str,
        fields: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {"limit": limit, "offset": offset}
        if fields:
            params["fields"] = fields
        try:
            return self.sp._get(f"playlists/{playlist_id}/items", **params)
        except spotipy.exceptions.SpotifyException as e:
            if e.http_status in (400, 404):
                return self.sp.playlist_items(playlist_id, fields=fields, limit=limit, offset=offset)
            raise

    @spotify_retry
    def me(self) -> Dict[str, Any]:
        return self.sp.me()