"""Activity aggregation service (daily/weekly/monthly resets, played, sessions, PBs)."""

from __future__ import annotations

import math
import re
import sqlite3
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any

from mcsr_analytics.config import CategoryConfig
from mcsr_analytics.parsers.logs import _sort_key_filename
from mcsr_analytics.parsers.pb_archives import format_pb_time, scan_pb_archives
from mcsr_analytics.services.pb_choke import detect_pb_chokes
from mcsr_analytics.services.world_normalizer import build_world_normalizer

_RE_HERMES_TS = re.compile(r"^worlds_(\d+)\.log$")


def load_merged_category_pbs(
    conn: sqlite3.Connection, category_id: str
) -> list[dict[str, Any]]:
    """Load category PBs from PB archives with chronological fallback to category_runs.

    Archive PBs (``category_pbs``) take precedence when matching a run PB by
    ``world_num`` or by same date within +-2 seconds; any missing ``world_num``
    on the archive entry is enriched from the matching run. Unarchived run PBs
    (``category_runs.is_pb = 1``) are included unless a faster archive PB
    already existed chronologically prior to that run.
    """
    arch_rows = conn.execute(
        "SELECT dir_name, date, time_str, time_label, time_sec, world_num "
        "FROM category_pbs WHERE category_id = ? ORDER BY date, time_sec DESC",
        (category_id,),
    ).fetchall()

    archive_pbs: list[dict[str, Any]] = [
        {
            "dir_name": str(p["dir_name"]),
            "date": str(p["date"]),
            "time_str": str(p["time_str"]),
            "time_label": str(p["time_label"]),
            "time_sec": int(p["time_sec"]),
            "world_num": int(p["world_num"]) if p["world_num"] is not None else None,
            "source": "archive",
        }
        for p in arch_rows
    ]

    run_rows = conn.execute(
        "SELECT world_num, date_only, duration_sec "
        "FROM category_runs WHERE category_id = ? AND status = 'clear' AND is_pb = 1 "
        "ORDER BY date_only, world_num",
        (category_id,),
    ).fetchall()

    merged: list[dict[str, Any]] = list(archive_pbs)
    for r in run_rows:
        wnum = int(r["world_num"])
        r_date = str(r["date_only"] or "")
        run_sec = math.floor(max(0.0, float(r["duration_sec"])))

        matched_arch: dict[str, Any] | None = None
        for ap in archive_pbs:
            if ap["world_num"] is not None and ap["world_num"] == wnum:
                matched_arch = ap
                break
        if matched_arch is None and r_date:
            for ap in archive_pbs:
                if ap["date"] == r_date and abs(ap["time_sec"] - run_sec) <= 2:
                    matched_arch = ap
                    break

        if matched_arch is not None:
            if matched_arch["world_num"] is None:
                matched_arch["world_num"] = wnum
            continue

        # Skip pseudo-PB runs that are slower than an already-recorded earlier archive PB
        has_faster_prior_archive = False
        if r_date:
            for ap in archive_pbs:
                is_prior = ap["date"] < r_date or (
                    ap["date"] == r_date
                    and ap["world_num"] is not None
                    and ap["world_num"] < wnum
                )
                if is_prior and ap["time_sec"] <= run_sec:
                    has_faster_prior_archive = True
                    break
        if has_faster_prior_archive:
            continue

        time_str, time_label = format_pb_time(run_sec)
        merged.append(
            {
                "dir_name": f"run_{wnum}_{r_date or 'unknown'}",
                "date": r_date,
                "time_str": time_str,
                "time_label": time_label,
                "time_sec": run_sec,
                "world_num": wnum,
                "source": "run",
            }
        )

    merged.sort(
        key=lambda p: (
            p["date"] or "9999-99-99",
            -p["time_sec"],
            p["world_num"] if p["world_num"] is not None else -1,
        )
    )
    return merged


