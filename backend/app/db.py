"""SQLite connection and schema helpers."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path


def database_path() -> Path:
    path = Path(os.getenv("DATABASE_PATH", "var/cairn.db"))
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def connect() -> sqlite3.Connection:
    connection = sqlite3.connect(database_path(), timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    initialize(connection)
    return connection


def initialize(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sessions (
            token_hash TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS trips (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            request_json TEXT NOT NULL,
            draft_json TEXT NOT NULL,
            checks_json TEXT NOT NULL,
            cost_json TEXT NOT NULL,
            trace_json TEXT NOT NULL DEFAULT '[]',
            demo INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL,
            approved_at TEXT
        );
        CREATE TABLE IF NOT EXISTS user_daily_calls (
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            call_date TEXT NOT NULL,
            call_count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (user_id, call_date)
        );
        CREATE TABLE IF NOT EXISTS user_daily_parse_calls (
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            call_date TEXT NOT NULL,
            call_count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (user_id, call_date)
        );
        CREATE TABLE IF NOT EXISTS user_daily_ask_calls (
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            call_date TEXT NOT NULL,
            call_count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (user_id, call_date)
        );
        CREATE TABLE IF NOT EXISTS user_daily_multi_runs (
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            call_date TEXT NOT NULL,
            call_count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (user_id, call_date)
        );
        """
    )
    connection.commit()
