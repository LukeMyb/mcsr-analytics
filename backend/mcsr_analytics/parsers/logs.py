"""Incremental parser for Minecraft instance logs (*.log.gz and latest.log)."""

from __future__ import annotations

import gzip
import json
import re
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from mcsr_analytics.config import CategoryConfig
from mcsr_analytics.parsers.common import (
    LOG_ADV_MAP,
    build_death_regex,
    diff_sec,
    hms_to_sec,
)

RE_FNAME_DATE = re.compile(r"^(\d{4}-\d{2}-\d{2})-(\d+)\.log\.gz$")
RE_ARCHIVED_LATEST = re.compile(r"^(\d{4}-\d{2}-\d{2})-latest-(\d+)\.log$")
RE_TS = re.compile(r"^\[(\d{2}):(\d{2}):(\d{2})\]")
RE_THREAD_WID = re.compile(r"Server thread #(\d+)/INFO\]:")
RE_JOINED_NUMBERED = re.compile(
    r"^\[(\d{2}):(\d{2}):(\d{2})\] \[Server thread #(\d+)/INFO\]: .+ joined the game"
)
RE_JOINED_PLAIN = re.compile(
    r"^\[(\d{2}):(\d{2}):(\d{2})\] \[Server thread/INFO\]: .+ joined the game"
)
RE_ADV = re.compile(r"has made the advancement \[([^\]]+)\]")


def _read_log_lines(path: Path) -> list[str]:
    if path.suffix == ".gz":
        with gzip.open(path, "rt", encoding="utf-8", errors="replace") as f:
            return f.readlines()
    with path.open("rt", encoding="utf-8", errors="replace") as f:
        return f.readlines()


def _count_rollovers(lines: list[str]) -> int:
    prev_sec: int | None = None
    rollovers = 0
    for line in lines:
        m = RE_TS.match(line)
        if not m:
            continue
        sec = hms_to_sec(m.group(1), m.group(2), m.group(3))
        if prev_sec is not None and sec < prev_sec - 3600:
            rollovers += 1
        prev_sec = sec
    return rollovers


def _sort_key_filename(fname: str) -> tuple[str, int, str]:
    m = RE_FNAME_DATE.match(fname)
    if m:
        return (m.group(1), 0, f"{int(m.group(2)):06d}")
    ma = RE_ARCHIVED_LATEST.match(fname)
    if ma:
        return (ma.group(1), 0, f"999999-{int(ma.group(2)):012d}")
    if fname == "latest.log":
        return ("9999-99-99", 1, fname)
    return ("9999-99-98", 0, fname)