def _estimate_legacy_daily_resets(
    conn: sqlite3.Connection,
    category: CategoryConfig,
    first_log_date: date | None,
    first_log_min_w: int | None,
) -> dict[date, tuple[int, int, int]]:
    """Estimate pre-log daily resets from global_records world_num deltas.

    Only active when ``records_filter_mode == 'log_matched_with_legacy'`` and
    ``legacy_before_date`` is configured. Returns ``{date: (resets, min_w, max_w)}``.
    """
    if (
        category.records_filter_mode != "log_matched_with_legacy"
        or not category.legacy_before_date
    ):
        return {}

    cutoff_iso = category.legacy_before_date
    if first_log_date is not None:
        cutoff_iso = min(cutoff_iso, first_log_date.isoformat())

    rows = conn.execute(
        "SELECT world_num, date_only, mc_version, is_hardcore, run_type "
        "FROM global_records "
        "WHERE valid = 1 AND world_prefix = ? AND date_only != '' AND date_only < ?",
        (category.world_prefix, cutoff_iso),
    ).fetchall()

    by_date: dict[date, list[int]] = defaultdict(list)
    for r in rows:
        wnum = int(r["world_num"] or 0)
        if wnum <= 0:
            continue
        if first_log_min_w is not None and wnum >= first_log_min_w:
            continue
        if category.mc_version and str(r["mc_version"] or "") != category.mc_version:
            continue
        is_hc = bool(r["is_hardcore"])
        if category.hardcore_filter == "exclude" and is_hc:
            continue
        if category.hardcore_filter == "only" and not is_hc:
            continue
        rt = str(r["run_type"] or "")
        if category.run_type != "any" and rt and rt != category.run_type:
            continue
        try:
            d = date.fromisoformat(str(r["date_only"]))
        except ValueError:
            continue
        by_date[d].append(wnum)

    if not by_date:
        return {}

    legacy_daily: dict[date, tuple[int, int, int]] = {}
    prev_max_w = 0
    for d in sorted(by_date.keys()):
        day_max = max(by_date[d])
        if day_max <= prev_max_w:
            continue
        est_resets = day_max - prev_max_w
        legacy_daily[d] = (est_resets, prev_max_w + 1, day_max)
        prev_max_w = day_max

    # Bridge the remaining pre-log tail (between last legacy record and first log world)
    if legacy_daily and first_log_min_w is not None and prev_max_w < first_log_min_w - 1:
        tail = (first_log_min_w - 1) - prev_max_w
        last_d = max(legacy_daily.keys())
        r_cnt, r_min, _r_max = legacy_daily[last_d]
        legacy_daily[last_d] = (r_cnt + tail, r_min, first_log_min_w - 1)

    return legacy_daily


