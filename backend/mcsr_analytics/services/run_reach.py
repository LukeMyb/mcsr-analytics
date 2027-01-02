"""Run Reach aggregation service (global records + saves + log fallback)."""

from __future__ import annotations

import json
import re
import sqlite3
from collections import defaultdict
from collections.abc import Sequence
from datetime import date, datetime
from typing import Any

from mcsr_analytics.config import CategoryConfig
from mcsr_analytics.parsers.common import (
    STAGE_META,
    compute_furthest,
    diff_sec,
    get_stage_order,
    shorten_death_cause,
)
from mcsr_analytics.parsers.logs import _sort_key_filename
from mcsr_analytics.parsers.records import (
    matches_category_record_filters,
    read_atum_attempts,
    sync_category_saves,
)
from mcsr_analytics.services.pb_choke import detect_pb_chokes
from mcsr_analytics.services.world_normalizer import (
    WorldNumberNormalizer,
    build_world_normalizer,
    format_normalized_world_name,
    resolve_effective_atum_attempts,
)

_RE_HERMES_TS = re.compile(r"^worlds_(\d+)\.log$")


def _load_category_world_evidence(
    conn: sqlite3.Connection,
    category_id: str,
    normalizer: WorldNumberNormalizer,
) -> dict[str, Any]:
    """Load world-level ownership evidence (raw IDs) and normalized max_wid from SQLite."""
    joined_dates: dict[int, set[str]] = defaultdict(set)
    max_wid = 0

    for row in conn.execute(
        "SELECT filename, world_num, created_date, played_date, joined FROM log_world_events "
        "WHERE category_id = ?",
        (category_id,),
    ):
        raw_w = int(row["world_num"])
        cdate = str(row["created_date"]) if row["created_date"] else None
        pdate = str(row["played_date"]) if row["played_date"] else None
        norm_w = normalizer.map_log_world(
            str(row["filename"]),
            raw_w,
            is_creation=bool(cdate),
            event_date=cdate or pdate,
        )
        max_wid = max(max_wid, norm_w)
        if int(row["joined"] or 0) == 1:
            if cdate:
                joined_dates[raw_w].add(cdate)
            if pdate:
                joined_dates[raw_w].add(pdate)

    for row in conn.execute(
        "SELECT filename, world_num, event_date, entered FROM hermes_world_events WHERE category_id = ?",
        (category_id,),
    ):
        raw_w = int(row["world_num"])
        ev_date = str(row["event_date"]) if row["event_date"] else None
        mh_ts = _RE_HERMES_TS.match(str(row["filename"]))
        hermes_ms = int(mh_ts.group(1)) if mh_ts else None
        norm_w = normalizer.map_dated_world(ev_date, raw_w, date_ms=hermes_ms)
        max_wid = max(max_wid, norm_w)
        if int(row["entered"] or 0) == 1 and ev_date:
            joined_dates[raw_w].add(ev_date)

    log_runs = _load_merged_log_runs(conn, category_id, normalizer)
    log_runs_by_raw: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for norm_w, lr in log_runs.items():
        max_wid = max(max_wid, norm_w)
        raw_w = int(lr["raw_world_num"])
        log_runs_by_raw[raw_w].append(lr)
        r_date = str(lr.get("date") or "")[:10]
        if r_date:
            joined_dates[raw_w].add(r_date)

    save_dates: dict[int, set[str]] = defaultdict(set)
    for row in conn.execute(
        "SELECT world_num, date_only, date_ms FROM save_runs WHERE category_id = ?",
        (category_id,),
    ):
        raw_w = int(row["world_num"])
        d_only = str(row["date_only"] or "")
        norm_w = normalizer.map_dated_world(
            d_only or None, raw_w, date_ms=int(row["date_ms"] or 0) or None
        )
        max_wid = max(max_wid, norm_w)
        save_dates[raw_w].add(d_only)

    return {
        "joined_dates": joined_dates,
        "log_runs": log_runs,
        "log_runs_by_raw": log_runs_by_raw,
        "save_dates": save_dates,
        "max_wid": max_wid,
    }


