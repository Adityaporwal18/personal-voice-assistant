"""The local SQLite database.

One file, "assistant.db", inside the data folder. Columns that hold private
text are encrypted before they are written (see crypto.Cipher).
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

from .crypto import Cipher

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS secrets (
    key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS turns (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, role TEXT NOT NULL,
    text TEXT NOT NULL, provider TEXT, device TEXT);
CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, text TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS action_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, action TEXT NOT NULL,
    args TEXT, status TEXT NOT NULL, detail TEXT, provider TEXT, device TEXT);
CREATE TABLE IF NOT EXISTS schedule (
    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, due REAL NOT NULL,
    text TEXT NOT NULL, status TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS todos (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, text TEXT NOT NULL,
    done INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS wake_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, heard TEXT NOT NULL,
    score REAL NOT NULL, decision TEXT NOT NULL, checked TEXT, outcome TEXT);
CREATE TABLE IF NOT EXISTS corrections (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, heard TEXT NOT NULL,
    meant TEXT NOT NULL, kind TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS routines (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, steps TEXT NOT NULL,
    created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS intruders (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, kind TEXT NOT NULL, device TEXT,
    score REAL, has_photo INTEGER NOT NULL DEFAULT 0, has_audio INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS devices (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, token_hash TEXT NOT NULL,
    created REAL NOT NULL, last_seen REAL, revoked INTEGER NOT NULL DEFAULT 0);
"""


class Database:
    """A thin, thread-safe wrapper around one SQLite connection."""

    def __init__(self, path: Path, cipher: Cipher):
        self.path = path
        self.cipher = cipher
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            # Columns added after version 1 (older databases do not have them).
            columns = {row[1] for row in self._conn.execute("PRAGMA table_info(turns)")}
            if "meta" not in columns:
                self._conn.execute("ALTER TABLE turns ADD COLUMN meta TEXT")
            self._conn.commit()

    def execute(self, sql: str, params: tuple = ()) -> int:
        """Run a write. Returns the id of the new row, if any."""
        with self._lock:
            cur = self._conn.execute(sql, params)
            self._conn.commit()
            return cur.lastrowid or 0

    def query(self, sql: str, params: tuple = ()) -> list[dict]:
        """Run a read. Returns rows as dictionaries."""
        with self._lock:
            return [dict(row) for row in self._conn.execute(sql, params).fetchall()]

    # Small helpers for the encrypted "secrets" table.
    def put_secret(self, key: str, value: str) -> None:
        self.execute(
            "INSERT INTO secrets (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, self.cipher.enc(value)),
        )

    def get_secret(self, key: str) -> str | None:
        rows = self.query("SELECT value FROM secrets WHERE key = ?", (key,))
        return self.cipher.dec(rows[0]["value"]) if rows else None

    def delete_secret(self, key: str) -> None:
        self.execute("DELETE FROM secrets WHERE key = ?", (key,))

    def close(self) -> None:
        with self._lock:
            self._conn.close()
