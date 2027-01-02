"""SQLite incremental cache database schema and helpers."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

SCHEMA_VERSION = "3"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS schema_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS category_sync_state (
    category_id        TEXT PRIMARY KEY,
    last_synced_at     TEXT,
    total_worlds       INTEGER NOT NULL DEFAULT 0,
    max_log_wid        INTEGER NOT NULL DEFAULT 0,
    atum_attempts      INTEGER NOT NULL DEFAULT 0,
    log_files_count    INTEGER NOT NULL DEFAULT 0,
    hermes_files_count INTEGER NOT NULL DEFAULT 0,
    pb_count           INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS log_files (
    category_id TEXT NOT NULL,
    filename    TEXT NOT NULL,
    mtime       INTEGER NOT NULL,
    size        INTEGER NOT NULL,
    parsed_at   TEXT NOT NULL,
    file_date   TEXT,
    active_sec  INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (category_id, filename)
);

CREATE TABLE IF NOT EXISTS log_world_events (
    category_id  TEXT NOT NULL,
    filename     TEXT NOT NULL,
    world_num    INTEGER NOT NULL,
    created_date TEXT,
    played_date  TEXT,
    joined       INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (category_id, filename, world_num)
);

CREATE INDEX IF NOT EXISTS idx_log_world_events_cat_wid
    ON log_world_events (category_id, world_num);

CREATE TABLE IF NOT EXISTS log_file_sessions (
    category_id TEXT NOT NULL,
    filename    TEXT NOT NULL,
    event_date  TEXT NOT NULL,
    PRIMARY KEY (category_id, filename, event_date)
);

CREATE TABLE IF NOT EXISTS log_runs (
    category_id    TEXT NOT NULL,
    filename       TEXT NOT NULL,
    world_num      INTEGER NOT NULL,
    run_date       TEXT,
    join_ts        INTEGER,
    last_ts        INTEGER,
    splits_json    TEXT NOT NULL,
    last_death_msg TEXT,
    last_death_rel REAL,
    died_in_end    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (category_id, filename, world_num)
);

CREATE INDEX IF NOT EXISTS idx_log_runs_cat_wid
    ON log_runs (category_id, world_num);

CREATE TABLE IF NOT EXISTS hermes_files (
    category_id TEXT NOT NULL,
    filename    TEXT NOT NULL,
    mtime       INTEGER NOT NULL,
    size        INTEGER NOT NULL,
    PRIMARY KEY (category_id, filename)
);

CREATE TABLE IF NOT EXISTS hermes_world_events (
    category_id TEXT NOT NULL,
    filename    TEXT NOT NULL,
    world_num   INTEGER NOT NULL,
    event_date  TEXT NOT NULL,
    entered     INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (category_id, filename, world_num)
);

CREATE INDEX IF NOT EXISTS idx_hermes_world_events_cat_wid
    ON hermes_world_events (category_id, world_num);

CREATE TABLE IF NOT EXISTS global_records (
    filename       TEXT PRIMARY KEY,
    mtime          INTEGER NOT NULL,
    size           INTEGER NOT NULL,
    valid          INTEGER NOT NULL DEFAULT 0,
    world_name     TEXT,
    world_prefix   TEXT,
    world_num      INTEGER,
    mc_version     TEXT,
    is_hardcore    INTEGER,
    run_type       TEXT,
    date_ms        INTEGER,
    date_only      TEXT,
    is_completed   INTEGER,
    duration_sec   REAL,
    furthest       TEXT,
    splits_json    TEXT,
    deaths         INTEGER,
    rods_collected INTEGER
);

CREATE INDEX IF NOT EXISTS idx_global_records_lookup
    ON global_records (valid, world_prefix, world_num);

CREATE TABLE IF NOT EXISTS category_daily_activity (
    category_id  TEXT NOT NULL,
    date         TEXT NOT NULL,
    weekday      INTEGER NOT NULL,
    resets       INTEGER NOT NULL,
    complemented INTEGER NOT NULL,
    estimated    INTEGER NOT NULL DEFAULT 0,
    played       INTEGER NOT NULL,
    sessions     INTEGER NOT NULL,
    min_num      INTEGER,
    max_num      INTEGER,
    cumulative   INTEGER NOT NULL,
    PRIMARY KEY (category_id, date)
);

CREATE TABLE IF NOT EXISTS category_pbs (
    category_id TEXT NOT NULL,
    dir_name    TEXT NOT NULL,
    date        TEXT NOT NULL,
    time_str    TEXT NOT NULL,
    time_label  TEXT NOT NULL,
    time_sec    INTEGER NOT NULL,
    world_num   INTEGER,
    PRIMARY KEY (category_id, dir_name)
);

CREATE TABLE IF NOT EXISTS category_runs (
    category_id    TEXT NOT NULL,
    world_num      INTEGER NOT NULL,
    world_name     TEXT NOT NULL,
    date           TEXT NOT NULL,
    date_only      TEXT NOT NULL,
    epoch_ms       INTEGER NOT NULL,
    duration_sec   REAL NOT NULL,
    splits_json    TEXT NOT NULL,
    furthest       TEXT NOT NULL,
    status         TEXT NOT NULL,
    outcome_short  TEXT NOT NULL,
    death_msg      TEXT,
    deaths         INTEGER NOT NULL DEFAULT 0,
    rods_collected INTEGER NOT NULL DEFAULT 0,
    is_pb          INTEGER NOT NULL DEFAULT 0,
    source         TEXT NOT NULL,
    PRIMARY KEY (category_id, world_num)
);

CREATE INDEX IF NOT EXISTS idx_category_runs_cat_furthest
    ON category_runs (category_id, furthest);

CREATE TABLE IF NOT EXISTS target_splits_cache (
    category_id TEXT NOT NULL,
    cache_key   TEXT NOT NULL,
    synced_at   TEXT,
    result_json TEXT NOT NULL,
    PRIMARY KEY (category_id, cache_key)
);
"""