def _parse_single_log_file(
    fpath: Path,
    base_date: date,
    is_latest: bool,
    category: CategoryConfig,
    player_name: str,
) -> tuple[dict[int, dict[str, Any]], set[str], dict[int, dict[str, Any]], int]:
    """Parse one log file into world events, session dates, fallback runs, and active_sec."""
    lines = _read_log_lines(fpath)
    if is_latest:
        cur_date = base_date - timedelta(days=_count_rollovers(lines))
    else:
        cur_date = base_date

    prefix_esc = re.escape(category.world_prefix)
    re_creating = re.compile(
        r'^\[(\d{2}):(\d{2}):(\d{2})\].*Creating "' + prefix_esc + r' #(\d+)"'
    )
    re_world_create = re.compile(
        r'(?:Creating "|Attempting event world load at |ServerLevel\[)'
        + prefix_esc
        + r" #(\d+)"
    )
    re_death = build_death_regex(player_name)
    player_token = f"{player_name.strip()} " if player_name.strip() else ""

    world_events: dict[int, dict[str, Any]] = {}
    session_dates: set[str] = set()
    log_runs: dict[int, dict[str, Any]] = {}

    prev_sec: int | None = None
    active_sec = 0
    last_created_world: int | None = None
    current_wid: int | None = None
    last_active_wid: int | None = None
    joined_ts: dict[int, int] = {}

    def ensure_event(wnum: int) -> dict[str, Any]:
        ev = world_events.get(wnum)
        if ev is None:
            ev = {"created_date": None, "played_date": None, "joined": 0}
            world_events[wnum] = ev
        return ev

    for line in lines:
        mt = RE_TS.match(line)
        ts: int | None = None
        if mt:
            ts = hms_to_sec(mt.group(1), mt.group(2), mt.group(3))
            if prev_sec is not None:
                if ts < prev_sec - 3600:
                    cur_date += timedelta(days=1)
                dt_gap = diff_sec(prev_sec, ts)
                if dt_gap <= 600:
                    active_sec += dt_gap
            prev_sec = ts
        d_iso = cur_date.isoformat()

        # 1. Activity world creation detection
        mc = re_creating.match(line)
        if mc:
            wnum = int(mc.group(4))
            last_created_world = wnum
            if "Server thread #" not in line:
                current_wid = wnum
            ev = ensure_event(wnum)
            if ev["created_date"] is None:
                ev["created_date"] = d_iso
            session_dates.add(d_iso)
            continue

        # 2. Other world load/reference lines (useful for run_reach world ID matching)
        if category.world_prefix in line:
            wm = re_world_create.search(line)
            if wm and (not category.uses_seedqueue or "Server thread #" not in line):
                wnum = int(wm.group(1))
                current_wid = wnum
                ev = ensure_event(wnum)
                if ev["played_date"] is None:
                    ev["played_date"] = d_iso

        if ts is None:
            continue

        # 3. Determine active world ID for server thread lines
        if category.uses_seedqueue:
            twm = RE_THREAD_WID.search(line)
            wid = (
                int(twm.group(1))
                if twm
                else (current_wid if "[Server thread/INFO]:" in line else None)
            )
            if wid is not None and wid > 0:
                last_active_wid = wid
                ev = ensure_event(wid)
                if ev["played_date"] is None:
                    ev["played_date"] = d_iso
        else:
            wid = current_wid if (current_wid and current_wid > 0) else None
            if wid is not None:
                last_active_wid = wid

        # 4. Clear verification / End return detection
        if "Click [HERE] for verification" in line:
            tw = last_active_wid or current_wid
            if tw and tw in log_runs and "end_in" in log_runs[tw]["splits"]:
                jts = log_runs[tw].get("join_ts")
                if jts is not None:
                    log_runs[tw]["splits"]["clear"] = float(diff_sec(jts, ts))
                    log_runs[tw]["last_ts"] = ts
            continue

        if "You have no home bed or charged respawn anchor, or it was obstructed" in line:
            tw = last_active_wid or current_wid
            if (
                tw
                and tw in log_runs
                and "end_in" in log_runs[tw]["splits"]
                and not log_runs[tw].get("died_in_end")
            ):
                jts = log_runs[tw].get("join_ts")
                if jts is not None:
                    log_runs[tw]["splits"]["clear"] = float(diff_sec(jts, ts))
                    log_runs[tw]["last_ts"] = ts
            continue

        # 5. Joined game detection (activity played + run_reach join_ts)
        mj_num = RE_JOINED_NUMBERED.match(line)
        if mj_num:
            j_wnum = int(mj_num.group(4))
            ev = ensure_event(j_wnum)
            ev["played_date"] = d_iso
            ev["joined"] = 1
            joined_ts.setdefault(j_wnum, ts)
            if j_wnum in log_runs:
                log_runs[j_wnum]["last_ts"] = ts
            elif category.keep_overworld_runs:
                log_runs[j_wnum] = {
                    "world_num": j_wnum,
                    "run_date": d_iso,
                    "join_ts": ts,
                    "last_ts": ts,
                    "splits": {},
                    "last_death_msg": None,
                    "last_death_rel": None,
                    "died_in_end": False,
                }
            continue

        if RE_JOINED_PLAIN.match(line):
            j_wnum = last_created_world if last_created_world is not None else current_wid
            if j_wnum is not None and j_wnum > 0:
                ev = ensure_event(j_wnum)
                ev["played_date"] = d_iso
                ev["joined"] = 1
                joined_ts.setdefault(j_wnum, ts)
                if j_wnum in log_runs:
                    log_runs[j_wnum]["last_ts"] = ts
                elif category.keep_overworld_runs:
                    log_runs[j_wnum] = {
                        "world_num": j_wnum,
                        "run_date": d_iso,
                        "join_ts": ts,
                        "last_ts": ts,
                        "splits": {},
                        "last_death_msg": None,
                        "last_death_rel": None,
                        "died_in_end": False,
                    }
                last_created_world = None
            continue

        if wid is None or wid <= 0:
            continue

        if not category.uses_seedqueue and "[Server thread/INFO]:" not in line:
            continue

        # 6. Advancements
        if "has made the advancement [" in line:
            am = RE_ADV.search(line)
            if am and am.group(1) in LOG_ADV_MAP:
                sk = LOG_ADV_MAP[am.group(1)]
                jts = joined_ts.get(wid, ts)
                rec = log_runs.setdefault(
                    wid,
                    {
                        "world_num": wid,
                        "run_date": d_iso,
                        "join_ts": jts,
                        "last_ts": ts,
                        "splits": {},
                        "last_death_msg": None,
                        "last_death_rel": None,
                        "died_in_end": False,
                    },
                )
                rel = float(diff_sec(rec["join_ts"], ts))
                if sk not in rec["splits"]:
                    rec["splits"][sk] = rel
                rec["last_ts"] = ts
            continue

        # 7. Death cause extraction
        if (
            re_death is not None
            and player_token in line
            and "advancement" not in line
            and "joined" not in line
            and "left" not in line
            and "lost connection" not in line
            and re_death.search(line)
        ):
            if wid in log_runs:
                rec = log_runs[wid]
                idx_msg = line.find(player_token)
                rec["last_death_msg"] = line[idx_msg:].strip() if idx_msg >= 0 else line.strip()
                rec["last_death_rel"] = float(diff_sec(rec["join_ts"], ts))
                rec["last_ts"] = ts
                if "end_in" in rec["splits"]:
                    rec["died_in_end"] = True
            continue

        # 8. World leave / chunk save timestamp
        if wid in log_runs and ("left the game" in line or "Saving chunks" in line):
            log_runs[wid]["last_ts"] = ts

    # Filter out trivial OW log_runs (< 5s with no splits/deaths) to keep DB lean
    filtered_runs: dict[int, dict[str, Any]] = {}
    for wnum, rec in log_runs.items():
        if rec["splits"] or rec["last_death_msg"]:
            filtered_runs[wnum] = rec
        elif category.keep_overworld_runs:
            dur = float(diff_sec(rec["join_ts"], rec["last_ts"]))
            if dur >= 5.0:
                filtered_runs[wnum] = rec

    return world_events, session_dates, filtered_runs, active_sec


