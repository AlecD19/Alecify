#!/usr/bin/env python3
"""
Genera el archivo `.spotify_cache` (OAuth token) **una sola vez en tu máquina local**.
Ejecútalo, autoriza en el navegador, y copia el archivo `data/.spotify_cache` resultante
al servidor en `~/alecify/data/.spotify_cache` (montado como volumen en Docker).
"""
import os
import sys
from pathlib import Path

# Asegurar que encuentra config
sys.path.insert(0, str(Path(__file__).parent.parent))

from alecify.config import get_settings
from spotipy.oauth2 import SpotifyOAuth

def main() -> None:
    settings = get_settings()
    print(f"Usando Client ID: {settings.spotify_client_id[:8]}...")
    print(f"Redirect URI: {settings.spotify_redirect_uri}")
    print(f"Scopes: {settings.spotify_scopes}")
    print()

    auth = SpotifyOAuth(
        client_id=settings.spotify_client_id,
        client_secret=settings.spotify_client_secret,
        redirect_uri=settings.spotify_redirect_uri,
        scope=settings.spotify_scopes,
        cache_path=str(settings.cache_path),
        open_browser=True,
    )

    # Fuerza flujo de autorización
    token = auth.get_access_token(as_dict=False)
    print(f"\n✅ Token obtenido y guardado en: {settings.cache_path}")
    print("Copia la carpeta `data/` completa a tu servidor AlecDev:")

if __name__ == "__main__":
    main()