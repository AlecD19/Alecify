"""Capa de acceso a datos: MySQL (historial) + SQLite (caché local)."""
from __future__ import annotations

import logging
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Dict, Generator, List, Optional, Set, Tuple

from sqlalchemy import (
    Column,
    DateTime,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    text,
)
from sqlalchemy.orm import Session, declarative_base, sessionmaker

from alecify.config import get_settings

log = logging.getLogger(__name__)
settings = get_settings()
Base = declarative_base()

# -------------------------------------------------
# Modelos MySQL (SQLAlchemy)
# -------------------------------------------------
class PlayHistory(Base):
    __tablename__ = "play_history"
    __table_args__ = (
        UniqueConstraint("played_at", "track_id", name="uq_played_track"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    track_id = Column(String(22), nullable=False, index=True)
    track_name = Column(String(500), nullable=False)
    artist_name = Column(String(500), nullable=False)
    album_name = Column(String(500), nullable=False)
    duration_ms = Column(Integer, nullable=False)
    played_at = Column(DateTime, nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


# -------------------------------------------------
# Engine / Session factories
# -------------------------------------------------
mysql_engine = create_engine(
    settings.mysql_dsn,
    pool_pre_ping=True,
    pool_recycle=3600,
    future=True,
)
MySQLSession = sessionmaker(bind=mysql_engine, future=True, expire_on_commit=False)

# SQLite local (archivo único)
sqlite_conn: Optional[sqlite3.Connection] = None


def get_sqlite() -> sqlite3.Connection:
    global sqlite_conn
    if sqlite_conn is None:
        sqlite_conn = sqlite3.connect(str(settings.sqlite_path), check_same_thread=False)
        sqlite_conn.execute("PRAGMA journal_mode=WAL;")
        _init_sqlite_schema(sqlite_conn)
    return sqlite_conn


def _init_sqlite_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS processed_tracks (
            track_id TEXT PRIMARY KEY,
            module TEXT NOT NULL,
            processed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS playlist_snapshots (
            playlist_name TEXT PRIMARY KEY,
            track_signatures TEXT NOT NULL,  -- JSON array of "artist||track"
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_processed_module ON processed_tracks(module);
        """
    )
    conn.commit()


# -------------------------------------------------
# Helpers MySQL
# -------------------------------------------------
@contextmanager
def mysql_session() -> Generator[Session, None, None]:
    session = MySQLSession()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def init_mysql() -> None:
    Base.metadata.create_all(mysql_engine)
    log.info("MySQL schema verificado/creado")


def upsert_play_history(items: List[Dict[str, Any]]) -> int:
    """Inserta reproducciones nuevas. Devuelve filas insertadas."""
    if not items:
        return 0
    inserted = 0
    with mysql_session() as s:
        for it in items:
            try:
                s.execute(
                    text(
                        """
                        INSERT IGNORE INTO play_history
                        (track_id, track_name, artist_name, album_name, duration_ms, played_at)
                        VALUES (:tid, :tn, :an, :alb, :dur, :pat)
                        """
                    ),
                    {
                        "tid": it["track_id"],
                        "tn": it["track_name"],
                        "an": it["artist_name"],
                        "alb": it["album_name"],
                        "dur": it["duration_ms"],
                        "pat": it["played_at"],
                    },
                )
                if s.execute(
                    text("SELECT ROW_COUNT()")
                ).scalar():
                    inserted += 1
            except Exception as e:
                log.warning("Error insertando play_history %s: %s", it.get("track_id"), e)
    return inserted


def get_last_played(limit: int = 1) -> List[Dict[str, Any]]:
    with mysql_session() as s:
        rows = s.execute(
            text(
                "SELECT track_id, track_name, artist_name, album_name, duration_ms, played_at "
                "FROM play_history ORDER BY played_at DESC LIMIT :lim"
            ),
            {"lim": limit},
        ).mappings().all()
    return [dict(r) for r in rows]


# -------------------------------------------------
# Helpers SQLite (caché local)
# -------------------------------------------------
def is_track_processed(track_id: str, module: str) -> bool:
    conn = get_sqlite()
    cur = conn.execute(
        "SELECT 1 FROM processed_tracks WHERE track_id=? AND module=?", (track_id, module)
    )
    return cur.fetchone() is not None


def mark_track_processed(track_id: str, module: str) -> None:
    conn = get_sqlite()
    conn.execute(
        "INSERT OR IGNORE INTO processed_tracks (track_id, module) VALUES (?, ?)",
        (track_id, module),
    )
    conn.commit()


def get_processed_set(module: str) -> Set[str]:
    conn = get_sqlite()
    cur = conn.execute("SELECT track_id FROM processed_tracks WHERE module=?", (module,))
    return {row[0] for row in cur.fetchall()}


def load_playlist_snapshot(playlist_name: str) -> List[str]:
    conn = get_sqlite()
    cur = conn.execute(
        "SELECT track_signatures FROM playlist_snapshots WHERE playlist_name=?",
        (playlist_name,),
    )
    row = cur.fetchone()
    if row:
        import json
        return json.loads(row[0])
    return []


def save_playlist_snapshot(playlist_name: str, signatures: List[str]) -> None:
    import json
    conn = get_sqlite()
    conn.execute(
        """
        INSERT INTO playlist_snapshots (playlist_name, track_signatures, updated_at)
        VALUES (?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(playlist_name) DO UPDATE SET
            track_signatures=excluded.track_signatures,
            updated_at=CURRENT_TIMESTAMP
        """,
        (playlist_name, json.dumps(signatures)),
    )
    conn.commit()