def rebuild_category_activity(
    conn: sqlite3.Connection, category: CategoryConfig
) -> dict[str, Any]:
    """Recompute materialized daily activity & PBs from cached log + hermes + legacy records."""
    cat_id = category.id
    normalizer = build_world_normalizer(conn, category)

    # 1. Load cached log events in chronological file order
    log_rows = conn.execute(
        "SELECT filename, world_num, created_date, played_date, joined "
        "FROM log_world_events WHERE category_id = ?",
        (cat_id,),
    ).fetchall()
    log_rows_sorted = sorted(
        log_rows,
        key=lambda r: (_sort_key_filename(str(r["filename"])), int(r["world_num"])),
    )

    daily_resets: dict[date, set[int]] = defaultdict(set)
    daily_complemented: dict[date, set[int]] = defaultdict(set)
    daily_played: dict[date, set[int]] = defaultdict(set)
    daily_sessions: dict[date, int] = defaultdict(int)
    seen_world_nums: set[int] = set()

    for r in log_rows_sorted:
        cdate = r["created_date"]
        if cdate:
            wnum = normalizer.map_log_world(
                str(r["filename"]),
                int(r["world_num"]),
                is_creation=True,
                event_date=str(cdate),
            )
            if wnum not in seen_world_nums:
                seen_world_nums.add(wnum)
                daily_resets[date.fromisoformat(str(cdate))].add(wnum)

    for r in log_rows_sorted:
        if int(r["joined"]) == 1 and r["played_date"]:
            pdate = str(r["played_date"])
            wnum = normalizer.map_log_world(
                str(r["filename"]),
                int(r["world_num"]),
                is_creation=bool(r["created_date"]),
                event_date=pdate,
            )
            if wnum in seen_world_nums:
                daily_played[date.fromisoformat(pdate)].add(wnum)

    sess_rows = conn.execute(
        "SELECT event_date, COUNT(*) AS cnt FROM log_file_sessions "
        "WHERE category_id = ? GROUP BY event_date",
        (cat_id,),
    ).fetchall()
    for sr in sess_rows:
        daily_sessions[date.fromisoformat(str(sr["event_date"]))] += int(sr["cnt"])

    # 2. Complement missing worlds from Hermes world_logs
    hermes_rows = conn.execute(
        "SELECT filename, world_num, event_date, entered "
        "FROM hermes_world_events WHERE category_id = ? ORDER BY filename, world_num",
        (cat_id,),
    ).fetchall()

    hermes_comp_total = 0
    hermes_sessions_by_file: dict[str, set[date]] = defaultdict(set)
    for hr in hermes_rows:
        fname = str(hr["filename"])
        raw_w = int(hr["world_num"])
        ev_date_str = str(hr["event_date"])
        mh_ts = _RE_HERMES_TS.match(fname)
        hermes_ms = int(mh_ts.group(1)) if mh_ts else None
        wnum = normalizer.map_dated_world(ev_date_str, raw_w, date_ms=hermes_ms)
        ev_date = date.fromisoformat(ev_date_str)
        entered = int(hr["entered"])
        if wnum not in seen_world_nums:
            seen_world_nums.add(wnum)
            daily_resets[ev_date].add(wnum)
            daily_complemented[ev_date].add(wnum)
            hermes_sessions_by_file[fname].add(ev_date)
            hermes_comp_total += 1
        if entered == 1 and wnum in daily_complemented[ev_date]:
            daily_played[ev_date].add(wnum)

    for sdates in hermes_sessions_by_file.values():
        for sd in sdates:
            daily_sessions[sd] += 1

    # 2b. Estimate pre-log legacy daily resets from global_records (if enabled)
    first_log_date = min(daily_resets.keys()) if daily_resets else None
    first_log_min_w = min(seen_world_nums) if seen_world_nums else None
    legacy_daily = _estimate_legacy_daily_resets(
        conn, category, first_log_date, first_log_min_w
    )

    # 3. Scan PB archives and upsert into category_pbs (never delete archived PBs)
    pbs = scan_pb_archives(category.pb_archive_path)
    if pbs:
        conn.executemany(
            "INSERT INTO category_pbs "
            "(category_id, dir_name, date, time_str, time_label, time_sec, world_num) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(category_id, dir_name) DO UPDATE SET "
            "date=excluded.date, time_str=excluded.time_str, "
            "time_label=excluded.time_label, time_sec=excluded.time_sec, "
            "world_num=COALESCE(excluded.world_num, category_pbs.world_num)",
            [
                (
                    cat_id,
                    p["dir_name"],
                    p["date"],
                    p["time_str"],
                    p["time_label"],
                    p["time_sec"],
                    (
                        normalizer.map_dated_world(p["date"], int(p["world_num"]))
                        if p["world_num"] is not None
                        else None
                    ),
                )
                for p in pbs
            ],
        )
    pb_total = int(
        conn.execute(
            "SELECT COUNT(*) FROM category_pbs WHERE category_id = ?", (cat_id,)
        ).fetchone()[0]
    )

    # 4. Materialize continuous daily series into category_daily_activity
    conn.execute("DELETE FROM category_daily_activity WHERE category_id = ?", (cat_id,))

    all_active_dates = set(daily_resets.keys()) | set(legacy_daily.keys())
    if not all_active_dates:
        return {
            "total_resets": 0,
            "total_played": 0,
            "active_days": 0,
            "hermes_complemented": hermes_comp_total,
            "legacy_estimated": 0,
            "pb_count": pb_total,
        }

    start_date = min(all_active_dates)
    end_date = max(all_active_dates)
    total_days = (end_date - start_date).days + 1

    rows_to_insert: list[tuple[Any, ...]] = []
    cumulative = 0
    active_days = 0
    total_played = 0
    legacy_est_total = 0

    for offset in range(total_days):
        d = start_date + timedelta(days=offset)
        r_set = daily_resets.get(d)
        if r_set:
            c_set = daily_complemented.get(d, set())
            p_set = daily_played.get(d, set())
            resets = len(r_set)
            complemented = len(c_set)
            estimated = 0
            played = len(p_set)
            sessions = daily_sessions.get(d, 0)
            min_num: int | None = min(r_set)
            max_num: int | None = max(r_set)
        elif d in legacy_daily:
            est_resets, est_min, est_max = legacy_daily[d]
            resets = est_resets
            complemented = 0
            estimated = est_resets
            played = 0
            sessions = 0
            min_num = est_min
            max_num = est_max
            legacy_est_total += est_resets
        else:
            resets = 0
            complemented = 0
            estimated = 0
            played = 0
            sessions = daily_sessions.get(d, 0)
            min_num = None
            max_num = None

        cumulative += resets
        if resets > 0:
            active_days += 1
        total_played += played
        rows_to_insert.append(
            (
                cat_id,
                d.isoformat(),
                d.weekday(),
                resets,
                complemented,
                estimated,
                played,
                sessions,
                min_num,
                max_num,
                cumulative,
            )
        )

    conn.executemany(
        "INSERT INTO category_daily_activity "
        "(category_id, date, weekday, resets, complemented, estimated, played, sessions, "
        "min_num, max_num, cumulative) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        rows_to_insert,
    )

    return {
        "total_resets": cumulative,
        "total_played": total_played,
        "active_days": active_days,
        "hermes_complemented": hermes_comp_total,
        "legacy_estimated": legacy_est_total,
        "pb_count": pb_total,
    }


