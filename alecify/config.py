"""Configuración centralizada con Pydantic Settings."""
from __future__ import annotations

import json
from pathlib import Path
from functools import lru_cache
from typing import Any, Dict, List, Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Spotify
    spotify_client_id: str
    spotify_client_secret: str
    spotify_redirect_uri: str = "http://localhost:8888/callback"
    spotify_scopes: str = (
        "user-read-recently-played user-read-currently-playing "
        "user-top-read user-library-read playlist-read-private playlist-modify-private"
    )

    # MySQL
    mysql_host: str
    mysql_port: int = 3306
    mysql_user: str
    mysql_password: str
    mysql_database: str

    # Discord
    discord_webhook_url: Optional[str] = None

    # App
    app_host: str = "0.0.0.0"
    app_port: int = 8090
    tz: str = "America/Mexico_City"
    log_level: str = "INFO"

    # Rutas internas
    data_dir: Path = Path("/app/data")
    cache_path: Optional[Path] = Field(default=None, exclude=True)
    sqlite_path: Optional[Path] = Field(default=None, exclude=True)
    rules_path: Path = Path("/app/rules.json")

    def __init__(self, **kwargs: Any):
        super().__init__(**kwargs)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.cache_path = self.data_dir / ".spotify_cache"
        self.sqlite_path = self.data_dir / "alecify_local.db"

    @property
    def mysql_dsn(self) -> str:
        return (
            f"mysql+pymysql://{self.mysql_user}:{self.mysql_password}"
            f"@{self.mysql_host}:{self.mysql_port}/{self.mysql_database}"
            "?charset=utf8mb4"
        )

    def load_rules(self) -> Dict[str, Any]:
        with self.rules_path.open(encoding="utf-8") as f:
            return json.load(f)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]