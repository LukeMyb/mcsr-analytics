"""Optimal reset target split calculator using Bellman DP + Dinkelbach method."""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import statistics
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Literal

from mcsr_analytics.config import CategoryConfig
from mcsr_analytics.parsers.common import STAGE_META, fmt_mmss

PolicyMode = Literal["best-real", "sweet-98", "sweet-95", "bellman-opt"]

# Auto-detectable SpeedRunIGT split chain (skips undetectable manual sub-splits)
CORE_SPLIT_CHAIN: tuple[str, ...] = (
    "nether_in",
    "bastion_in",
    "fort_in",
    "first_rod",
    "blind",
    "sh_in",
    "end_in",
    "clear",
)

OPTIONAL_INTERMEDIATE_STAGES = frozenset({"first_rod", "blind"})


@dataclass
class DPStage:
    from_key: str
    to_key: str
    label: str
    p_surv: float
    dist: list[int]
    fail_t: int
    raw_count: int
    dist_weights: list[tuple[int, float]] = field(init=False)

    def __post_init__(self) -> None:
        n = len(self.dist)
        if n == 0:
            self.dist_weights = []
        else:
            counts = Counter(self.dist)
            inv_n = 1.0 / n
            self.dist_weights = sorted((d, c * inv_n) for d, c in counts.items())


