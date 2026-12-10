"""Envío simple de embeds a Discord webhook."""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import httpx

log = logging.getLogger(__name__)


class DiscordWebhook:
    def __init__(self, url: Optional[str]) -> None:
        self.url = url
        self._client = httpx.AsyncClient(timeout=10.0)

    async def send_release_radar(
        self,
        releases: List[Dict[str, Any]],
        playlist_url: str,
    ) -> None:
        if not self.url or not releases:
            return

        embeds = []
        for r in releases[:10]:  # Discord límite 10 embeds
            embeds.append(
                {
                    "title": r["name"],
                    "url": r["spotify_url"],
                    "description": f"**{r['artist_name']}** · {r['release_type'].capitalize()}",
                    "thumbnail": {"url": r["image_url"]} if r.get("image_url") else None,
                    "fields": [
                        {"name": "Fecha", "value": r["release_date"], "inline": True},
                        {"name": "Total tracks", "value": str(r["total_tracks"]), "inline": True},
                    ],
                    "color": 0x1DB954,  # Spotify green
                }
            )

        payload = {
            "username": "Alecify Radar",
            "avatar_url": "https://i.imgur.com/SpotifyLogo.png",
            "content": f"🎵 **Viernes Radar Alec** actualizado — {len(releases)} estrenos\n[Ver playlist]({playlist_url})",
            "embeds": embeds,
        }

        try:
            resp = await self._client.post(self.url, json=payload)
            resp.raise_for_status()
            log.info("Discord webhook enviado (%d embeds)", len(embeds))
        except Exception as e:
            log.error("Error enviando webhook Discord: %s", e)

    async def close(self) -> None:
        await self._client.aclose()