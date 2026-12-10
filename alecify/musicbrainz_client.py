from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional

import httpx
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential_jitter,
)

log = logging.getLogger(__name__)

BASE_URL = "https://musicbrainz.org/ws/2"
USER_AGENT = "Alecify/1.0 (alecify@example.com)"


class MusicBrainzRateLimit(Exception):
    def __init__(self, retry_after: int):
        self.retry_after = retry_after
        super().__init__(f"MusicBrainz rate limited, retry after {retry_after}s")


def _handle_429(response: httpx.Response) -> None:
    if response.status_code == 429:
        retry_after = int(response.headers.get("Retry-After", "5"))
        raise MusicBrainzRateLimit(retry_after)
    if response.status_code >= 500:
        response.raise_for_status()


class MusicBrainzClient:
    """Cliente asíncrono simple con backoff y pausa 1s entre peticiones."""

    def __init__(self) -> None:
        self._client = httpx.AsyncClient(
            base_url=BASE_URL,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            timeout=20.0,
        )
        self._last_request = 0.0

    async def _throttle(self) -> None:
        elapsed = time.monotonic() - self._last_request
        if elapsed < 1.0:
            await asyncio.sleep(1.0 - elapsed)

    @retry(
        reraise=True,
        stop=stop_after_attempt(3),
        wait=wait_exponential_jitter(initial=2, max=30),
        retry=retry_if_exception_type(MusicBrainzRateLimit),
    )
    async def _get(self, endpoint: str, params: Dict[str, Any]) -> Dict[str, Any]:
        await self._throttle()
        resp = await self._client.get(endpoint, params=params)
        _handle_429(resp)
        self._last_request = time.monotonic()
        return resp.json()

    # -----------------------
    # Consultas usadas
    # -----------------------
    async def get_recording_tags(self, recording_id: str) -> List[str]:
        """Devuelve lista de tags (nombre) para una recording."""
        data = await self._get(
            f"/recording/{recording_id}",
            params={"inc": "tags", "fmt": "json"},
        )
        return [t["name"] for t in data.get("tags", [])]

    async def get_artist_tags(self, artist_id: str) -> List[str]:
        data = await self._get(
            f"/artist/{artist_id}",
            params={"inc": "tags", "fmt": "json"},
        )
        return [t["name"] for t in data.get("tags", [])]

    async def close(self) -> None:
        await self._client.aclose()


# Import tardío para evitar ciclo
import asyncio  # noqa: E402