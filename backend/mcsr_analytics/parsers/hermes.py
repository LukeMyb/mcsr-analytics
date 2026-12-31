"""Incremental parser for Hermes world_logs/*.log files."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime

from mcsr_analytics.config import CategoryConfig


def sync_category_hermes(
    conn: sqlite3.Connection,
    category: CategoryConfig,
    full_rescan: bool = False,
) -> dict[str, int]:
    """Incrementally scan hermes/world_logs/*.log for missing-world complementation."""
    hermes_dir = category.hermes_dir
    cat_id = category.id

    if full_rescan:
        conn.execute("DELETE FROM hermes_files WHERE category_id = ?", (cat_id,))
        conn.execute("DELETE FROM hermes_world_events WHERE category_id = ?", (cat_id,))

    if not hermes_dir.is_dir():
        return {"total_files": 0, "parsed_files": 0, "skipped_files": 0, "error_files": 0}

    cached_rows = conn.execute(
        "SELECT filename, mtime, size FROM hermes_files WHERE category_id = ?",
        (cat_id,),
    ).fetchall()
    cached_sig = {str(r["filename"]): (int(r["mtime"]), int(r["size"])) for r in cached_rows}

    disk_files = sorted(p for p in hermes_dir.glob("*.log") if p.is_file())
    disk_names = {p.name for p in disk_files}

    for deleted in set(cached_sig.keys()) - disk_names:
        conn.execute(
            "DELETE FROM hermes_files WHERE category_id = ? AND filename = ?",
            (cat_id, deleted),
        )
        conn.execute(
            "DELETE FROM hermes_world_events WHERE category_id = ? AND filename = ?",
            (cat_id, deleted),
        )

    re_world = re.compile(re.escape(category.world_prefix) + r" #(\d+)$")
    parsed_count = 0
    skipped_count = 0
    error_count = 0

    for hf in disk_files:
        try:
            st = hf.stat()
        except OSError:
            error_count += 1
            continue
        sig = (int(st.st_mtime), st.st_size)
        if cached_sig.get(hf.name) == sig:
            skipped_count += 1
            continue

        events: dict[int, tuple[str, int]] = {}
        try:
            with hf.open("rt", encoding="utf-8", errors="replace") as f:
                for raw in f:
                    raw = raw.strip()
                    if not raw or category.world_prefix not in raw:
                        continue
                    try:
                        obj = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    ev_type = obj.get("type")
                    if ev_type not in ("seedqueue_create", "entering"):
                        continue
                    wpath = (obj.get("world") or {}).get("path", "")
                    mh = re_world.search(wpath)
                    if not mh:
                        continue
                    wnum = int(mh.group(1))
                    ts_ms = obj.get("time")
                    if not ts_ms:
                        continue
                    ev_date = datetime.fromtimestamp(ts_ms / 1000.0).date().isoformat()
                    prev = events.get(wnum)
                    entered = 1 if (ev_type == "entering" or (prev and prev[1] == 1)) else 0
                    chosen_date = prev[0] if prev else ev_date
                    events[wnum] = (chosen_date, entered)
        except OSError:
            error_count += 1
            continue

        parsed_count += 1
        conn.execute(
            "DELETE FROM hermes_world_events WHERE category_id = ? AND filename = ?",
            (cat_id, hf.name),
        )
        if events:
            conn.executemany(
                "INSERT INTO hermes_world_events "
                "(category_id, filename, world_num, event_date, entered) "
                "VALUES (?, ?, ?, ?, ?)",
                [
                    (cat_id, hf.name, wnum, ev_date, entered)
                    for wnum, (ev_date, entered) in events.items()
                ],
            )
        conn.execute(
            "INSERT INTO hermes_files (category_id, filename, mtime, size) "
            "VALUES (?, ?, ?, ?) "
            "ON CONFLICT(category_id, filename) DO UPDATE SET "
            "mtime = excluded.mtime, size = excluded.size",
            (cat_id, hf.name, sig[0], sig[1]),
        )

    return {
        "total_files": len(disk_files),
        "parsed_files": parsed_count,
        "skipped_files": skipped_count,
        "error_files": error_count,
    }
