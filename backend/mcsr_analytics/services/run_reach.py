"""Run Reach aggregation service (global records + saves + log fallback)."""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from datetime import date, datetime
from typing import Any

from mcsr_analytics.config import CategoryConfig
from mcsr_analytics.parsers.common import (
    STAGE_META,
    STAGE_ORDER,
    compute_furthest,
    diff_sec,
    shorten_death_cause,
)
from mcsr_analytics.parsers.logs import _sort_key_filename
from mcsr_analytics.parsers.records import (
    matches_category_record_filters,
    read_atum_attempts,
    sync_category_saves,
)
from mcsr_analytics.services.pb_choke import detect_pb_chokes


def _load_category_wid_dates(
    conn: sqlite3.Connection, category_id: str
) -> tuple[dict[int, set[str]], int]:
    """Build world_num -> set(YYYY-MM-DD) from cached log + hermes events."""
    wid_dates: dict[int, set[str]] = defaultdict(set)
    max_wid = 0

    for row in conn.execute(
        "SELECT world_num, created_date, played_date FROM log_world_events "
        "WHERE category_id = ?",
        (category_id,),
    ):
        w = int(row["world_num"])
        max_wid = max(max_wid, w)
        if row["created_date"]:
            wid_dates[w].add(str(row["created_date"]))
        if row["played_date"]:
            wid_dates[w].add(str(row["played_date"]))

    for row in conn.execute(
        "SELECT world_num, event_date FROM hermes_world_events WHERE category_id = ?",
        (category_id,),
    ):
        w = int(row["world_num"])
        max_wid = max(max_wid, w)
        if row["event_date"]:
            wid_dates[w].add(str(row["event_date"]))

    return wid_dates, max_wid


def _load_merged_log_runs(
    conn: sqlite3.Connection, category_id: str
) -> dict[int, dict[str, Any]]:
    rows = conn.execute(
        "SELECT filename, world_num, run_date, join_ts, last_ts, "
        "splits_json, last_death_msg, last_death_rel, died_in_end "
        "FROM log_runs WHERE category_id = ?",
        (category_id,),
    ).fetchall()
    rows_sorted = sorted(
        rows,
        key=lambda r: (_sort_key_filename(str(r["filename"])), int(r["world_num"])),
    )

    merged: dict[int, dict[str, Any]] = {}
    for r in rows_sorted:
        wnum = int(r["world_num"])
        splits = json.loads(str(r["splits_json"]))
        existing = merged.get(wnum)
        if existing is None:
            merged[wnum] = {
                "world_num": wnum,
                "date": str(r["run_date"] or ""),
                "join_ts": int(r["join_ts"]) if r["join_ts"] is not None else 0,
                "last_ts": int(r["last_ts"]) if r["last_ts"] is not None else 0,
                "splits": dict(splits),
                "last_death_msg": r["last_death_msg"],
                "last_death_rel": r["last_death_rel"],
                "died_in_end": bool(r["died_in_end"]),
            }
        else:
            for sk, sval in splits.items():
                if sk not in existing["splits"]:
                    existing["splits"][sk] = sval
            if r["last_ts"] is not None:
                existing["last_ts"] = int(r["last_ts"])
            if r["last_death_msg"]:
                existing["last_death_msg"] = r["last_death_msg"]
                existing["last_death_rel"] = r["last_death_rel"]
            if r["died_in_end"]:
                existing["died_in_end"] = True

    return merged


def _matches_record_ownership(
    wnum: int,
    date_only: str,
    category: CategoryConfig,
    wid_dates: dict[int, set[str]],
) -> bool:
    mode = category.records_filter_mode
    if mode == "prefix_only":
        return True
    if not date_only:
        return False
    if (
        mode == "log_matched_with_legacy"
        and category.legacy_before_date
        and date_only < category.legacy_before_date
    ):
        return True
    if wnum not in wid_dates:
        return False
    try:
        d_rec = date.fromisoformat(date_only)
        return any(
            abs((d_rec - date.fromisoformat(ld)).days) <= 2 for ld in wid_dates[wnum]
        )
    except ValueError:
        return False


def _record_row_to_run(rec: dict[str, Any], source: str) -> dict[str, Any]:
    is_completed = bool(rec["is_completed"])
    return {
        "world_num": int(rec["world_num"]),
        "world_name": str(rec["world_name"]),
        "date": str(rec["date"]),
        "date_only": str(rec["date_only"]),
        "epoch_ms": int(rec["date_ms"] or 0),
        "duration_sec": float(rec["duration_sec"]),
        "splits": dict(rec["splits"]),
        "furthest": str(rec["furthest"]),
        "status": "clear" if is_completed else "reset",
        "outcome_short": "CLEAR" if is_completed else "Reset",
        "death_msg": None,
        "deaths": int(rec["deaths"] or 0),
        "rods_collected": int(rec["rods_collected"] or 0),
        "is_pb": False,
        "source": source,
    }