def _aggregate_records(
    daily_records: list[dict[str, Any]], granularity: str
) -> list[dict[str, Any]]:
    if granularity == "daily":
        return daily_records

    buckets: dict[str, dict[str, Any]] = {}
    for rec in daily_records:
        d = date.fromisoformat(rec["date"])
        if granularity == "weekly":
            week_start = d - timedelta(days=d.weekday())
            key = week_start.isoformat()
            label = f"{key} (W{d.isocalendar().week:02d})"
        else:
            key = rec["date"][:7]
            label = key

        b = buckets.get(key)
        if b is None:
            b = {
                "date": key,
                "label": label,
                "start_date": rec["date"],
                "end_date": rec["date"],
                "resets": 0,
                "complemented": 0,
                "estimated": 0,
                "played": 0,
                "sessions": 0,
                "active_days": 0,
                "min_num": rec["min_num"],
                "max_num": rec["max_num"],
                "cumulative": rec["cumulative"],
                "pbs": [],
                "chokes": [],
            }
            buckets[key] = b
        b["end_date"] = rec["date"]
        b["resets"] += rec["resets"]
        b["complemented"] += rec["complemented"]
        b["estimated"] += rec["estimated"]
        b["played"] += rec["played"]
        b["sessions"] += rec["sessions"]
        if rec["resets"] > 0:
            b["active_days"] += 1
        if rec["min_num"] is not None:
            b["min_num"] = (
                rec["min_num"] if b["min_num"] is None else min(b["min_num"], rec["min_num"])
            )
        if rec["max_num"] is not None:
            b["max_num"] = (
                rec["max_num"] if b["max_num"] is None else max(b["max_num"], rec["max_num"])
            )
        b["cumulative"] = rec["cumulative"]
        b["pbs"].extend(rec["pbs"])
        b["chokes"].extend(rec["chokes"])

    return [buckets[k] for k in sorted(buckets.keys())]