def _load_merged_log_runs(
    conn: sqlite3.Connection,
    category_id: str,
    normalizer: WorldNumberNormalizer,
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
        fname = str(r["filename"])
        raw_w = int(r["world_num"])
        r_date = str(r["run_date"] or "")
        norm_w = normalizer.map_log_world(fname, raw_w, event_date=r_date or None)
        splits = json.loads(str(r["splits_json"]))
        existing = merged.get(norm_w)
        if existing is None:
            merged[norm_w] = {
                "world_num": norm_w,
                "raw_world_num": raw_w,
                "date": r_date,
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


def _min_day_diff(date_only: str, candidates: set[str]) -> int | None:
    if not date_only or not candidates:
        return None
    try:
        d_rec = date.fromisoformat(date_only)
    except ValueError:
        return None
    best: int | None = None
    for cand in candidates:
        if not cand:
            continue
        try:
            diff = abs((d_rec - date.fromisoformat(cand)).days)
        except ValueError:
            continue
        if best is None or diff < best:
            best = diff
    return best


def _score_log_run_time_proximity(
    date_ms: int, duration_sec: float, lr: dict[str, Any]
) -> int:
    """Return a proximity bonus (0..3) comparing record timestamp against log_run timestamps."""
    if not date_ms:
        return 0
    dt = datetime.fromtimestamp(date_ms / 1000.0)
    rec_end_sec = dt.hour * 3600 + dt.minute * 60 + dt.second
    rec_start_sec = (rec_end_sec - round(duration_sec)) % 86400
    join_ts = int(lr.get("join_ts") or 0)
    last_ts = int(lr.get("last_ts") or 0)

    def circ_diff(a: int, b: int) -> int:
        d = abs(a - b)
        return min(d, 86400 - d)

    end_delta = circ_diff(rec_end_sec, last_ts) if last_ts else 86400
    start_delta = circ_diff(rec_start_sec, join_ts) if join_ts else 86400
    best = min(end_delta, start_delta)
    if best <= 600:
        return 3
    if best <= 3600:
        return 2
    if best <= 7200:
        return 1
    return 0


def _score_record_ownership(
    rec: dict[str, Any],
    category: CategoryConfig,
    evidence: dict[str, Any],
) -> tuple[int, int, int, int, int] | None:
    """Score how strongly a global SpeedRunIGT record belongs to ``category``.

    Returns a comparable tuple ``(tier, date_bonus, time_bonus, split_overlap, hc_exact)``
    or ``None`` if the record cannot physically belong to this category.
    """
    if rec["world_prefix"] != category.world_prefix:
        return None
    if category.mc_version and rec.get("mc_version") != category.mc_version:
        return None
    rt = rec.get("run_type") or ""
    if category.run_type != "any" and rt and rt != category.run_type:
        return None
    min_size = 1500 if category.keep_overworld_runs else 2500
    if int(rec.get("size") or 0) < min_size:
        return None

    is_hc = bool(rec.get("is_hardcore"))
    # Normal-only categories never own hardcore records
    if category.hardcore_filter == "exclude" and is_hc:
        return None
    hc_exact = (
        1
        if (
            category.hardcore_filter == "any"
            or (category.hardcore_filter == "only" and is_hc)
            or (category.hardcore_filter == "exclude" and not is_hc)
        )
        else 0
    )

    wnum = int(rec["world_num"])
    date_only = str(rec.get("date_only") or "")

    # Tier 5: Direct presence in this instance's saves/ (save_runs)
    save_dates: dict[int, set[str]] = evidence["save_dates"]
    if wnum in save_dates:
        s_diff = _min_day_diff(date_only, save_dates[wnum])
        if s_diff is None or s_diff <= 1:
            return (5, 2 if s_diff == 0 else 1, 3, 0, hc_exact)

    # Tier 4: Played world with parsed log_runs entry within +-1 day (midnight rollover)
    log_runs_by_raw: dict[int, list[dict[str, Any]]] = evidence["log_runs_by_raw"]
    lr_candidates = log_runs_by_raw.get(wnum)
    if lr_candidates and date_only:
        best_t4: tuple[int, int, int, int, int] | None = None
        rec_splits = set((rec.get("splits") or {}).keys())
        for lr in lr_candidates:
            lr_date = str(lr.get("date") or "")[:10]
            lr_diff = _min_day_diff(date_only, {lr_date} if lr_date else set())
            if lr_diff is not None and lr_diff <= 1:
                date_bonus = 2 if lr_diff == 0 else 1
                time_bonus = _score_log_run_time_proximity(
                    int(rec.get("date_ms") or 0),
                    float(rec.get("duration_sec") or 0.0),
                    lr,
                )
                lr_splits = set((lr.get("splits") or {}).keys())
                split_overlap = len(rec_splits & lr_splits)
                score = (4, date_bonus, time_bonus, split_overlap, hc_exact)
                if best_t4 is None or score > best_t4:
                    best_t4 = score
        if best_t4 is not None:
            return best_t4

    # Tier 3: Joined/entered world in logs or hermes within +-1 day
    joined_dates: dict[int, set[str]] = evidence["joined_dates"]
    if wnum in joined_dates and date_only:
        j_diff = _min_day_diff(date_only, joined_dates[wnum])
        if j_diff is not None and j_diff <= 1:
            date_bonus = 2 if j_diff == 0 else 1
            return (3, date_bonus, 0, 0, hc_exact)

    # Non-log fallback modes only claim records matching their hardcore filter
    if hc_exact == 0:
        return None

    mode = category.records_filter_mode
    if (
        mode == "log_matched_with_legacy"
        and category.legacy_before_date
        and date_only
        and date_only < category.legacy_before_date
    ):
        return (2, 0, 0, 0, hc_exact)

    if mode == "prefix_only":
        return (1, 0, 0, 0, hc_exact)

    return None


def _is_record_owned_by_category(
    rec: dict[str, Any],
    target: CategoryConfig,
    all_categories: list[CategoryConfig],
    evidence_by_cat: dict[str, dict[str, Any]],
) -> bool:
    """Assign each global record exclusively to the single highest-scoring category."""
    best_cat_id: str | None = None
    best_score: tuple[int, int, int, int, int] | None = None

    for cat in all_categories:
        score = _score_record_ownership(rec, cat, evidence_by_cat[cat.id])
        if score is None:
            continue
        if best_score is None or score > best_score:
            best_score = score
            best_cat_id = cat.id

    return best_cat_id == target.id


def _normalize_splits_for_stages(
    splits: dict[str, Any], stage_order: Sequence[str]
) -> dict[str, float]:
    """Filter and normalize split keys to the active category's stage profile."""
    valid_keys = set(stage_order[1:])
    raw = dict(splits)
    # Backward compatibility for cached pre-1.16 records stored before nether_travel split
    if "nether_travel" in valid_keys and "nether_travel" not in raw and "blind" in raw:
        raw["nether_travel"] = raw["blind"]
    return {
        k: round(float(v), 2)
        for k, v in raw.items()
        if k in valid_keys and v is not None
    }


def _record_row_to_run(
    rec: dict[str, Any], source: str, stage_order: Sequence[str]
) -> dict[str, Any]:
    is_completed = bool(rec["is_completed"])
    splits = _normalize_splits_for_stages(rec["splits"], stage_order)
    return {
        "world_num": int(rec["world_num"]),
        "world_name": str(rec["world_name"]),
        "date": str(rec["date"]),
        "date_only": str(rec["date_only"]),
        "epoch_ms": int(rec["date_ms"] or 0),
        "duration_sec": float(rec["duration_sec"]),
        "splits": splits,
        "furthest": compute_furthest(splits, stage_order),
        "status": "clear" if is_completed else "reset",
        "outcome_short": "CLEAR" if is_completed else "Reset",
        "death_msg": None,
        "deaths": int(rec["deaths"] or 0),
        "rods_collected": int(rec["rods_collected"] or 0),
        "is_pb": False,
        "source": source,
    }


def rebuild_category_runs(
    conn: sqlite3.Connection,
    category: CategoryConfig,
    all_categories: list[CategoryConfig] | None = None,
) -> dict[str, Any]:
    """Recompute materialized category_runs from global_records, saves, and log_runs."""
    cat_id = category.id
    stage_order = get_stage_order(category.mc_version)
    valid_split_keys = set(stage_order[1:])
    first_split_key = stage_order[1]
    # 0. Sync live saves first so save_runs evidence is fresh for ownership arbitration
    save_runs, _max_raw_save_w = sync_category_saves(conn, category)
    atum_attempts = read_atum_attempts(category)

    peer_categories = list(all_categories) if all_categories else [category]
    if all(c.id != cat_id for c in peer_categories):
        peer_categories.append(category)

    normalizers_by_cat = {
        c.id: build_world_normalizer(
            conn,
            c,
            live_atum_attempts=atum_attempts if c.id == cat_id else None,
        )
        for c in peer_categories
    }
    target_normalizer = normalizers_by_cat[cat_id]
    evidence_by_cat = {
        c.id: _load_category_world_evidence(conn, c.id, normalizers_by_cat[c.id])
        for c in peer_categories
    }
    target_evidence = evidence_by_cat[cat_id]
    max_log_wid = int(target_evidence["max_wid"])
    log_runs: dict[int, dict[str, Any]] = target_evidence["log_runs"]

    runs_by_w: dict[int, dict[str, Any]] = {}

    # 1. Pull matching global SpeedRunIGT records exclusively owned by this category
    min_size = 1500 if category.keep_overworld_runs else 2500
    g_rows = conn.execute(
        "SELECT size, world_name, world_prefix, world_num, mc_version, is_hardcore, run_type, "
        "date_ms, date_only, is_completed, duration_sec, furthest, splits_json, "
        "deaths, rods_collected "
        "FROM global_records WHERE valid = 1 AND world_prefix = ?",
        (category.world_prefix,),
    ).fetchall()

    for r in g_rows:
        if int(r["size"]) < min_size:
            continue
        raw_w = int(r["world_num"])
        date_only = str(r["date_only"] or "")
        splits = json.loads(str(r["splits_json"]))
        date_ms = int(r["date_ms"] or 0)
        dt_str = (
            datetime.fromtimestamp(date_ms / 1000.0).strftime("%Y-%m-%d %H:%M")
            if date_ms
            else date_only
        )
        rec = {
            "size": int(r["size"]),
            "world_name": str(r["world_name"]),
            "world_prefix": str(r["world_prefix"]),
            "world_num": raw_w,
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
        if not _is_record_owned_by_category(
            rec, category, peer_categories, evidence_by_cat
        ):
            continue

        norm_w = target_normalizer.map_dated_world(
            date_only or None, raw_w, date_ms=date_ms or None
        )
        candidate = _record_row_to_run(rec, "record_json", stage_order)
        candidate["world_num"] = norm_w
        candidate["world_name"] = format_normalized_world_name(
            category.world_prefix, raw_w, norm_w
        )
        existing = runs_by_w.get(norm_w)
        if (
            existing is None
            or (candidate["status"] == "clear" and existing["status"] != "clear")
            or (
                candidate["duration_sec"] > existing["duration_sec"]
                and existing["status"] != "clear"
            )
        ):
            runs_by_w[norm_w] = candidate

    # 2. Overlay live + archived saves/<world_prefix> #N/ (persisted in save_runs)
    max_norm_save_w = 0
    for raw_w, srec in save_runs.items():
        norm_w = target_normalizer.map_dated_world(
            str(srec.get("date_only") or "") or None,
            raw_w,
            date_ms=int(srec.get("date_ms") or 0) or None,
        )
        max_norm_save_w = max(max_norm_save_w, norm_w)
        candidate = _record_row_to_run(srec, "save", stage_order)
        candidate["world_num"] = norm_w
        candidate["world_name"] = format_normalized_world_name(
            category.world_prefix, raw_w, norm_w
        )
        existing = runs_by_w.get(norm_w)
        if existing is None or existing["status"] != "clear" or candidate["status"] == "clear":
            runs_by_w[norm_w] = candidate

    # 3. Merge log_runs (death causes, missing splits, and log-only fallback runs)
    max_fallback_dur = 3600.0 if category.keep_overworld_runs else 5400.0
    for wnum, lr in log_runs.items():
        raw_w = int(lr.get("raw_world_num", wnum))
        lr_splits = _normalize_splits_for_stages(lr["splits"], stage_order)
        if wnum in runs_by_w:
            run = runs_by_w[wnum]
            for sk, sval in lr_splits.items():
                if sk in valid_split_keys and sk not in run["splits"] and 0 <= sval <= max(run["duration_sec"], sval):
                    if sk == "clear":
                        run["status"] = "clear"
                        run["outcome_short"] = "CLEAR"
                    run["splits"][sk] = round(float(sval), 2)
                    if sval > run["duration_sec"]:
                        run["duration_sec"] = round(float(sval), 2)
            run["furthest"] = compute_furthest(run["splits"], stage_order)
            if run["status"] != "clear" and lr.get("last_death_msg"):
                run["death_msg"] = lr["last_death_msg"]
                rel = lr.get("last_death_rel")
                if rel is not None and abs(run["duration_sec"] - float(rel)) <= 20.0:
                    run["status"] = "death"
                    run["outcome_short"] = f"×{shorten_death_cause(lr['last_death_msg'])}"
        else:
            if (
                not category.keep_overworld_runs
                and "nether_in" not in lr_splits
                and first_split_key not in lr_splits
                and "clear" not in lr_splits
            ):
                continue
            dur = float(diff_sec(lr["join_ts"], lr["last_ts"]))
            max_sp = max((float(v) for v in lr_splits.values()), default=0.0)
            dur = max(dur, max_sp)
            if dur > max_fallback_dur:
                dur = max_sp + 30.0
            if category.keep_overworld_runs and dur < 5.0 and not lr_splits:
                continue
            is_cl = "clear" in lr_splits
            if is_cl:
                dur = float(lr_splits["clear"])
            splits_clean = {k: round(float(v), 2) for k, v in lr_splits.items() if float(v) <= dur}
            furthest = compute_furthest(splits_clean, stage_order)
            death_msg = lr.get("last_death_msg")
            status = "clear" if is_cl else ("death" if death_msg else "reset")
            outcome = (
                "CLEAR"
                if is_cl
                else (f"×{shorten_death_cause(death_msg)}" if death_msg else "Reset")
            )
            runs_by_w[wnum] = {
                "world_num": wnum,
                "world_name": format_normalized_world_name(
                    category.world_prefix, raw_w, wnum
                ),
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

    eff_atum_attempts = resolve_effective_atum_attempts(
        conn, category, live_atum_attempts=atum_attempts
    )
    total_worlds = max(
        max_log_wid,
        max_norm_save_w,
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
        for stage in stage_order[1:]
    }

    return {
        "total_worlds": total_worlds,
        "max_log_wid": max_log_wid,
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

    stage_order = get_stage_order(category.mc_version)
    stage_rank = {st: idx for idx, st in enumerate(stage_order)}
    min_rank = stage_rank.get(min_stage, 0) if min_stage else 0

    chokes_by_world, choke_thresholds = detect_pb_chokes(conn, cat_id)

    all_runs: list[dict[str, Any]] = []
    for r in rows:
        wnum = int(r["world_num"])
        splits = _normalize_splits_for_stages(
            json.loads(str(r["splits_json"])), stage_order
        )
        furthest = compute_furthest(splits, stage_order)
        choke = chokes_by_world.get(wnum)
        run_obj = {
            "world_num": wnum,
            "world_name": str(r["world_name"]),
            "date": str(r["date"]),
            "date_only": str(r["date_only"]),
            "epoch_ms": int(r["epoch_ms"]),
            "duration_sec": float(r["duration_sec"]),
            "splits": splits,
            "furthest": furthest,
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
    for st in stage_order[1:]:
        cnt = sum(1 for r in all_runs if st in r["splits"])
        meta = STAGE_META[st]
        show_nether_pct = st != "found_villager"
        reach_stats.append(
            {
                "key": st,
                "label": meta["label"],
                "short": meta["short"],
                "color": meta["color"],
                "count": cnt,
                "pct_of_worlds": round((cnt / total_worlds * 100.0), 4) if total_worlds else 0.0,
                "pct_of_nether": (
                    round((cnt / nether_total * 100.0), 2)
                    if (show_nether_pct and nether_total)
                    else None
                ),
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
            {"key": st, **STAGE_META[st]} for st in stage_order
        ],
        "reach_stats": reach_stats,
        "pbs": pbs,
        "pb_chokes": pb_chokes,
        "pb_choke_thresholds": choke_thresholds,
        "runs": filtered_runs,
    }