def _archive_orphaned_latest_log(
    conn: sqlite3.Connection,
    cat_id: str,
    old_mtime: int,
    old_file_date: str | None,
    new_world_nums: set[int],
) -> None:
    """Snapshot previous latest.log rows if it was overwritten without gzip rotation."""
    prev_rows = conn.execute(
        "SELECT world_num FROM log_world_events "
        "WHERE category_id = ? AND filename = 'latest.log'",
        (cat_id,),
    ).fetchall()
    if not prev_rows:
        return

    old_worlds = {int(r["world_num"]) for r in prev_rows}
    missing_from_new = old_worlds - new_world_nums
    if not missing_from_new:
        return

    # Check whether those worlds already exist in any other (rotated) log file
    other_rows = conn.execute(
        "SELECT DISTINCT world_num FROM log_world_events "
        "WHERE category_id = ? AND filename != 'latest.log'",
        (cat_id,),
    ).fetchall()
    other_worlds = {int(r["world_num"]) for r in other_rows}
    orphaned = missing_from_new - other_worlds
    if not orphaned:
        return

    date_tag = old_file_date or datetime.fromtimestamp(old_mtime).date().isoformat()
    archive_name = f"{date_tag}-latest-{old_mtime}.log"
    suffix = 1
    while conn.execute(
        "SELECT 1 FROM log_files WHERE category_id = ? AND filename = ?",
        (cat_id, archive_name),
    ).fetchone():
        archive_name = f"{date_tag}-latest-{old_mtime}{suffix:02d}.log"
        suffix += 1

    conn.execute(
        "UPDATE log_files SET filename = ?, on_disk = 0 "
        "WHERE category_id = ? AND filename = 'latest.log'",
        (archive_name, cat_id),
    )
    conn.execute(
        "UPDATE log_world_events SET filename = ? "
        "WHERE category_id = ? AND filename = 'latest.log'",
        (archive_name, cat_id),
    )
    conn.execute(
        "UPDATE log_file_sessions SET filename = ? "
        "WHERE category_id = ? AND filename = 'latest.log'",
        (archive_name, cat_id),
    )
    conn.execute(
        "UPDATE log_runs SET filename = ? "
        "WHERE category_id = ? AND filename = 'latest.log'",
        (archive_name, cat_id),
    )