def rebuild_category_runs(
    conn: sqlite3.Connection, category: CategoryConfig
) -> dict[str, Any]:
    """Recompute materialized category_runs from global_records, saves, and log_runs."""
    cat_id = category.id
    wid_dates, max_log_wid = _load_category_wid_dates(conn, cat_id)
    log_runs = _load_merged_log_runs(conn, cat_id)
    atum_attempts = read_atum_attempts(category)

    runs_by_w: dict[int, dict[str, Any]] = {}

    # 1. Pull matching global SpeedRunIGT records from SQLite index
    min_size = 1500 if category.keep_overworld_runs else 2500
    g_rows = conn.execute(
        "SELECT size, world_name, world_num, mc_version, is_hardcore, run_type, "
        "date_ms, date_only, is_completed, duration_sec, furthest, splits_json, "
        "deaths, rods_collected "
        "FROM global_records WHERE valid = 1 AND world_prefix = ?",
        (category.world_prefix,),
    ).fetchall()

    for r in g_rows:
        if int(r["size"]) < min_size:
            continue
        wnum = int(r["world_num"])
        date_only = str(r["date_only"] or "")
        splits = json.loads(str(r["splits_json"]))
        date_ms = int(r["date_ms"] or 0)
        dt_str = (
            datetime.fromtimestamp(date_ms / 1000.0).strftime("%Y-%m-%d %H:%M")
            if date_ms
            else date_only
        )
        rec = {
            "world_name": str(r["world_name"]),
            "world_num": wnum,
            "mc_version": str(r["mc_version"] or ""),
            "is_hardcore": int(r["is_hardcore"] or 0),
            "run_type": str(r["run_type"] or ""),
            "date_ms": date_ms,
            "date": dt_str,
            "date_only": date_only,
            "is_completed": int(r["is_completed"] or 0),
            "duration_sec": float(r["duration_sec"]),
            "furthest": str(r["furthest"]),
            "splits": splits,
            "deaths": int(r["deaths"] or 0),
            "rods_collected": int(r["rods_collected"] or 0),
        }
        if not matches_category_record_filters(rec, category):
            continue
        if not _matches_record_ownership(wnum, date_only, category, wid_dates):
            continue

        candidate = _record_row_to_run(rec, "record_json")
        existing = runs_by_w.get(wnum)
        if (
            existing is None
            or (candidate["status"] == "clear" and existing["status"] != "clear")
            or (
                candidate["duration_sec"] > existing["duration_sec"]
                and existing["status"] != "clear"
            )
        ):
            runs_by_w[wnum] = candidate

    # 2. Overlay live + archived saves/<world_prefix> #N/ (persisted in save_runs)
    save_runs, max_save_w = sync_category_saves(conn, category)
    for wnum, srec in save_runs.items():
        candidate = _record_row_to_run(srec, "save")
        existing = runs_by_w.get(wnum)
        if existing is None or existing["status"] != "clear" or candidate["status"] == "clear":
            runs_by_w[wnum] = candidate

    # 3. Merge log_runs (death causes, missing splits, and log-only fallback runs)
    max_fallback_dur = 3600.0 if category.keep_overworld_runs else 4200.0
    for wnum, lr in log_runs.items():
        if wnum in runs_by_w:
            run = runs_by_w[wnum]
            for sk, sval in lr["splits"].items():
                if sk not in run["splits"] and 0 <= sval <= max(run["duration_sec"], sval):
                    if sk == "clear":
                        run["status"] = "clear"
                        run["outcome_short"] = "CLEAR"
                    run["splits"][sk] = round(float(sval), 2)
                    if sval > run["duration_sec"]:
                        run["duration_sec"] = round(float(sval), 2)
            run["furthest"] = compute_furthest(run["splits"])
            if run["status"] != "clear" and lr.get("last_death_msg"):
                run["death_msg"] = lr["last_death_msg"]
                rel = lr.get("last_death_rel")
                if rel is not None and abs(run["duration_sec"] - float(rel)) <= 20.0:
                    run["status"] = "death"
                    run["outcome_short"] = f"×{shorten_death_cause(lr['last_death_msg'])}"
        else:
            if (
                not category.keep_overworld_runs
                and "nether_in" not in lr["splits"]
                and "clear" not in lr["splits"]
            ):
                continue
            dur = float(diff_sec(lr["join_ts"], lr["last_ts"]))
            max_sp = max((float(v) for v in lr["splits"].values()), default=0.0)
            dur = max(dur, max_sp)
            if dur > max_fallback_dur:
                dur = max_sp + 30.0
            if category.keep_overworld_runs and dur < 5.0 and not lr["splits"]:
                continue
            is_cl = "clear" in lr["splits"]
            if is_cl:
                dur = float(lr["splits"]["clear"])
            splits_clean = {k: round(float(v), 2) for k, v in lr["splits"].items() if float(v) <= dur}
            furthest = compute_furthest(splits_clean)
            death_msg = lr.get("last_death_msg")
            status = "clear" if is_cl else ("death" if death_msg else "reset")
            outcome = (
                "CLEAR"
                if is_cl
                else (f"×{shorten_death_cause(death_msg)}" if death_msg else "Reset")
            )
            runs_by_w[wnum] = {
                "world_num": wnum,
                "world_name": f"{category.world_prefix} #{wnum}",
                "date": lr["date"],
                "date_only": lr["date"][:10],
                "epoch_ms": 0,
                "duration_sec": round(dur, 2),
                "splits": splits_clean,
                "furthest": furthest,
                "status": status,
                "outcome_short": outcome,
                "death_msg": death_msg,
                "deaths": 1 if death_msg else 0,
                "rods_collected": 0,
                "is_pb": False,
                "source": "log_fallback",
            }

    runs_sorted = sorted(runs_by_w.values(), key=lambda r: r["world_num"])

    # 4. Compute chronological PB progression
    best_clear = float("inf")
    pb_count = 0
    for r in runs_sorted:
        r["is_pb"] = False
        if r["status"] == "clear" and r["duration_sec"] < best_clear:
            best_clear = r["duration_sec"]
            r["is_pb"] = True
            pb_count += 1

    prev_state = conn.execute(
        "SELECT total_worlds, max_log_wid, atum_attempts "
        "FROM category_sync_state WHERE category_id = ?",
        (cat_id,),
    ).fetchone()
    prev_total_worlds = int(prev_state["total_worlds"]) if prev_state else 0
    prev_max_log_wid = int(prev_state["max_log_wid"]) if prev_state else 0
    prev_atum_attempts = int(prev_state["atum_attempts"]) if prev_state else 0

    eff_max_log_wid = max(max_log_wid, prev_max_log_wid)
    eff_atum_attempts = max(atum_attempts, prev_atum_attempts)
    total_worlds = max(
        prev_total_worlds,
        eff_max_log_wid,
        max_save_w,
        eff_atum_attempts,
        runs_sorted[-1]["world_num"] if runs_sorted else 0,
    )

    # 5. Persist into category_runs
    conn.execute("DELETE FROM category_runs WHERE category_id = ?", (cat_id,))
    if runs_sorted:
        conn.executemany(
            "INSERT INTO category_runs "
            "(category_id, world_num, world_name, date, date_only, epoch_ms, "
            "duration_sec, splits_json, furthest, status, outcome_short, "
            "death_msg, deaths, rods_collected, is_pb, source) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    cat_id,
                    r["world_num"],
                    r["world_name"],
                    r["date"],
                    r["date_only"],
                    r["epoch_ms"],
                    r["duration_sec"],
                    json.dumps(r["splits"], ensure_ascii=False),
                    r["furthest"],
                    r["status"],
                    r["outcome_short"],
                    r["death_msg"],
                    r["deaths"],
                    r["rods_collected"],
                    1 if r["is_pb"] else 0,
                    r["source"],
                )
                for r in runs_sorted
            ],
        )

    stage_counts = {
        stage: sum(1 for r in runs_sorted if stage in r["splits"])
        for stage in STAGE_ORDER[1:]
    }

    return {
        "total_worlds": total_worlds,
        "max_log_wid": eff_max_log_wid,
        "atum_attempts": eff_atum_attempts,
        "runs_count": len(runs_sorted),
        "pb_count": pb_count,
        "stage_counts": stage_counts,
    }