def _percentile(vals: list[int], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    k = (len(s) - 1) * (p / 100.0)
    f = int(k)
    c = min(f + 1, len(s) - 1)
    return s[f] + (s[c] - s[f]) * (k - f)


def parse_mmss(time_str: str) -> int:
    """Parse M:SS or XmYYs string into integer seconds."""
    cleaned = time_str.strip().lower()
    if ":" in cleaned:
        parts = cleaned.split(":")
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            return int(parts[0]) * 60 + int(parts[1])
    if "m" in cleaned and cleaned.endswith("s"):
        head, tail = cleaned[:-1].split("m", 1)
        if head.isdigit() and tail.isdigit():
            return int(head) * 60 + int(tail)
    raise ValueError(f"Invalid time format '{time_str}'. Use M:SS (e.g. 14:25).")


def _extract_segment_durations(
    runs: list[dict[str, Any]],
    from_key: str,
    to_key: str,
    max_sec: int = 2400,
) -> list[int]:
    vals: list[int] = []
    for r in runs:
        sp = r["splits"]
        if from_key in sp and to_key in sp:
            delta = round(float(sp[to_key]) - float(sp[from_key]))
            if 1 <= delta <= max_sec:
                vals.append(delta)
    return vals


def _compute_stage_conversion(
    runs: list[dict[str, Any]], from_key: str, to_key: str
) -> float:
    """Compute pure conversion rate on good-pace (<= P60) runs reaching from_key."""
    reached = [r for r in runs if from_key in r["splits"]]
    if not reached:
        return 0.5
    if len(reached) >= 6:
        times = [round(float(r["splits"][from_key])) for r in reached]
        p60 = _percentile(times, 60.0)
        good_pace = [r for r in reached if float(r["splits"][from_key]) <= p60]
    else:
        good_pace = reached
    if not good_pace:
        good_pace = reached
    conv = sum(1 for r in good_pace if to_key in r["splits"]) / len(good_pace)
    return max(0.05, min(0.98, conv))


def _compute_stage_fail_time(
    runs: list[dict[str, Any]], from_key: str, to_key: str
) -> int:
    """Empirical median extra seconds spent after from_key before failing to reach to_key."""
    extras: list[int] = []
    for r in runs:
        sp = r["splits"]
        if from_key in sp and to_key not in sp:
            extra = round(float(r["duration_sec"]) - float(sp[from_key]))
            if 1 <= extra <= 1800:
                extras.append(extra)
    if not extras:
        return 60
    return max(5, min(600, round(statistics.median(extras))))


def solve_bellman_optimal(
    stages: list[DPStage],
    ow_vals: list[int],
    avg_sec_to_get_nether: float,
    target: int,
) -> dict[str, int]:
    """Find optimal reset cutoffs maximizing PB/hour via Dinkelbach + Bellman DP."""
    k_count = len(stages)
    ow_counts = Counter(t for t in ow_vals if t <= target)
    inv_ow = 1.0 / len(ow_vals)
    ow_weights = [(t, c * inv_ow) for t, c in ow_counts.items()]

    def eval_lam(lam: float) -> tuple[float, dict[str, int]]:
        v_next = [1.0] * (target + 1)
        cuts: dict[str, int] = {}
        for k in range(k_count - 1, -1, -1):
            st = stages[k]
            weights = st.dist_weights
            v_curr = [0.0] * (target + 1)
            mx = -1
            p_s = st.p_surv
            fail_penalty = (1.0 - p_s) * (-lam * st.fail_t)
            for t in range(target + 1):
                rem = target - t
                rem_pos = max(1, rem)
                acc = 0.0
                for d, w in weights:
                    if d <= rem:
                        acc += w * (v_next[t + d] - lam * d)
                    else:
                        acc += w * (-lam * min(rem_pos, d))
                ev = p_s * acc + fail_penalty
                if ev >= 0.0:
                    v_curr[t] = ev
                    mx = t
                else:
                    # ev is monotonically non-increasing in t; remaining t are all < 0
                    break
            cuts[st.from_key] = mx
            v_next = v_curr

        v_start = (
            sum(w * v_next[t] for t, w in ow_weights) - lam * avg_sec_to_get_nether
        )
        return v_start, cuts

    # Dynamically bracket hi so fast categories (e.g. FSG) never saturate
    lo = 0.0
    hi = 1.0 / 600.0
    while eval_lam(hi)[0] > 0.0 and hi < 1.0:
        hi *= 2.0

    for _ in range(32):
        mid = (lo + hi) / 2.0
        if eval_lam(mid)[0] > 0.0:
            lo = mid
        else:
            hi = mid

    _, opt_cuts = eval_lam((lo + hi) / 2.0)
    return opt_cuts


def _propagate_stage(
    st: DPStage,
    lim: int,
    target: int,
    p_next: list[float],
    t_next: list[float],
) -> tuple[list[float], list[float]]:
    weights = st.dist_weights
    p_curr = [0.0] * (target + 1)
    t_curr = [0.0] * (target + 1)
    p_s = st.p_surv
    fail_add = (1.0 - p_s) * st.fail_t
    max_t = min(target, lim)
    for t in range(max_t + 1):
        rem = target - t
        rem_pos = max(1, rem)
        ep = 0.0
        et = 0.0
        for d, w in weights:
            if d <= rem:
                nt = t + d
                ep += w * p_next[nt]
                et += w * (d + t_next[nt])
            else:
                et += w * min(rem_pos, d)
        p_curr[t] = p_s * ep
        t_curr[t] = p_s * et + fail_add
    return p_curr, t_curr


def evaluate_policy(
    stages: list[DPStage],
    ow_vals: list[int],
    avg_sec_to_get_nether: float,
    target: int,
    policy: dict[str, int],
) -> tuple[float, float, float]:
    """Return (pb_prob_per_nether, avg_sec_per_nether_attempt, hours_per_pb)."""
    p_next = [1.0] * (target + 1)
    t_next = [0.0] * (target + 1)

    for k in range(len(stages) - 1, -1, -1):
        st = stages[k]
        lim = policy.get(st.from_key, target)
        p_next, t_next = _propagate_stage(st, lim, target, p_next, t_next)

    inv_ow = 1.0 / len(ow_vals)
    ep_n = sum(p_next[t] for t in ow_vals if t <= target) * inv_ow
    et_n = avg_sec_to_get_nether + sum(t_next[t] for t in ow_vals if t <= target) * inv_ow
    hrs_per_pb = (et_n / ep_n) / 3600.0 if ep_n > 0 else float("inf")
    return ep_n, et_n, hrs_per_pb


def build_sweet_spot_policy(
    stages: list[DPStage],
    ow_vals: list[int],
    avg_sec_to_get_nether: float,
    target: int,
    opt_cuts: dict[str, int],
    *,
    single_split_eff: float = 0.98,
    keep_late_optimal: bool = True,
) -> tuple[dict[str, int], float]:
    k_count = len(stages)
    # Precompute suffix (P, T) tables for opt_cuts once so stage-k checks skip k+1..K-1
    p_suffix: list[list[float]] = [[]] * (k_count + 1)
    t_suffix: list[list[float]] = [[]] * (k_count + 1)
    p_suffix[k_count] = [1.0] * (target + 1)
    t_suffix[k_count] = [0.0] * (target + 1)
    for k in range(k_count - 1, -1, -1):
        st = stages[k]
        p_suffix[k], t_suffix[k] = _propagate_stage(
            st, opt_cuts[st.from_key], target, p_suffix[k + 1], t_suffix[k + 1]
        )

    ow_counts = Counter(t for t in ow_vals if t <= target)
    inv_ow = 1.0 / len(ow_vals)
    ow_weights = [(t, c * inv_ow) for t, c in ow_counts.items()]

    ep_opt = sum(w * p_suffix[0][t] for t, w in ow_weights)
    et_opt = avg_sec_to_get_nether + sum(w * t_suffix[0][t] for t, w in ow_weights)
    opt_hrs = (et_opt / ep_opt) / 3600.0 if ep_opt > 0 else float("inf")
    if not math.isfinite(opt_hrs):
        return dict(opt_cuts), opt_hrs

    def eval_single_change(stage_idx: int, new_lim: int) -> float:
        p_vec, t_vec = _propagate_stage(
            stages[stage_idx],
            new_lim,
            target,
            p_suffix[stage_idx + 1],
            t_suffix[stage_idx + 1],
        )
        for j in range(stage_idx - 1, -1, -1):
            st_j = stages[j]
            p_vec, t_vec = _propagate_stage(
                st_j, opt_cuts[st_j.from_key], target, p_vec, t_vec
            )
        ep = sum(w * p_vec[t] for t, w in ow_weights)
        if ep <= 0:
            return float("inf")
        et = avg_sec_to_get_nether + sum(w * t_vec[t] for t, w in ow_weights)
        return (et / ep) / 3600.0

    pol: dict[str, int] = {}
    late_keys = {"end_in"}
    for idx, st in enumerate(stages):
        key = st.from_key
        opt_t = opt_cuts[key]
        if opt_t <= 0 or (keep_late_optimal and key in late_keys):
            pol[key] = opt_t
            continue
        lo, hi = 1, opt_t
        best = opt_t
        while lo <= hi:
            mid = (lo + hi) // 2
            h = eval_single_change(idx, mid)
            if math.isfinite(h) and (opt_hrs / h) >= single_split_eff:
                best = mid
                hi = mid - 1
            else:
                lo = mid + 1
        pol[key] = best
    return pol, opt_hrs


def _format_metrics(
    ep_n: float, et_n: float, hrs: float, opt_hrs: float
) -> dict[str, Any]:
    feasible = ep_n > 0 and math.isfinite(hrs)
    eff_pct = (opt_hrs / hrs) * 100.0 if (feasible and math.isfinite(opt_hrs) and hrs > 0) else 0.0
    exp_nethers = (1.0 / ep_n) if ep_n > 0 else None
    med_nethers = (
        math.log(0.5) / math.log(1.0 - ep_n)
        if 0.0 < ep_n < 1.0
        else (1.0 if ep_n >= 1.0 else None)
    )
    med_hours = (med_nethers * et_n / 3600.0) if med_nethers is not None else None
    return {
        "feasible": feasible,
        "hours_per_pb": round(hrs, 2) if feasible else None,
        "efficiency_pct": round(eff_pct, 1) if feasible else 0.0,
        "pb_prob_per_nether_pct": round(ep_n * 100.0, 4),
        "expected_nethers": round(exp_nethers, 1) if exp_nethers is not None else None,
        "median_nethers": round(med_nethers, 1) if med_nethers is not None else None,
        "median_hours": round(med_hours, 2) if med_hours is not None else None,
        "avg_sec_per_nether_attempt": round(et_n, 1),
    }


def calculate_target_splits(
    conn: sqlite3.Connection,
    category: CategoryConfig,
    *,
    target_sec: int | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    recent_runs: int | None = None,
    min_world_num: int | None = None,
    max_world_num: int | None = None,
    mode: PolicyMode = "best-real",
    end_clear_rate: float | None = None,
    end_max_sec: int | None = None,
    nether_cost_override_sec: float | None = None,
    custom_cutoffs: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Calculate optimal reset split cutoffs directly from SQLite IGT runs & log active time."""
    cat_id = category.id
    warnings: list[str] = []

    # 1. Load all runs for PB detection + filtered runs for empirical distributions
    all_run_rows = conn.execute(
        "SELECT world_num, date_only, duration_sec, splits_json, status, is_pb "
        "FROM category_runs WHERE category_id = ? ORDER BY world_num",
        (cat_id,),
    ).fetchall()

    all_runs = [
        {
            "world_num": int(r["world_num"]),
            "date_only": str(r["date_only"] or ""),
            "duration_sec": float(r["duration_sec"]),
            "splits": json.loads(str(r["splits_json"])),
            "status": str(r["status"]),
            "is_pb": bool(r["is_pb"]),
        }
        for r in all_run_rows
    ]

    clear_durs = [round(r["duration_sec"]) for r in all_runs if r["status"] == "clear"]
    pb_rows = conn.execute(
        "SELECT MIN(time_sec) AS best_pb FROM category_pbs WHERE category_id = ?",
        (cat_id,),
    ).fetchone()
    archive_pb = int(pb_rows["best_pb"]) if pb_rows and pb_rows["best_pb"] is not None else None
    run_pb = min(clear_durs) if clear_durs else None
    current_pb = min(x for x in (archive_pb, run_pb) if x is not None) if (archive_pb or run_pb) else None

    if target_sec is None:
        if current_pb is None:
            return {
                "category_id": cat_id,
                "category_label": category.label,
                "feasible": False,
                "error": "完走記録（PB）が見つからないため目標タイムを自動決定できません。目標タイムを手動指定してください。",
                "warnings": warnings,
                "current_pb_sec": None,
                "target_sec": None,
                "mode": mode,
                "splits": [],
                "stage_stats": [],
            }
        target_sec = max(60, current_pb - 1)

    filtered_runs = [
        r
        for r in all_runs
        if (not start_date or r["date_only"] >= start_date)
        and (not end_date or r["date_only"] <= end_date)
        and (min_world_num is None or r["world_num"] >= min_world_num)
        and (max_world_num is None or r["world_num"] <= max_world_num)
    ]
    if recent_runs is not None and recent_runs > 0 and len(filtered_runs) > recent_runs:
        filtered_runs = filtered_runs[-recent_runs:]
    nether_runs = [r for r in filtered_runs if "nether_in" in r["splits"]]

    if len(nether_runs) < 3:
        return {
            "category_id": cat_id,
            "category_label": category.label,
            "feasible": False,
            "error": f"対象期間のネザー到達ランが不足しています（{len(nether_runs)}本）。期間を広げるか同期を実行してください。",
            "warnings": warnings,
            "current_pb_sec": current_pb,
            "target_sec": target_sec,
            "mode": mode,
            "splits": [],
            "stage_stats": [],
        }

    # 2. Active play time & Nether generation cost from log_files
    run_dates = [r["date_only"] for r in nether_runs if r["date_only"]]
    log_start = start_date
    log_end = end_date
    if (recent_runs is not None or min_world_num is not None) and not log_start and run_dates:
        log_start = min(run_dates)
    if (recent_runs is not None or max_world_num is not None) and not log_end and run_dates:
        log_end = max(run_dates)

    lf_clauses = ["category_id = ?"]
    lf_params: list[Any] = [cat_id]
    if log_start:
        lf_clauses.append("file_date >= ?")
        lf_params.append(log_start)
    if log_end:
        lf_clauses.append("file_date <= ?")
        lf_params.append(log_end)

    lf_row = conn.execute(
        f"SELECT COUNT(*) AS cnt, COALESCE(SUM(active_sec), 0) AS tot_active, "
        f"SUM(CASE WHEN file_date IS NULL THEN 1 ELSE 0 END) AS missing_meta "
        f"FROM log_files WHERE {' AND '.join(lf_clauses)}",
        lf_params,
    ).fetchone()
    tot_active_sec = int(lf_row["tot_active"]) if lf_row else 0
    log_files_cnt = int(lf_row["cnt"]) if lf_row else 0

    if tot_active_sec == 0:
        warnings.append(
            "ログのアクティブ時間が未集計です。正確なネザー生成コストを反映するため「今すぐ同期」を1回実行してください。"
        )

    ow_vals = [
        round(float(r["splits"]["nether_in"]))
        for r in nether_runs
        if 15 <= float(r["splits"]["nether_in"]) <= 1200
    ]
    if not ow_vals:
        ow_vals = [max(30, round(float(r["splits"]["nether_in"]))) for r in nether_runs]

    post_nether_sec = sum(
        max(0.0, min(2400.0, r["duration_sec"] - float(r["splits"]["nether_in"])))
        for r in nether_runs
    )
    if tot_active_sec > post_nether_sec:
        empirical_nether_cost = max(30.0, (tot_active_sec - post_nether_sec) / len(nether_runs))
    else:
        empirical_nether_cost = max(60.0, statistics.mean(ow_vals))
        if tot_active_sec > 0:
            warnings.append(
                "対象期間のログ時間とラン記録の対応が一部不足しているため、ネザー生成コストをOW実測平均から推定しています。"
            )

    used_nether_cost = (
        max(10.0, float(nether_cost_override_sec))
        if nether_cost_override_sec is not None
        else empirical_nether_cost
    )
    nph = (len(nether_runs) / (tot_active_sec / 3600.0)) if tot_active_sec > 0 else 0.0

    # 3. Dynamically prune optional intermediate stages that lack enough samples
    active_chain: list[str] = ["nether_in"]
    for st_key in CORE_SPLIT_CHAIN[1:]:
        if st_key in OPTIONAL_INTERMEDIATE_STAGES:
            prev_key = active_chain[-1]
            in_cnt = len(_extract_segment_durations(nether_runs, prev_key, st_key))
            out_cnt = len(_extract_segment_durations(nether_runs, st_key, "sh_in"))
            if in_cnt < 3 or out_cnt < 3:
                warnings.append(
                    f"「{STAGE_META[st_key]['label']}」は区間サンプル不足（前:{in_cnt} / 後:{out_cnt}）のため自動スキップしました。"
                )
                continue
        active_chain.append(st_key)

    # 4. Build DP stages with empirical IGT distributions, conversion rates, and fail times
    stages: list[DPStage] = []
    stage_stats: list[dict[str, Any]] = [
        {
            "from_key": "overworld",
            "to_key": "nether_in",
            "label": "OW → nether in",
            "count": len(ow_vals),
            "min_sec": min(ow_vals),
            "p25_sec": round(_percentile(ow_vals, 25)),
            "median_sec": round(statistics.median(ow_vals)),
            "mean_sec": round(statistics.mean(ow_vals)),
            "p75_sec": round(_percentile(ow_vals, 75)),
            "p_surv": None,
            "fail_sec": None,
        }
    ]

    for idx in range(len(active_chain) - 1):
        curr_k = active_chain[idx]
        next_k = active_chain[idx + 1]
        # Prefer filtered runs; fall back to all_runs if late-game sample count is tiny
        dist = _extract_segment_durations(nether_runs, curr_k, next_k)
        used_fallback_all = False
        if len(dist) < 3 and len(all_runs) > len(nether_runs):
            all_dist = _extract_segment_durations(all_runs, curr_k, next_k)
            if len(all_dist) > len(dist):
                dist = all_dist
                used_fallback_all = True

        # Optional End fight max-time filter (e.g. zero-cycle <= 65s)
        if curr_k == "end_in" and next_k == "clear" and end_max_sec is not None:
            fast_end = [d for d in dist if d <= end_max_sec]
            if fast_end:
                dist = fast_end
            else:
                warnings.append(
                    f"end in → clear で {fmt_mmss(end_max_sec)} 以下の完走実績がないため全完走データを使用しました。"
                )

        if not dist:
            return {
                "category_id": cat_id,
                "category_label": category.label,
                "feasible": False,
                "error": f"区間「{STAGE_META[curr_k]['label']} → {STAGE_META[next_k]['label']}」の実測データがありません。期間を広げてお試しください。",
                "warnings": warnings,
                "current_pb_sec": current_pb,
                "target_sec": target_sec,
                "mode": mode,
                "splits": [],
                "stage_stats": stage_stats,
            }

        if used_fallback_all:
            warnings.append(
                f"区間「{STAGE_META[curr_k]['label']} → {STAGE_META[next_k]['label']}」は指定期間のサンプルが少ないため全期間データで補完しました（N={len(dist)}）。"
            )
        elif len(dist) < 5:
            warnings.append(
                f"区間「{STAGE_META[curr_k]['label']} → {STAGE_META[next_k]['label']}」はサンプル数が少ないです（N={len(dist)}）。"
            )

        conv_source = all_runs if used_fallback_all else nether_runs
        p_surv = (
            max(0.05, min(1.0, float(end_clear_rate)))
            if (curr_k == "end_in" and end_clear_rate is not None)
            else _compute_stage_conversion(conv_source, curr_k, next_k)
        )
        fail_t = _compute_stage_fail_time(conv_source, curr_k, next_k)

        seg_label = f"{STAGE_META[curr_k]['label']} → {STAGE_META[next_k]['label']}"
        stages.append(
            DPStage(
                from_key=curr_k,
                to_key=next_k,
                label=seg_label,
                p_surv=p_surv,
                dist=dist,
                fail_t=fail_t,
                raw_count=len(dist),
            )
        )
        stage_stats.append(
            {
                "from_key": curr_k,
                "to_key": next_k,
                "label": seg_label,
                "count": len(dist),
                "min_sec": min(dist),
                "p25_sec": round(_percentile(dist, 25)),
                "median_sec": round(statistics.median(dist)),
                "mean_sec": round(statistics.mean(dist)),
                "p75_sec": round(_percentile(dist, 75)),
                "p_surv": round(p_surv * 100.0, 1),
                "fail_sec": fail_t,
            }
        )

    sum_of_best = min(ow_vals) + sum(min(st.dist) for st in stages)
    if target_sec < sum_of_best:
        return {
            "category_id": cat_id,
            "category_label": category.label,
            "feasible": False,
            "error": (
                f"目標タイム {fmt_mmss(target_sec)} は実測最速合計（SoB: {fmt_mmss(sum_of_best)}）より速いため、"
                "現在の分布では到達確率 0% です。目標タイムを緩めるか対象期間を見直してください。"
            ),
            "warnings": warnings,
            "current_pb_sec": current_pb,
            "target_sec": target_sec,
            "sum_of_best_sec": sum_of_best,
            "mode": mode,
            "splits": [],
            "stage_stats": stage_stats,
        }

    # 5. Solve Bellman optimal & selected sweet-spot policy
    opt_cuts = solve_bellman_optimal(stages, ow_vals, used_nether_cost, target_sec)
    opt_ep, opt_et, opt_hrs = evaluate_policy(
        stages, ow_vals, used_nether_cost, target_sec, opt_cuts
    )

    if mode == "bellman-opt":
        pol = dict(opt_cuts)
    elif mode == "best-real":
        pol, _ = build_sweet_spot_policy(
            stages,
            ow_vals,
            used_nether_cost,
            target_sec,
            opt_cuts,
            single_split_eff=0.98,
            keep_late_optimal=True,
        )
    elif mode == "sweet-98":
        pol, _ = build_sweet_spot_policy(
            stages,
            ow_vals,
            used_nether_cost,
            target_sec,
            opt_cuts,
            single_split_eff=0.98,
            keep_late_optimal=False,
        )
    else:
        pol, _ = build_sweet_spot_policy(
            stages,
            ow_vals,
            used_nether_cost,
            target_sec,
            opt_cuts,
            single_split_eff=0.95,
            keep_late_optimal=False,
        )

    # Enforce monotonic non-decreasing order
    prev_val = 0
    for st in stages:
        k = st.from_key
        pol[k] = max(prev_val, pol[k])
        prev_val = pol[k]

    pol_ep, pol_et, pol_hrs = evaluate_policy(
        stages, ow_vals, used_nether_cost, target_sec, pol
    )

    # Optional What-if evaluation for user-adjusted cutoffs
    custom_metrics = None
    normalized_custom: dict[str, int] | None = None
    if custom_cutoffs:
        normalized_custom = {
            st.from_key: max(0, min(target_sec, int(custom_cutoffs.get(st.from_key, pol[st.from_key]))))
            for st in stages
        }
        c_ep, c_et, c_hrs = evaluate_policy(
            stages, ow_vals, used_nether_cost, target_sec, normalized_custom
        )
        custom_metrics = _format_metrics(c_ep, c_et, c_hrs, opt_hrs)

    # 6. Build output split table & exportable text
    splits_out: list[dict[str, Any]] = []
    export_lines: list[str] = []
    prev_t = 0
    for st in stages:
        k = st.from_key
        t_val = pol[k]
        opt_t = opt_cuts[k]
        lbl = STAGE_META[k]["label"]
        splits_out.append(
            {
                "key": k,
                "label": lbl,
                "short": STAGE_META[k]["short"],
                "color": STAGE_META[k]["color"],
                "target_sec": t_val,
                "delta_sec": max(0, t_val - prev_t),
                "optimal_sec": opt_t,
                "diff_sec": t_val - opt_t,
                "custom_sec": normalized_custom[k] if normalized_custom else t_val,
            }
        )
        export_lines.append(f"{lbl} {fmt_mmss(t_val)}")
        prev_t = t_val

    splits_out.append(
        {
            "key": "clear",
            "label": STAGE_META["clear"]["label"],
            "short": STAGE_META["clear"]["short"],
            "color": STAGE_META["clear"]["color"],
            "target_sec": target_sec,
            "delta_sec": max(0, target_sec - prev_t),
            "optimal_sec": target_sec,
            "diff_sec": 0,
            "custom_sec": target_sec,
        }
    )
    export_lines.append(f"clear {fmt_mmss(target_sec)}")

    dates = [r["date_only"] for r in nether_runs if r["date_only"]]
    return {
        "category_id": cat_id,
        "category_label": category.label,
        "feasible": True,
        "error": None,
        "warnings": warnings,
        "current_pb_sec": current_pb,
        "target_sec": target_sec,
        "sum_of_best_sec": sum_of_best,
        "mode": mode,
        "data_summary": {
            "start_date": min(dates) if dates else start_date,
            "end_date": max(dates) if dates else end_date,
            "log_files_count": log_files_cnt,
            "active_hours": round(tot_active_sec / 3600.0, 2),
            "nether_count": len(nether_runs),
            "nph": round(nph, 2),
            "empirical_nether_cost_sec": round(empirical_nether_cost, 1),
            "used_nether_cost_sec": round(used_nether_cost, 1),
            "total_runs_in_range": len(filtered_runs),
        },
        "optimal_metrics": _format_metrics(opt_ep, opt_et, opt_hrs, opt_hrs),
        "metrics": _format_metrics(pol_ep, pol_et, pol_hrs, opt_hrs),
        "custom_metrics": custom_metrics,
        "splits": splits_out,
        "stage_stats": stage_stats,
        "export_text": "\n".join(export_lines) + "\n",
    }


def _build_cache_key(params: dict[str, Any]) -> str:
    raw = json.dumps(params, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _get_category_synced_at(conn: sqlite3.Connection, category_id: str) -> str:
    row = conn.execute(
        "SELECT last_synced_at FROM category_sync_state WHERE category_id = ?",
        (category_id,),
    ).fetchone()
    return str(row["last_synced_at"] or "") if row else ""


def get_or_calculate_target_splits(
    conn: sqlite3.Connection,
    category: CategoryConfig,
    *,
    target_sec: int | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    recent_runs: int | None = None,
    min_world_num: int | None = None,
    max_world_num: int | None = None,
    mode: PolicyMode = "best-real",
    end_clear_rate: float | None = None,
    end_max_sec: int | None = None,
    nether_cost_override_sec: float | None = None,
    custom_cutoffs: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Return SQLite-cached target splits if fresh for current sync, else compute & store."""
    synced_at = _get_category_synced_at(conn, category.id)
    cache_key = _build_cache_key(
        {
            "target_sec": target_sec,
            "start_date": start_date,
            "end_date": end_date,
            "recent_runs": recent_runs,
            "min_world_num": min_world_num,
            "max_world_num": max_world_num,
            "mode": mode,
            "end_clear_rate": end_clear_rate,
            "end_max_sec": end_max_sec,
            "nether_cost_override_sec": nether_cost_override_sec,
            "custom_cutoffs": custom_cutoffs,
        }
    )

    cached = conn.execute(
        "SELECT synced_at, result_json FROM target_splits_cache "
        "WHERE category_id = ? AND cache_key = ?",
        (category.id, cache_key),
    ).fetchone()
    if cached is not None and str(cached["synced_at"] or "") == synced_at:
        data = json.loads(str(cached["result_json"]))
        data["cached"] = True
        return data

    result = calculate_target_splits(
        conn,
        category,
        target_sec=target_sec,
        start_date=start_date,
        end_date=end_date,
        recent_runs=recent_runs,
        min_world_num=min_world_num,
        max_world_num=max_world_num,
        mode=mode,
        end_clear_rate=end_clear_rate,
        end_max_sec=end_max_sec,
        nether_cost_override_sec=nether_cost_override_sec,
        custom_cutoffs=custom_cutoffs,
    )
    result["cached"] = False

    if result.get("feasible"):
        conn.execute(
            "INSERT INTO target_splits_cache (category_id, cache_key, synced_at, result_json) "
            "VALUES (?, ?, ?, ?) "
            "ON CONFLICT(category_id, cache_key) DO UPDATE SET "
            "synced_at = excluded.synced_at, result_json = excluded.result_json",
            (
                category.id,
                cache_key,
                synced_at,
                json.dumps(result, ensure_ascii=False),
            ),
        )
    return result


def prewarm_default_target_splits(
    conn: sqlite3.Connection, category: CategoryConfig
) -> None:
    """Invalidate stale cached calculations for category and precompute default view."""
    conn.execute(
        "DELETE FROM target_splits_cache WHERE category_id = ?",
        (category.id,),
    )
    get_or_calculate_target_splits(conn, category, mode="best-real")
