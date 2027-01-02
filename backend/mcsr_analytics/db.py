"""SQLite incremental cache database schema and helpers."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path

SCHEMA_VERSION = "4"

_INIT_LOCK = threading.Lock()
_INITIALIZED_DB_KEYS: set[tuple[Path, int, int]] = set()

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
    on_disk     INTEGER NOT NULL DEFAULT 1,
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
    on_disk     INTEGER NOT NULL DEFAULT 1,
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
    rods_collected INTEGER,
    on_disk        INTEGER NOT NULL DEFAULT 1
);

CREATE INDEX IF NOT EXISTS idx_global_records_lookup
    ON global_records (valid, world_prefix, world_num);

CREATE TABLE IF NOT EXISTS save_runs (
    category_id    TEXT NOT NULL,
    world_num      INTEGER NOT NULL,
    world_name     TEXT NOT NULL,
    mc_version     TEXT,
    is_hardcore    INTEGER NOT NULL DEFAULT 0,
    run_type       TEXT,
    date_ms        INTEGER NOT NULL DEFAULT 0,
    date           TEXT NOT NULL,
    date_only      TEXT NOT NULL,
    is_completed   INTEGER NOT NULL DEFAULT 0,
    duration_sec   REAL NOT NULL,
    furthest       TEXT NOT NULL,
    splits_json    TEXT NOT NULL,
    deaths         INTEGER NOT NULL DEFAULT 0,
    rods_collected INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (category_id, world_num)
);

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
    "save_runs",
    "category_daily_activity",
    "category_pbs",
    "category_runs",
    "target_splits_cache",
)


def connect_db(db_path: Path | str, *, set_wal: bool = False) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 30000;")
    if set_wal:
        conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def _db_file_key(path: Path) -> tuple[Path, int, int] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return (path.resolve(), st.st_ino, st.st_ctime_ns)


def _ensure_column(
    conn: sqlite3.Connection, table: str, column: str, ddl: str
) -> None:
    cols = {
        str(r["name"])
        for r in conn.execute(f"PRAGMA table_info({table})").fetchall()
    }
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def init_db(db_path: Path | str, *, force: bool = False) -> Path:
    """Create database file and schema idempotently (with v1 -> v4 migrations).

    Once initialized in this process for a given database file, subsequent calls
    return immediately without acquiring a SQLite write lock so concurrent read
    endpoints never block behind background sync.
    """
    path = Path(db_path)
    if not force:
        key = _db_file_key(path)
        if key is not None and key in _INITIALIZED_DB_KEYS:
            return path

    with _INIT_LOCK:
        if not force:
            key = _db_file_key(path)
            if key is not None and key in _INITIALIZED_DB_KEYS:
                return path

        with get_connection(path, set_wal=True) as conn:
            conn.executescript(SCHEMA_SQL)
            _ensure_column(conn, "log_files", "file_date", "TEXT")
            _ensure_column(conn, "log_files", "active_sec", "INTEGER NOT NULL DEFAULT 0")
            _ensure_column(conn, "log_files", "on_disk", "INTEGER NOT NULL DEFAULT 1")
            _ensure_column(conn, "hermes_files", "on_disk", "INTEGER NOT NULL DEFAULT 1")
            _ensure_column(conn, "global_records", "on_disk", "INTEGER NOT NULL DEFAULT 1")
            _ensure_column(
                conn,
                "category_daily_activity",
                "estimated",
                "INTEGER NOT NULL DEFAULT 0",
            )
            conn.execute(
                "INSERT INTO schema_meta (key, value) VALUES ('schema_version', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (SCHEMA_VERSION,),
            )

        new_key = _db_file_key(path)
        if new_key is not None:
            _INITIALIZED_DB_KEYS.add(new_key)
    return path


@contextmanager
def get_connection(
    db_path: Path | str, *, readonly: bool = False, set_wal: bool = False
) -> Iterator[sqlite3.Connection]:
    conn = connect_db(db_path, set_wal=set_wal)
    try:
        yield conn
        if not readonly:
            conn.commit()
    except Exception:
        if not readonly:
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


def migrate_category_id(
    conn: sqlite3.Connection, old_category_id: str, new_category_id: str
) -> None:
    """Rename category_id across all category-scoped tables without losing archived data."""
    if old_category_id == new_category_id:
        return
    for table in CATEGORY_SCOPED_TABLES:
        conn.execute(
            f"UPDATE {table} SET category_id = ? WHERE category_id = ?",
            (new_category_id, old_category_id),
        )


def backup_db_daily(db_path: Path | str, max_backups: int = 5) -> Path | None:
    """Create at most one daily SQLite snapshot under <db_dir>/backups/ via Online Backup API.

    Returns the newly created backup path, or None if today's backup already exists
    or the database is not yet populated.
    """
    src = Path(db_path)
    if not src.is_file():
        return None
    try:
        if src.stat().st_size < 4096:
            return None
    except OSError:
        return None

    backups_dir = src.parent / "backups"
    today_tag = date.today().isoformat()
    target = backups_dir / f"{src.stem}-{today_tag}{src.suffix}"
    if target.is_file():
        return None

    backups_dir.mkdir(parents=True, exist_ok=True)
    tmp_target = target.with_suffix(target.suffix + ".tmp")
    src_conn: sqlite3.Connection | None = None
    dst_conn: sqlite3.Connection | None = None
    try:
        src_conn = sqlite3.connect(str(src))
        dst_conn = sqlite3.connect(str(tmp_target))
        src_conn.backup(dst_conn)
        dst_conn.close()
        dst_conn = None
        src_conn.close()
        src_conn = None
        tmp_target.replace(target)
    except (OSError, sqlite3.Error):
        if dst_conn is not None:
            dst_conn.close()
        if src_conn is not None:
            src_conn.close()
        tmp_target.unlink(missing_ok=True)
        return None

    # Rotate old backups beyond max_backups
    pattern = f"{src.stem}-*{src.suffix}"
    existing = sorted(
        (p for p in backups_dir.glob(pattern) if p.is_file()),
        key=lambda p: p.name,
    )
    if max_backups > 0 and len(existing) > max_backups:
        for old in existing[: len(existing) - max_backups]:
            old.unlink(missing_ok=True)

    return target