def get_runs_report(
    conn: sqlite3.Connection,
    category: CategoryConfig,
    min_stage: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    recent_runs: int | None = None,
    min_world_num: int | None = None,
    max_world_num: int | None = None,
) -> dict[str, Any]:
    """Query materialized runs, reach stats, and PBs for API responses."""
    cat_id = category.id
    clauses = ["category_id = ?"]
    params: list[Any] = [cat_id]
    if start_date:
        clauses.append("date_only >= ?")
        params.append(start_date)
    if end_date:
        clauses.append("date_only <= ?")
        params.append(end_date)
    if min_world_num is not None:
        clauses.append("world_num >= ?")
        params.append(min_world_num)
    if max_world_num is not None:
        clauses.append("world_num <= ?")
        params.append(max_world_num)

    rows = conn.execute(
        f"SELECT world_num, world_name, date, date_only, epoch_ms, duration_sec, "
        f"splits_json, furthest, status, outcome_short, death_msg, deaths, "
        f"rods_collected, is_pb, source "
        f"FROM category_runs WHERE {' AND '.join(clauses)} ORDER BY world_num",
        params,
    ).fetchall()

    if recent_runs is not None and recent_runs > 0 and len(rows) > recent_runs:
        rows = rows[-recent_runs:]

    sync_row = conn.execute(
        "SELECT last_synced_at, total_worlds FROM category_sync_state WHERE category_id = ?",
        (cat_id,),
    ).fetchone()
    total_worlds = int(sync_row["total_worlds"]) if sync_row else 0

    stage_rank = {st: idx for idx, st in enumerate(STAGE_ORDER)}
    min_rank = stage_rank.get(min_stage, 0) if min_stage else 0

    chokes_by_world, choke_thresholds = detect_pb_chokes(conn, cat_id)

    all_runs: list[dict[str, Any]] = []
    for r in rows:
        wnum = int(r["world_num"])
        splits = json.loads(str(r["splits_json"]))
        choke = chokes_by_world.get(wnum)
        run_obj = {
            "world_num": wnum,
            "world_name": str(r["world_name"]),
            "date": str(r["date"]),
            "date_only": str(r["date_only"]),
            "epoch_ms": int(r["epoch_ms"]),
            "duration_sec": float(r["duration_sec"]),
            "splits": splits,
            "furthest": str(r["furthest"]),
            "status": str(r["status"]),
            "outcome_short": str(r["outcome_short"]),
            "death_msg": r["death_msg"],
            "deaths": int(r["deaths"]),
            "rods_collected": int(r["rods_collected"]),
            "is_pb": bool(r["is_pb"]),
            "is_pb_choke": choke is not None,
            "pb_choke": (
                {
                    "stage": choke["stage"],
                    "stage_label": choke["stage_label"],
                    "stage_short": choke["stage_short"],
                    "split_sec": choke["split_sec"],
                    "split_label": choke["split_label"],
                    "pb_at_time_sec": choke["pb_at_time_sec"],
                    "pb_at_time_label": choke["pb_at_time_label"],
                    "remaining_sec": choke["remaining_sec"],
                    "remaining_label": choke["remaining_label"],
                }
                if choke is not None
                else None
            ),
            "source": str(r["source"]),
        }
        all_runs.append(run_obj)

    nether_total = sum(1 for r in all_runs if "nether_in" in r["splits"])
    reach_stats = [
        {
            "key": "total_worlds",
            "label": "Total Worlds",
            "short": "Worlds",
            "color": "#64748B",
            "count": total_worlds,
            "pct_of_worlds": 100.0 if total_worlds else 0.0,
            "pct_of_nether": None,
        }
    ]
    for st in STAGE_ORDER[1:]:
        cnt = sum(1 for r in all_runs if st in r["splits"])
        meta = STAGE_META[st]
        reach_stats.append(
            {
                "key": st,
                "label": meta["label"],
                "short": meta["short"],
                "color": meta["color"],
                "count": cnt,
                "pct_of_worlds": round((cnt / total_worlds * 100.0), 4) if total_worlds else 0.0,
                "pct_of_nether": round((cnt / nether_total * 100.0), 2) if nether_total else 0.0,
            }
        )

    filtered_runs = (
        [r for r in all_runs if stage_rank.get(r["furthest"], 0) >= min_rank]
        if min_rank > 0
        else all_runs
    )
    pbs = [r for r in all_runs if r["is_pb"]]
    pb_chokes = [r for r in all_runs if r["is_pb_choke"]]

    return {
        "category_id": cat_id,
        "category_label": category.label,
        "keep_overworld_runs": category.keep_overworld_runs,
        "total_worlds": total_worlds,
        "total_runs": len(all_runs),
        "filtered_runs": len(filtered_runs),
        "last_synced_at": str(sync_row["last_synced_at"]) if sync_row and sync_row["last_synced_at"] else None,
        "stages": [
            {"key": st, **STAGE_META[st]} for st in STAGE_ORDER
        ],
        "reach_stats": reach_stats,
        "pbs": pbs,
        "pb_chokes": pb_chokes,
        "pb_choke_thresholds": choke_thresholds,
        "runs": filtered_runs,
    }