CATEGORY_SCOPED_TABLES = (
    "category_sync_state",
    "log_files",
    "log_world_events",
    "log_file_sessions",
    "log_runs",
    "hermes_files",
    "hermes_world_events",
    "category_daily_activity",
    "category_pbs",
    "category_runs",
    "target_splits_cache",
)


def connect_db(db_path: Path | str) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn


def init_db(db_path: Path | str) -> Path:
    """Create database file and schema idempotently (with v1 -> v3 migrations)."""
    path = Path(db_path)
    with get_connection(path) as conn:
        conn.executescript(SCHEMA_SQL)
        cols = {
            str(r["name"])
            for r in conn.execute("PRAGMA table_info(log_files)").fetchall()
        }
        if "file_date" not in cols:
            conn.execute("ALTER TABLE log_files ADD COLUMN file_date TEXT")
        if "active_sec" not in cols:
            conn.execute(
                "ALTER TABLE log_files ADD COLUMN active_sec INTEGER NOT NULL DEFAULT 0"
            )
        act_cols = {
            str(r["name"])
            for r in conn.execute(
                "PRAGMA table_info(category_daily_activity)"
            ).fetchall()
        }
        if "estimated" not in act_cols:
            conn.execute(
                "ALTER TABLE category_daily_activity "
                "ADD COLUMN estimated INTEGER NOT NULL DEFAULT 0"
            )
        conn.execute(
            "INSERT INTO schema_meta (key, value) VALUES ('schema_version', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (SCHEMA_VERSION,),
        )
    return path


@contextmanager
def get_connection(db_path: Path | str) -> Iterator[sqlite3.Connection]:
    conn = connect_db(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_schema_version(db_path: Path | str) -> str | None:
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT value FROM schema_meta WHERE key = 'schema_version'"
        ).fetchone()
        return str(row["value"]) if row else None


def list_tables(db_path: Path | str) -> list[str]:
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
            "ORDER BY name"
        ).fetchall()
        return [str(r["name"]) for r in rows]


def purge_category_data(conn: sqlite3.Connection, category_id: str) -> None:
    """Remove all cached rows belonging to a deleted category."""
    for table in CATEGORY_SCOPED_TABLES:
        conn.execute(f"DELETE FROM {table} WHERE category_id = ?", (category_id,))
