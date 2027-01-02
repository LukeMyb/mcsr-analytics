"""PB Choke detection using zero-cycle empirical thresholds."""

from __future__ import annotations

import json
import sqlite3
import statistics
from typing import Any

from mcsr_analytics.parsers.common import STAGE_META, fmt_mmss

ZERO_CYCLE_MAX_SEC = 65.0
DEFAULT_END_THRESHOLD_SEC = 120.0
DEFAULT_SH_TO_END_SEC = 90.0


def _compute_thresholds(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute End and Stronghold remaining-time thresholds.

    Prefers the category's zero-cycle (`end_in -> clear <= 65s`) median.
    When a category has no zero-cycle clears, falls back to the median of all
    recorded `end_in -> clear` durations in that category (reflecting categories
    where zero-cycle is infeasible), and only uses a fixed default when no clear
    data exists at all.
    """
    zero_end_durs: list[float] = []
    all_end_durs: list[float] = []
    sh_to_end_durs: list[float] = []

    for r in runs:
        sp = r["splits"]
        if (
            "sh_in" in sp
            and "end_in" in sp
            and "nether_in" in sp
            and float(sp["sh_in"]) > float(sp["nether_in"])
        ):
            delta_sh = float(sp["end_in"]) - float(sp["sh_in"])
            if 1.0 <= delta_sh <= 1800.0:
                sh_to_end_durs.append(delta_sh)

        if r["status"] == "clear" and "end_in" in sp:
            delta_end = float(r["duration_sec"]) - float(sp["end_in"])
            if 1.0 <= delta_end <= 1800.0:
                all_end_durs.append(delta_end)
                if delta_end <= ZERO_CYCLE_MAX_SEC:
                    zero_end_durs.append(delta_end)

    if zero_end_durs:
        end_thr = round(float(statistics.median(zero_end_durs)), 1)
        end_source = "zero_cycle_median"
    elif all_end_durs:
        end_thr = round(float(statistics.median(all_end_durs)), 1)
        end_source = "all_clear_median"
    else:
        end_thr = DEFAULT_END_THRESHOLD_SEC
        end_source = "default"

    sh_fallback = len(sh_to_end_durs) == 0
    sh_to_end_med = (
        round(float(statistics.median(sh_to_end_durs)), 1)
        if sh_to_end_durs
        else DEFAULT_SH_TO_END_SEC
    )
    sh_thr = round(sh_to_end_med + end_thr, 1)

    return {
        "zero_cycle_max_sec": int(ZERO_CYCLE_MAX_SEC),
        "zero_cycle_count": len(zero_end_durs),
        "all_end_clear_count": len(all_end_durs),
        "end_threshold_source": end_source,
        "zero_cycle_fallback": end_source != "zero_cycle_median",
        "end_threshold_sec": end_thr,
        "end_threshold_label": fmt_mmss(end_thr),
        "sh_to_end_median_sec": sh_to_end_med,
        "sh_to_end_count": len(sh_to_end_durs),
        "sh_to_end_fallback": sh_fallback,
        "sh_threshold_sec": sh_thr,
        "sh_threshold_label": fmt_mmss(sh_thr),
    }


def _is_valid_late_stronghold(splits: dict[str, Any], rods_collected: int) -> bool:
    """Exclude accidental early-overworld stronghold entries before fortress/rods."""
    if "sh_in" not in splits or "nether_in" not in splits:
        return False
    if float(splits["sh_in"]) <= float(splits["nether_in"]):
        return False
    return (
        "end_in" in splits
        or "crafted_ender_eye" in splits
        or "first_rod" in splits
        or "fort_in" in splits
        or rods_collected > 0
    )


def detect_pb_chokes(
    conn: sqlite3.Connection, category_id: str
) -> tuple[dict[int, dict[str, Any]], dict[str, Any]]:
    """Detect PB Choke runs chronologically against prior PB using zero-cycle medians.

    A run is classified as a PB Choke if it did not beat the PB active at the time
    of the run (including deaths, resets, and slow non-PB clears) while having had
    at least the category's zero-cycle median remaining time at `end_in`, or at
    `sh_in` (`sh_in -> end_in` median + zero-cycle `end_in -> clear` median).
    """
    run_rows = conn.execute(
        "SELECT world_num, world_name, date, date_only, duration_sec, splits_json, "
        "furthest, status, outcome_short, death_msg, rods_collected, is_pb "
        "FROM category_runs WHERE category_id = ?",
        (category_id,),
    ).fetchall()

    runs: list[dict[str, Any]] = [
        {
            "world_num": int(r["world_num"]),
            "world_name": str(r["world_name"]),
            "date": str(r["date"] or ""),
            "date_only": str(r["date_only"] or ""),
            "duration_sec": float(r["duration_sec"]),
            "splits": json.loads(str(r["splits_json"])),
            "furthest": str(r["furthest"]),
            "status": str(r["status"]),
            "outcome_short": str(r["outcome_short"]),
            "death_msg": r["death_msg"],
            "rods_collected": int(r["rods_collected"] or 0),
            "is_pb": bool(r["is_pb"]),
        }
        for r in run_rows
    ]

    thresholds = _compute_thresholds(runs)
    if not runs:
        return {}, thresholds

    arch_rows = conn.execute(
        "SELECT date, time_sec, world_num FROM category_pbs WHERE category_id = ?",
        (category_id,),
    ).fetchall()
    arch_pbs = sorted(
        (
            {
                "date": str(a["date"]),
                "time_sec": float(a["time_sec"]),
                "world_num": int(a["world_num"]) if a["world_num"] is not None else None,
            }
            for a in arch_rows
        ),
        key=lambda p: (
            p["date"],
            p["world_num"] if p["world_num"] is not None else 10**12,
            -p["time_sec"],
        ),
    )

    runs_chrono = sorted(
        runs,
        key=lambda r: (r["date_only"] or "9999-99-99", r["world_num"]),
    )

    end_thr = float(thresholds["end_threshold_sec"])
    sh_thr = float(thresholds["sh_threshold_sec"])

    chokes_by_world: dict[int, dict[str, Any]] = {}
    best_pb = float("inf")
    arch_idx = 0

    for r in runs_chrono:
        d = r["date_only"]
        w = r["world_num"]

        # Apply archive PBs strictly prior to this run
        while arch_idx < len(arch_pbs):
            ap = arch_pbs[arch_idx]
            is_prior_day = bool(d and ap["date"] < d)
            is_prior_same_day = bool(
                d
                and ap["date"] == d
                and ap["world_num"] is not None
                and ap["world_num"] < w
            )
            if is_prior_day or is_prior_same_day:
                best_pb = min(best_pb, ap["time_sec"])
                arch_idx += 1
            else:
                break

        sp = r["splits"]
        is_clear = r["status"] == "clear"
        is_pb_now = is_clear and r["duration_sec"] < best_pb

        if not is_pb_now and not r["is_pb"]:
            stage: str | None = None
            split_sec: float | None = None
            has_prior_pb = best_pb < float("inf")

            if has_prior_pb:
                if "end_in" in sp and (best_pb - float(sp["end_in"])) >= end_thr:
                    stage = "end_in"
                    split_sec = float(sp["end_in"])
                elif (
                    _is_valid_late_stronghold(sp, r["rods_collected"])
                    and (best_pb - float(sp["sh_in"])) >= sh_thr
                ):
                    stage = "sh_in"
                    split_sec = float(sp["sh_in"])
            else:
                # Before the first clear (best_pb == inf), any legitimate SH/End reach
                # would have been a PB upon completion, so failing it counts as a PB Choke.
                if "end_in" in sp:
                    stage = "end_in"
                    split_sec = float(sp["end_in"])
                elif _is_valid_late_stronghold(sp, r["rods_collected"]):
                    stage = "sh_in"
                    split_sec = float(sp["sh_in"])

            if stage is not None and split_sec is not None:
                remaining = max(0.0, best_pb - split_sec) if has_prior_pb else None
                chokes_by_world[w] = {
                    "world_num": w,
                    "world_name": r["world_name"],
                    "date": r["date"],
                    "date_only": d,
                    "stage": stage,
                    "stage_label": STAGE_META[stage]["label"],
                    "stage_short": STAGE_META[stage]["short"],
                    "split_sec": round(split_sec, 2),
                    "split_label": fmt_mmss(split_sec),
                    "pb_at_time_sec": round(best_pb, 2) if has_prior_pb else None,
                    "pb_at_time_label": fmt_mmss(best_pb) if has_prior_pb else None,
                    "remaining_sec": round(remaining, 2) if remaining is not None else None,
                    "remaining_label": fmt_mmss(remaining) if remaining is not None else None,
                    "duration_sec": round(r["duration_sec"], 2),
                    "duration_label": fmt_mmss(r["duration_sec"]),
                    "status": r["status"],
                    "outcome_short": r["outcome_short"],
                    "death_msg": r["death_msg"],
                }

        if is_pb_now:
            best_pb = r["duration_sec"]

        # Advance any archive PB matching this run's world_num on the same day
        while arch_idx < len(arch_pbs):
            ap = arch_pbs[arch_idx]
            if (
                d
                and ap["date"] == d
                and ap["world_num"] is not None
                and ap["world_num"] <= w
            ):
                best_pb = min(best_pb, ap["time_sec"])
                arch_idx += 1
            else:
                break

    return chokes_by_world, thresholds