def sync_category_logs(
    conn: sqlite3.Connection,
    category: CategoryConfig,
    player_name: str,
    full_rescan: bool = False,
) -> dict[str, int]:
    """Incrementally archive *.log.gz and latest.log for a category into SQLite.

    Previously ingested log files are retained permanently even if removed from disk.
    ``full_rescan=True`` re-parses all files currently present on disk while preserving
    archived entries that are no longer on disk.
    """
    logs_dir = category.logs_dir
    cat_id = category.id

    if not logs_dir.is_dir():
        conn.execute(
            "UPDATE log_files SET on_disk = 0 WHERE category_id = ? AND on_disk = 1",
            (cat_id,),
        )
        total_db = int(
            conn.execute(
                "SELECT COUNT(*) FROM log_files WHERE category_id = ?", (cat_id,)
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
        "SELECT filename, mtime, size, file_date, on_disk "
        "FROM log_files WHERE category_id = ?",
        (cat_id,),
    ).fetchall()
    cached_sig = {
        str(r["filename"]): (
            int(r["mtime"]),
            int(r["size"]),
            r["file_date"],
            int(r["on_disk"]),
        )
        for r in cached_rows
    }

    disk_files: list[tuple[date, Path, bool]] = []
    disk_names: set[str] = set()
    for entry in logs_dir.iterdir():
        if not entry.is_file():
            continue
        m = RE_FNAME_DATE.match(entry.name)
        if m:
            disk_files.append((date.fromisoformat(m.group(1)), entry, False))
            disk_names.add(entry.name)
        elif entry.name == "latest.log":
            mtime_date = datetime.fromtimestamp(entry.stat().st_mtime).date()
            disk_files.append((mtime_date, entry, True))
            disk_names.add(entry.name)

    disk_files.sort(key=lambda item: _sort_key_filename(item[1].name))

    # Preserve entries for log files removed from disk (mark on_disk = 0 instead of deleting)
    missing_names = [
        fname
        for fname, entry in cached_sig.items()
        if fname not in disk_names and entry[3] == 1
    ]
    if missing_names:
        conn.executemany(
            "UPDATE log_files SET on_disk = 0 WHERE category_id = ? AND filename = ?",
            [(cat_id, fname) for fname in missing_names],
        )

    parsed_count = 0
    skipped_count = 0
    error_count = 0
    now_iso = datetime.now().isoformat(timespec="seconds")

    for base_date, fpath, is_latest in disk_files:
        try:
            st = fpath.stat()
        except OSError:
            error_count += 1
            continue
        sig = (int(st.st_mtime), st.st_size)
        cached_entry = cached_sig.get(fpath.name)
        if (
            not full_rescan
            and cached_entry is not None
            and cached_entry[0] == sig[0]
            and cached_entry[1] == sig[1]
            and cached_entry[2] is not None
        ):
            if cached_entry[3] == 0:
                conn.execute(
                    "UPDATE log_files SET on_disk = 1 WHERE category_id = ? AND filename = ?",
                    (cat_id, fpath.name),
                )
            skipped_count += 1
            continue

        try:
            world_events, session_dates, log_runs, active_sec = _parse_single_log_file(
                fpath, base_date, is_latest, category, player_name
            )
        except OSError:
            error_count += 1
            continue

        parsed_count += 1
        fname = fpath.name

        if is_latest and cached_entry is not None:
            _archive_orphaned_latest_log(
                conn,
                cat_id,
                old_mtime=cached_entry[0],
                old_file_date=str(cached_entry[2]) if cached_entry[2] else None,
                new_world_nums=set(world_events.keys()),
            )

        conn.execute(
            "DELETE FROM log_world_events WHERE category_id = ? AND filename = ?",
            (cat_id, fname),
        )
        conn.execute(
            "DELETE FROM log_file_sessions WHERE category_id = ? AND filename = ?",
            (cat_id, fname),
        )
        conn.execute(
            "DELETE FROM log_runs WHERE category_id = ? AND filename = ?",
            (cat_id, fname),
        )

        if world_events:
            conn.executemany(
                "INSERT INTO log_world_events "
                "(category_id, filename, world_num, created_date, played_date, joined) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (
                        cat_id,
                        fname,
                        wnum,
                        ev["created_date"],
                        ev["played_date"],
                        int(ev["joined"]),
                    )
                    for wnum, ev in world_events.items()
                ],
            )

        if session_dates:
            conn.executemany(
                "INSERT INTO log_file_sessions (category_id, filename, event_date) "
                "VALUES (?, ?, ?)",
                [(cat_id, fname, sd) for sd in session_dates],
            )

        if log_runs:
            conn.executemany(
                "INSERT INTO log_runs "
                "(category_id, filename, world_num, run_date, join_ts, last_ts, "
                "splits_json, last_death_msg, last_death_rel, died_in_end) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        cat_id,
                        fname,
                        wnum,
                        rec["run_date"],
                        rec["join_ts"],
                        rec["last_ts"],
                        json.dumps(rec["splits"], ensure_ascii=False),
                        rec["last_death_msg"],
                        rec["last_death_rel"],
                        1 if rec["died_in_end"] else 0,
                    )
                    for wnum, rec in log_runs.items()
                ],
            )

        conn.execute(
            "INSERT INTO log_files "
            "(category_id, filename, mtime, size, parsed_at, file_date, active_sec, on_disk) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 1) "
            "ON CONFLICT(category_id, filename) DO UPDATE SET "
            "mtime = excluded.mtime, size = excluded.size, parsed_at = excluded.parsed_at, "
            "file_date = excluded.file_date, active_sec = excluded.active_sec, on_disk = 1",
            (cat_id, fname, sig[0], sig[1], now_iso, base_date.isoformat(), active_sec),
        )

    counts = conn.execute(
        "SELECT COUNT(*) AS total, SUM(CASE WHEN on_disk = 0 THEN 1 ELSE 0 END) AS archived "
        "FROM log_files WHERE category_id = ?",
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