def get_activity_report(
    conn: sqlite3.Connection,
    category: CategoryConfig,
    start_date: str | None = None,
    end_date: str | None = None,
    granularity: str = "daily",
    recent_runs: int | None = None,
) -> dict[str, Any]:
    """Query materialized daily activity & PBs for API responses."""
    cat_id = category.id
    eff_start = start_date
    if recent_runs is not None and recent_runs > 0 and not eff_start:
        row = conn.execute(
            "SELECT MIN(date_only) AS min_d FROM ("
            "  SELECT date_only FROM category_runs "
            "  WHERE category_id = ? AND date_only != '' "
            "  ORDER BY world_num DESC LIMIT ?"
            ")",
            (cat_id, recent_runs),
        ).fetchone()
        if row and row["min_d"]:
            eff_start = str(row["min_d"])

    clauses = ["category_id = ?"]
    params: list[Any] = [cat_id]
    if eff_start:
        clauses.append("date >= ?")
        params.append(eff_start)
    if end_date:
        clauses.append("date <= ?")
        params.append(end_date)

    rows = conn.execute(
        f"SELECT date, weekday, resets, complemented, estimated, played, sessions, "
        f"min_num, max_num, cumulative "
        f"FROM category_daily_activity WHERE {' AND '.join(clauses)} ORDER BY date",
        params,
    ).fetchall()

    pbs = load_merged_category_pbs(conn, cat_id)

    sync_row = conn.execute(
        "SELECT last_synced_at, log_files_count, hermes_files_count "
        "FROM category_sync_state WHERE category_id = ?",
        (cat_id,),
    ).fetchone()

    chokes_by_world, choke_thresholds = detect_pb_chokes(conn, cat_id)
    pb_chokes: list[dict[str, Any]] = sorted(
        chokes_by_world.values(),
        key=lambda c: (c["date_only"] or "9999-99-99", c["world_num"]),
    )

    pbs_by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    chokes_by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    min_d = str(rows[0]["date"]) if rows else None
    max_d = str(rows[-1]["date"]) if rows else None
    for pb in pbs:
        in_range = bool(min_d and max_d and min_d <= pb["date"] <= max_d)
        pb["in_log_range"] = in_range
        if in_range:
            pbs_by_date[pb["date"]].append(pb)

    for choke in pb_chokes:
        c_date = str(choke["date_only"] or "")
        in_range = bool(min_d and max_d and c_date and min_d <= c_date <= max_d)
        choke["in_log_range"] = in_range
        if in_range:
            chokes_by_date[c_date].append(choke)

    daily_records: list[dict[str, Any]] = []
    for r in rows:
        d_iso = str(r["date"])
        day_pbs = pbs_by_date.get(d_iso, [])
        day_chokes = chokes_by_date.get(d_iso, [])
        daily_records.append(
            {
                "date": d_iso,
                "label": d_iso,
                "weekday": int(r["weekday"]),
                "resets": int(r["resets"]),
                "complemented": int(r["complemented"]),
                "estimated": int(r["estimated"]),
                "played": int(r["played"]),
                "sessions": int(r["sessions"]),
                "min_num": r["min_num"],
                "max_num": r["max_num"],
                "cumulative": int(r["cumulative"]),
                "pbs": [
                    {
                        "time_str": p["time_str"],
                        "time_label": p["time_label"],
                        "time_sec": p["time_sec"],
                        "world_num": p["world_num"],
                        "dir_name": p["dir_name"],
                    }
                    for p in day_pbs
                ],
                "chokes": [
                    {
                        "world_num": c["world_num"],
                        "stage": c["stage"],
                        "stage_label": c["stage_label"],
                        "stage_short": c["stage_short"],
                        "split_sec": c["split_sec"],
                        "split_label": c["split_label"],
                        "pb_at_time_sec": c["pb_at_time_sec"],
                        "pb_at_time_label": c["pb_at_time_label"],
                        "remaining_sec": c["remaining_sec"],
                        "remaining_label": c["remaining_label"],
                        "duration_sec": c["duration_sec"],
                        "duration_label": c["duration_label"],
                        "status": c["status"],
                        "outcome_short": c["outcome_short"],
                        "death_msg": c["death_msg"],
                    }
                    for c in day_chokes
                ],
            }
        )

    active_counts = sorted(r["resets"] for r in daily_records if r["resets"] > 0)
    active_days = len(active_counts)
    calendar_days = len(daily_records)
    total_resets = sum(active_counts)
    total_played = sum(r["played"] for r in daily_records)
    hermes_comp = sum(r["complemented"] for r in daily_records)
    legacy_est = sum(r["estimated"] for r in daily_records)
    measured_resets = max(0, total_resets - legacy_est)

    if active_days:
        mid = active_days // 2
        median_active = (
            float(active_counts[mid])
            if active_days % 2 == 1
            else (active_counts[mid - 1] + active_counts[mid]) / 2.0
        )
        max_rec = max(daily_records, key=lambda r: r["resets"])
    else:
        median_active = 0.0
        max_rec = None

    best_pb = min(pbs, key=lambda p: p["time_sec"]) if pbs else None
    series = _aggregate_records(daily_records, granularity)

    return {
        "category_id": cat_id,
        "category_label": category.label,
        "granularity": granularity,
        "summary": {
            "total_resets": total_resets,
            "measured_resets": measured_resets,
            "legacy_estimated": legacy_est,
            "total_played": total_played,
            "play_rate_pct": round((total_played / measured_resets * 100.0) if measured_resets else 0.0, 2),
            "active_days": active_days,
            "calendar_days": calendar_days,
            "start_date": min_d,
            "end_date": max_d,
            "avg_active_day": round(total_resets / active_days, 1) if active_days else 0.0,
            "avg_calendar_day": round(total_resets / calendar_days, 1) if calendar_days else 0.0,
            "median_active_day": round(median_active, 1),
            "max_resets": max_rec["resets"] if max_rec else 0,
            "max_date": max_rec["date"] if max_rec else None,
            "hermes_complemented": hermes_comp,
            "pb_total_count": len(pbs),
            "pb_in_range_count": sum(1 for p in pbs if p["in_log_range"]),
            "pb_choke_total_count": len(pb_chokes),
            "pb_choke_in_range_count": sum(1 for c in pb_chokes if c["in_log_range"]),
            "current_pb": best_pb,
            "last_synced_at": str(sync_row["last_synced_at"]) if sync_row and sync_row["last_synced_at"] else None,
            "log_files_count": int(sync_row["log_files_count"]) if sync_row else 0,
            "hermes_files_count": int(sync_row["hermes_files_count"]) if sync_row else 0,
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        },
        "records": series,
        "pbs": pbs,
        "pb_chokes": pb_chokes,
        "pb_choke_thresholds": choke_thresholds,
    }
