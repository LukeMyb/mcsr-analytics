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
    """Incrementally archive hermes/world_logs/*.log for missing-world complementation.

    Previously ingested Hermes files are preserved permanently even if removed from disk.
    """
    hermes_dir = category.hermes_dir
    cat_id = category.id

    if not hermes_dir.is_dir():
        conn.execute(
            "UPDATE hermes_files SET on_disk = 0 WHERE category_id = ? AND on_disk = 1",
            (cat_id,),
        )
        total_db = int(
            conn.execute(
                "SELECT COUNT(*) FROM hermes_files WHERE category_id = ?", (cat_id,)
            ).fetchone()[0]
        )
        return {
            "total_files": total_db,
            "disk_files": 0,
            "archived_files": total_db,
            "parsed_files": 0,
            "skipped_files": 0,
            "error_files": 0,
        }

    cached_rows = conn.execute(
        "SELECT filename, mtime, size, on_disk FROM hermes_files WHERE category_id = ?",
        (cat_id,),
    ).fetchall()
    cached_sig = {
        str(r["filename"]): (int(r["mtime"]), int(r["size"]), int(r["on_disk"]))
        for r in cached_rows
    }

    disk_files = sorted(p for p in hermes_dir.glob("*.log") if p.is_file())
    disk_names = {p.name for p in disk_files}

    # Preserve entries for Hermes files removed from disk (mark on_disk = 0 instead of deleting)
    missing_names = [
        fname
        for fname, entry in cached_sig.items()
        if fname not in disk_names and entry[2] == 1
    ]
    if missing_names:
        conn.executemany(
            "UPDATE hermes_files SET on_disk = 0 WHERE category_id = ? AND filename = ?",
            [(cat_id, fname) for fname in missing_names],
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
        cached_entry = cached_sig.get(hf.name)
        if (
            not full_rescan
            and cached_entry is not None
            and cached_entry[0] == sig[0]
            and cached_entry[1] == sig[1]
        ):
            if cached_entry[2] == 0:
                conn.execute(
                    "UPDATE hermes_files SET on_disk = 1 WHERE category_id = ? AND filename = ?",
                    (cat_id, hf.name),
                )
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
            "INSERT INTO hermes_files (category_id, filename, mtime, size, on_disk) "
            "VALUES (?, ?, ?, ?, 1) "
            "ON CONFLICT(category_id, filename) DO UPDATE SET "
            "mtime = excluded.mtime, size = excluded.size, on_disk = 1",
            (cat_id, hf.name, sig[0], sig[1]),
        )

    counts = conn.execute(
        "SELECT COUNT(*) AS total, SUM(CASE WHEN on_disk = 0 THEN 1 ELSE 0 END) AS archived "
        "FROM hermes_files WHERE category_id = ?",
        (cat_id,),
    ).fetchone()
    total_db = int(counts["total"] or 0)
    archived_db = int(counts["archived"] or 0)

    return {
        "total_files": total_db,
        "disk_files": len(disk_files),
        "archived_files": archived_db,
        "parsed_files": parsed_count,
        "skipped_files": skipped_count,
        "error_files": error_count,
    }
