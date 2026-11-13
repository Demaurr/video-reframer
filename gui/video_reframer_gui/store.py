"""Small SQLite store for desktop app state.

Keeps UI preferences, recently opened videos and an export history in one
local database. It uses only the standard library and is safe to share between
threads (a lock serialises access to a single connection).
"""

import os
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

SCHEMA_VERSION = 1
_RECENT_LIMIT = 15
_HISTORY_LIMIT = 500


def data_directory() -> Path:
    override = os.environ.get("VIDEO_REFRAMER_DATA_HOME")
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        if base:
            return Path(base) / "video-reframer"
    xdg = os.environ.get("XDG_DATA_HOME")
    base_path = Path(xdg).expanduser() if xdg else Path.home() / ".local" / "share"
    return base_path / "video-reframer"


@dataclass(frozen=True)
class ExportRecord:
    id: int
    created_at: float
    input_path: str
    output_path: str
    status: str
    detail: str
    duration_seconds: float


class Store:
    def __init__(self, path: str | Path | None = None) -> None:
        if path is None:
            directory = data_directory()
            directory.mkdir(parents=True, exist_ok=True)
            path = directory / "video-reframer.db"
        self.path = str(path)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA foreign_keys=ON")
            self._migrate()

    def _migrate(self) -> None:
        version = self._db.execute("PRAGMA user_version").fetchone()[0]
        if version < 1:
            self._db.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS recent_files (
                    path TEXT PRIMARY KEY,
                    opened_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS exports (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at REAL NOT NULL,
                    input_path TEXT NOT NULL,
                    output_path TEXT NOT NULL,
                    status TEXT NOT NULL,
                    detail TEXT NOT NULL DEFAULT '',
                    duration_seconds REAL NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS exports_created
                    ON exports (created_at DESC);
                """
            )
        if version < SCHEMA_VERSION:
            self._db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # -- settings -----------------------------------------------------------
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        with self._lock:
            row = self._db.execute(
                "SELECT value FROM settings WHERE key = ?", (key,)
            ).fetchone()
        return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    # -- recent files -------------------------------------------------------
    def add_recent_file(self, path: str | Path) -> None:
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO recent_files (path, opened_at) VALUES (?, ?) "
                "ON CONFLICT(path) DO UPDATE SET opened_at = excluded.opened_at",
                (str(path), time.time()),
            )
            self._db.execute(
                "DELETE FROM recent_files WHERE path NOT IN ("
                "SELECT path FROM recent_files ORDER BY opened_at DESC LIMIT ?)",
                (_RECENT_LIMIT,),
            )

    def recent_files(self, limit: int = _RECENT_LIMIT) -> list[str]:
        with self._lock:
            rows = self._db.execute(
                "SELECT path FROM recent_files ORDER BY opened_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [row["path"] for row in rows]

    def remove_recent_file(self, path: str | Path) -> None:
        with self._lock, self._db:
            self._db.execute("DELETE FROM recent_files WHERE path = ?", (str(path),))

    def clear_recent_files(self) -> None:
        with self._lock, self._db:
            self._db.execute("DELETE FROM recent_files")

    # -- export history -----------------------------------------------------
    def record_export(
        self,
        input_path: str | Path,
        output_path: str | Path,
        status: str,
        detail: str = "",
        duration_seconds: float = 0.0,
    ) -> int:
        with self._lock, self._db:
            cursor = self._db.execute(
                "INSERT INTO exports (created_at, input_path, output_path, status, "
                "detail, duration_seconds) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    time.time(),
                    str(input_path),
                    str(output_path),
                    status,
                    detail,
                    duration_seconds,
                ),
            )
            self._db.execute(
                "DELETE FROM exports WHERE id NOT IN ("
                "SELECT id FROM exports ORDER BY id DESC LIMIT ?)",
                (_HISTORY_LIMIT,),
            )
            return int(cursor.lastrowid)

    def export_history(self, limit: int = 100) -> list[ExportRecord]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM exports ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [
            ExportRecord(
                id=row["id"],
                created_at=row["created_at"],
                input_path=row["input_path"],
                output_path=row["output_path"],
                status=row["status"],
                detail=row["detail"],
                duration_seconds=row["duration_seconds"],
            )
            for row in rows
        ]

    def clear_export_history(self) -> None:
        with self._lock, self._db:
            self._db.execute("DELETE FROM exports")
