"""Optimal reset target split calculator using Bellman DP + Dinkelbach method."""

from __future__ import annotations

import bisect
import hashlib
import json
import math
import sqlite3
import statistics
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Literal

from mcsr_analytics.config import CategoryConfig
from mcsr_analytics.parsers.common import (
    STAGE_META,
    STAGE_ORDER_1_16,
    fmt_mmss,
    get_split_keys,
    is_pre_1_16,
)

PolicyMode = Literal["best-real", "sweet-98", "sweet-95", "bellman-opt"]

# Default 1.16+ auto-detectable SpeedRunIGT split chain
CORE_SPLIT_CHAIN: tuple[str, ...] = STAGE_ORDER_1_16[1:]

OPTIONAL_INTERMEDIATE_STAGES = frozenset(
    {"bastion_in", "blind", "nether_travel", "crafted_ender_eye"}
)


@dataclass
class DPStage:
    from_key: str
    to_key: str
    label: str
    p_surv: float
    dist: list[int]
    fail_t: int
    raw_count: int
    dist_weights: list[tuple[int, float]] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.dist_weights:
            return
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


def _weighted_percentile(vals: list[float], weights: list[float], p: float) -> float:
    if not vals:
        return 0.0
    pairs = sorted(zip(vals, weights, strict=True))
    total_w = sum(weights)
    if total_w <= 0:
        return pairs[len(pairs) // 2][0]
    target = (p / 100.0) * total_w
    cum = 0.0
    for val, w in pairs:
        cum += w
        if cum >= target:
            return val
    return pairs[-1][0]


def _weighted_mean(vals: list[float], weights: list[float]) -> float:
    total_w = sum(weights)
    if not vals or total_w <= 0:
        return 0.0
    return sum(v * w for v, w in zip(vals, weights, strict=True)) / total_w


def _effective_sample_size(weights: list[float]) -> float:
    s1 = sum(weights)
    s2 = sum(w * w for w in weights)
    return (s1 * s1 / s2) if s2 > 0 else 0.0


def _select_recency_half_life(values: list[float]) -> float:
    """Select optimal exponential half-life (runs) via prequential CV + 1-SE rule.

    Uses multi-quantile pinball loss (a strictly proper scoring rule for the full
    predictive distribution) evaluated on the most recent 35% of runs, then applies
    the standard 1-SE rule to prefer the widest / most stable window whose predictive
    risk is statistically indistinguishable from the minimum.
    """
    n = len(values)
    if n < 40:
        return float("inf")
    eval_start = max(25, int(n * 0.65))
    candidates = (50.0, 80.0, 120.0, 180.0, 280.0, 450.0, 800.0, float("inf"))
    qs = (0.1, 0.25, 0.5, 0.75, 0.9)
    step = max(1, (n - eval_start) // 100)
    eval_indices = list(range(eval_start, n, step))
    if not eval_indices:
        return float("inf")

    summary: list[tuple[float, float, float]] = []
    for h in candidates:
        losses: list[float] = []
        decay = 1.0 if math.isinf(h) else math.pow(0.5, 1.0 / h)
        for i in eval_indices:
            w_raw = [1.0] * i if math.isinf(h) else [decay ** (i - 1 - j) for j in range(i)]
            w_tot = sum(w_raw)
            inv_tot = 1.0 / w_tot
            pairs = sorted(zip(values[:i], w_raw, strict=True))
            y = values[i]
            cum = 0.0
            q_idx = 0
            qvals: list[float] = []
            for val, w in pairs:
                cum += w * inv_tot
                while q_idx < len(qs) and cum >= qs[q_idx]:
                    qvals.append(val)
                    q_idx += 1
            while len(qvals) < len(qs):
                qvals.append(pairs[-1][0])
            l_i = sum(
                (y - qv) * (q - (1.0 if y < qv else 0.0))
                for q, qv in zip(qs, qvals, strict=True)
            ) / len(qs)
            losses.append(l_i)
        mean_l = sum(losses) / len(losses)
        var_l = (
            sum((x - mean_l) ** 2 for x in losses) / (len(losses) - 1)
            if len(losses) > 1
            else 0.0
        )
        se_l = math.sqrt(var_l / len(losses))
        summary.append((h, mean_l, se_l))

    best_h, best_mean, best_se = min(summary, key=lambda x: x[1])
    threshold = best_mean + best_se
    return max((h for h, m, _ in summary if m <= threshold), default=best_h)


def _compute_stage_recency_weights(
    indices: list[int],
    latest_idx: int,
    base_h: float,
    min_neff: float,
) -> tuple[list[float], float, float]:
    """Compute recency weights for sample indices, relaxing half-life to keep N_eff stable."""
    if not indices:
        return [], base_h, 0.0
    if math.isinf(base_h):
        return [1.0] * len(indices), float("inf"), float(len(indices))

    target_neff = min(min_neff, len(indices) * 0.85)
    h = base_h
    max_span = max(1, latest_idx) * 4.0
    for _ in range(14):
        ws = [math.pow(0.5, max(0, latest_idx - idx) / h) for idx in indices]
        neff = _effective_sample_size(ws)
        if neff >= target_neff:
            return ws, h, neff
        h *= 1.6
        if h > max_span:
            break
    return [1.0] * len(indices), float("inf"), float(len(indices))


def _effective_window_start_date(
    runs: list[dict[str, Any]],
    indices: list[int],
    weights: list[float],
    coverage: float = 0.90,
) -> str | None:
    """Return the date at which cumulative weight from newest runs reaches `coverage`."""
    total_w = sum(weights)
    if total_w <= 0 or not indices:
        return None
    target_w = total_w * coverage
    cum = 0.0
    start_date: str | None = None
    for idx, w in zip(reversed(indices), reversed(weights), strict=True):
        d = str(runs[idx].get("date_only") or "")
        if d:
            start_date = d
        cum += w
        if cum >= target_w:
            break
    return start_date


def _build_dist_weights(vals: list[int], weights: list[float]) -> list[tuple[int, float]]:
    total_w = sum(weights)
    if not vals or total_w <= 0:
        return []
    acc: dict[int, float] = {}
    inv_total = 1.0 / total_w
    for v, w in zip(vals, weights, strict=True):
        acc[v] = acc.get(v, 0.0) + w * inv_total
    return sorted(acc.items())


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


def _extract_segment_durations_with_indices(
    runs: list[dict[str, Any]],
    from_key: str,
    to_key: str,
    max_sec: int = 2400,
) -> tuple[list[int], list[int]]:
    idxs: list[int] = []
    vals: list[int] = []
    for i, r in enumerate(runs):
        sp = r["splits"]
        if from_key in sp and to_key in sp:
            delta = round(float(sp[to_key]) - float(sp[from_key]))
            if 1 <= delta <= max_sec:
                idxs.append(i)
                vals.append(delta)
    return idxs, vals


def _extract_segment_durations(
    runs: list[dict[str, Any]],
    from_key: str,
    to_key: str,
    max_sec: int = 2400,
) -> list[int]:
    _, vals = _extract_segment_durations_with_indices(runs, from_key, to_key, max_sec)
    return vals


def _compute_stage_conversion(
    runs: list[dict[str, Any]],
    from_key: str,
    to_key: str,
    *,
    latest_idx: int | None = None,
    half_life: float = float("inf"),
) -> float:
    """Compute pure conversion rate on good-pace (<= P60) runs reaching from_key."""
    reached_idxs = [i for i, r in enumerate(runs) if from_key in r["splits"]]
    if not reached_idxs:
        return 0.5
    if latest_idx is not None and not math.isinf(half_life):
        r_ws, _, _ = _compute_stage_recency_weights(
            reached_idxs, latest_idx, half_life, min_neff=25.0
        )
    else:
        r_ws = [1.0] * len(reached_idxs)
    r_times = [float(runs[i]["splits"][from_key]) for i in reached_idxs]

    if len(reached_idxs) >= 6:
        p60 = _weighted_percentile(r_times, r_ws, 60.0)
        gp_tot = 0.0
        gp_pass = 0.0
        for i, w, t in zip(reached_idxs, r_ws, r_times, strict=True):
            if t <= p60:
                gp_tot += w
                if to_key in runs[i]["splits"]:
                    gp_pass += w
        conv = (gp_pass / gp_tot) if gp_tot > 0 else 0.5
    else:
        tot = sum(r_ws)
        passed = sum(
            w for i, w in zip(reached_idxs, r_ws, strict=True) if to_key in runs[i]["splits"]
        )
        conv = (passed / tot) if tot > 0 else 0.5
    return max(0.05, min(0.98, conv))


def _compute_stage_fail_time(
    runs: list[dict[str, Any]],
    from_key: str,
    to_key: str,
    *,
    latest_idx: int | None = None,
    half_life: float = float("inf"),
    max_extra_sec: int = 1800,
    max_clip_sec: int = 600,
) -> int:
    """Empirical median extra seconds spent after from_key before failing to reach to_key."""
    fail_idxs: list[int] = []
    extras: list[float] = []
    for i, r in enumerate(runs):
        sp = r["splits"]
        if from_key in sp and to_key not in sp:
            extra = round(float(r["duration_sec"]) - float(sp[from_key]))
            if 1 <= extra <= max_extra_sec:
                fail_idxs.append(i)
                extras.append(float(extra))
    if not extras:
        return 60
    if latest_idx is not None and not math.isinf(half_life):
        f_ws, _, _ = _compute_stage_recency_weights(
            fail_idxs, latest_idx, half_life, min_neff=20.0
        )
        med = _weighted_percentile(extras, f_ws, 50.0)
    else:
        med = statistics.median(extras)
    return max(5, min(max_clip_sec, round(med)))


def _normalize_ow_weights(
    ow_vals: list[int],
    ow_weights: list[tuple[int, float]] | None,
    target: int,
) -> list[tuple[int, float]]:
    if ow_weights is not None:
        return [(t, w) for t, w in ow_weights if t <= target]
    ow_counts = Counter(t for t in ow_vals if t <= target)
    inv_ow = 1.0 / len(ow_vals)
    return [(t, c * inv_ow) for t, c in ow_counts.items()]


def solve_bellman_optimal(
    stages: list[DPStage],
    ow_vals: list[int],
    avg_sec_to_get_nether: float,
    target: int,
    *,
    ow_weights: list[tuple[int, float]] | None = None,
) -> dict[str, int]:
    """Find optimal reset cutoffs maximizing PB/hour via Dinkelbach + Bellman DP."""
    k_count = len(stages)
    eff_ow_weights = _normalize_ow_weights(ow_vals, ow_weights, target)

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
            sum(w * v_next[t] for t, w in eff_ow_weights) - lam * avg_sec_to_get_nether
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
    *,
    ow_weights: list[tuple[int, float]] | None = None,
) -> tuple[float, float, float]:
    """Return (pb_prob_per_nether, avg_sec_per_nether_attempt, hours_per_pb)."""
    p_next = [1.0] * (target + 1)
    t_next = [0.0] * (target + 1)

    for k in range(len(stages) - 1, -1, -1):
        st = stages[k]
        lim = policy.get(st.from_key, target)
        p_next, t_next = _propagate_stage(st, lim, target, p_next, t_next)

    eff_ow_weights = _normalize_ow_weights(ow_vals, ow_weights, target)
    ep_n = sum(w * p_next[t] for t, w in eff_ow_weights)
    et_n = avg_sec_to_get_nether + sum(w * t_next[t] for t, w in eff_ow_weights)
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
    ow_weights: list[tuple[int, float]] | None = None,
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

    eff_ow_weights = _normalize_ow_weights(ow_vals, ow_weights, target)

    ep_opt = sum(w * p_suffix[0][t] for t, w in eff_ow_weights)
    et_opt = avg_sec_to_get_nether + sum(w * t_suffix[0][t] for t, w in eff_ow_weights)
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
        ep = sum(w * p_vec[t] for t, w in eff_ow_weights)
        if ep <= 0:
            return float("inf")
        et = avg_sec_to_get_nether + sum(w * t_vec[t] for t, w in eff_ow_weights)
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
    auto_recency: bool | None = None,
    mode: PolicyMode = "best-real",
    end_clear_rate: float | None = None,
    end_max_sec: int | None = None,
    nether_cost_override_sec: float | None = None,
    custom_cutoffs: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Calculate optimal reset split cutoffs directly from SQLite IGT runs & log active time."""
    cat_id = category.id
    warnings: list[str] = []

    has_manual_range = any(
        x is not None
        for x in (start_date, end_date, recent_runs, min_world_num, max_world_num)
    )
    use_auto_recency = (not has_manual_range) if auto_recency is None else bool(auto_recency)

    # 1. Load all runs for PB detection + active run set for empirical distributions
    all_run_rows = conn.execute(
        "SELECT world_num, date_only, duration_sec, splits_json, status, is_pb "
        "FROM category_runs WHERE category_id = ? ORDER BY world_num",
        (cat_id,),
    ).fetchall()

    pre_1_16 = is_pre_1_16(category.mc_version)
    max_seg_sec = 3600 if pre_1_16 else 2400
    max_post_sec = 5400.0 if pre_1_16 else 2400.0
    max_fail_extra = 3600 if pre_1_16 else 1800
    max_fail_clip = 1200 if pre_1_16 else 600

    base_chain = list(get_split_keys(category.mc_version))

    all_runs: list[dict[str, Any]] = []
    for r in all_run_rows:
        sp = json.loads(str(r["splits_json"]))
        if pre_1_16 and "nether_travel" not in sp and "blind" in sp:
            sp["nether_travel"] = sp["blind"]
        all_runs.append(
            {
                "world_num": int(r["world_num"]),
                "date_only": str(r["date_only"] or ""),
                "duration_sec": float(r["duration_sec"]),
                "splits": sp,
                "status": str(r["status"]),
                "is_pb": bool(r["is_pb"]),
            }
        )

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

    if use_auto_recency:
        filtered_runs = list(all_runs)
    else:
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

    # Resolve entry stage (for pre-1.16, prefer found_villager if enough village->nether samples exist)
    entry_key = base_chain[0]
    if entry_key == "found_villager":
        village_entry_runs = [
            r
            for r in filtered_runs
            if "found_villager" in r["splits"]
            and (
                "nether_in" not in r["splits"]
                or float(r["splits"]["found_villager"]) < float(r["splits"]["nether_in"])
            )
        ]
        v_to_n_cnt = len(
            _extract_segment_durations(
                filtered_runs, "found_villager", "nether_in", max_sec=max_seg_sec
            )
        )
        v_to_n_all = len(
            _extract_segment_durations(
                all_runs, "found_villager", "nether_in", max_sec=max_seg_sec
            )
        )
        if len(village_entry_runs) >= 3 and max(v_to_n_cnt, v_to_n_all) >= 3:
            entry_runs = village_entry_runs
        else:
            warnings.append(
                f"「{STAGE_META['found_villager']['label']}」は村先行サンプル不足（村→ネザー:{max(v_to_n_cnt, v_to_n_all)}件）のため自動スキップしました。"
            )
            base_chain = base_chain[1:]
            entry_key = base_chain[0]
            entry_runs = nether_runs
    else:
        entry_runs = nether_runs

    if len(entry_runs) < 3 or len(nether_runs) < 3:
        return {
            "category_id": cat_id,
            "category_label": category.label,
            "feasible": False,
            "error": f"対象期間の到達ランが不足しています（ネザー:{len(nether_runs)}本）。期間を広げるか同期を実行してください。",
            "warnings": warnings,
            "current_pb_sec": current_pb,
            "target_sec": target_sec,
            "mode": mode,
            "splits": [],
            "stage_stats": [],
        }

    latest_run_idx = len(entry_runs) - 1

    # 2. OW distribution & automatic recency half-life selection (Prequential CV + 1-SE)
    ow_min_sec = 1 if (pre_1_16 or entry_key != "nether_in") else 15
    ow_max_sec = 3600 if (pre_1_16 or entry_key != "nether_in") else 1200
    ow_idxs: list[int] = []
    ow_vals: list[int] = []
    for i, r in enumerate(entry_runs):
        e_sec = float(r["splits"][entry_key])
        if ow_min_sec <= e_sec <= ow_max_sec:
            ow_idxs.append(i)
            ow_vals.append(round(e_sec))
    if not ow_vals:
        ow_idxs = list(range(len(entry_runs)))
        ow_vals = [max(1, round(float(r["splits"][entry_key]))) for r in entry_runs]

    if use_auto_recency:
        base_half_life = _select_recency_half_life([float(v) for v in ow_vals])
        ow_sample_ws, ow_half_life, ow_neff = _compute_stage_recency_weights(
            ow_idxs, latest_run_idx, base_half_life, min_neff=50.0
        )
        effective_start_date = _effective_window_start_date(
            entry_runs, ow_idxs, ow_sample_ws, coverage=0.90
        )
    else:
        base_half_life = float("inf")
        ow_half_life = float("inf")
        ow_sample_ws = [1.0] * len(ow_vals)
        ow_neff = float(len(ow_vals))
        effective_start_date = None

    ow_dist_weights = _build_dist_weights(ow_vals, ow_sample_ws)
    ow_mean_sec = _weighted_mean([float(v) for v in ow_vals], ow_sample_ws)

    # 3. Log-aligned active play time & entry generation cost
    run_dates = [r["date_only"] for r in entry_runs if r["date_only"]]
    log_start = None if use_auto_recency else start_date
    log_end = None if use_auto_recency else end_date
    if not use_auto_recency:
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

    lf_rows = conn.execute(
        f"SELECT file_date, COUNT(*) AS cnt, COALESCE(SUM(active_sec), 0) AS active_sec "
        f"FROM log_files WHERE {' AND '.join(lf_clauses)} "
        f"GROUP BY file_date ORDER BY file_date",
        lf_params,
    ).fetchall()
    log_files_cnt = sum(int(r["cnt"]) for r in lf_rows)
    tot_active_sec = sum(int(r["active_sec"]) for r in lf_rows)

    dated_logs: list[tuple[str, float]] = [
        (str(r["file_date"]), float(r["active_sec"]))
        for r in lf_rows
        if r["file_date"] and float(r["active_sec"]) > 0
    ]

    if tot_active_sec == 0:
        warnings.append(
            "ログのアクティブ時間が未集計です。正確なネザー生成コストを反映するため「今すぐ同期」を1回実行してください。"
        )

    # Pair only runs inside the log-covered date span against log active time (avoids legacy log-gap distortion)
    if dated_logs:
        log_min_date = dated_logs[0][0]
        log_max_date = dated_logs[-1][0]
        runs_by_date: dict[str, list[tuple[int, float]]] = {}
        dated_run_dates: list[str] = []
        dated_run_indices: list[int] = []
        for idx, r in enumerate(entry_runs):
            d = r["date_only"]
            if d:
                dated_run_dates.append(d)
                dated_run_indices.append(idx)
                if log_min_date <= d <= log_max_date:
                    post_sec = max(
                        0.0, min(max_post_sec, r["duration_sec"] - float(r["splits"][entry_key]))
                    )
                    runs_by_date.setdefault(d, []).append((idx, post_sec))

        w_active_sec = 0.0
        w_nethers = 0.0
        w_post_sec = 0.0
        for log_d, active_s in dated_logs:
            day_runs = runs_by_date.get(log_d)
            if day_runs:
                mid_idx = day_runs[len(day_runs) // 2][0]
                day_n = len(day_runs)
                day_post = sum(p for _, p in day_runs)
            else:
                pos = bisect.bisect_left(dated_run_dates, log_d)
                if pos >= len(dated_run_indices):
                    mid_idx = latest_run_idx
                else:
                    mid_idx = dated_run_indices[pos]
                day_n = 0
                day_post = 0.0
            w_day = (
                1.0
                if math.isinf(ow_half_life)
                else math.pow(0.5, max(0, latest_run_idx - mid_idx) / ow_half_life)
            )
            w_active_sec += w_day * active_s
            w_nethers += w_day * day_n
            w_post_sec += w_day * day_post

        if w_nethers > 0 and w_active_sec > w_post_sec:
            empirical_nether_cost = max(30.0, (w_active_sec - w_post_sec) / w_nethers)
            nph = w_nethers / (w_active_sec / 3600.0)
        elif w_nethers > 0 and w_active_sec > 0:
            empirical_nether_cost = max(60.0, ow_mean_sec)
            nph = w_nethers / (w_active_sec / 3600.0)
            warnings.append(
                "対象期間のログ時間とラン記録の対応が一部不足しているため、生成コストをOW実測平均から推定しています。"
            )
        else:
            empirical_nether_cost = max(60.0, ow_mean_sec)
            nph = (len(entry_runs) / (tot_active_sec / 3600.0)) if tot_active_sec > 0 else 0.0
    else:
        empirical_nether_cost = max(60.0, ow_mean_sec)
        nph = 0.0

    used_nether_cost = (
        max(10.0, float(nether_cost_override_sec))
        if nether_cost_override_sec is not None
        else empirical_nether_cost
    )

    # 4. Dynamically prune optional intermediate stages that lack enough samples
    #    Use filtered_runs (including nether-first runs in pre-1.16) for segment checks.
    seg_pool = filtered_runs if entry_key != "nether_in" else nether_runs
    active_chain: list[str] = [entry_key]
    rest_chain = base_chain[1:]
    for r_idx, st_key in enumerate(rest_chain):
        if st_key in OPTIONAL_INTERMEDIATE_STAGES:
            prev_key = active_chain[-1]
            remaining = rest_chain[r_idx + 1 :]
            next_targets = remaining[:2] if remaining else ["clear"]
            in_cnt = len(
                _extract_segment_durations(seg_pool, prev_key, st_key, max_sec=max_seg_sec)
            )
            out_cnt = max(
                (
                    len(
                        _extract_segment_durations(
                            seg_pool, st_key, nk, max_sec=max_seg_sec
                        )
                    )
                    for nk in next_targets
                ),
                default=0,
            )
            if in_cnt < 3 or out_cnt < 3:
                warnings.append(
                    f"「{STAGE_META[st_key]['label']}」は区間サンプル不足（前:{in_cnt} / 後:{out_cnt}）のため自動スキップしました。"
                )
                continue
        active_chain.append(st_key)

    # 5. Build DP stages with (optionally recency-weighted) empirical IGT distributions
    ow_vals_f = [float(v) for v in ow_vals]
    stages: list[DPStage] = []
    stage_stats: list[dict[str, Any]] = [
        {
            "from_key": "overworld",
            "to_key": entry_key,
            "label": f"OW → {STAGE_META[entry_key]['label']}",
            "count": len(ow_vals),
            "n_eff": round(ow_neff, 1),
            "min_sec": min(ow_vals),
            "p25_sec": round(_weighted_percentile(ow_vals_f, ow_sample_ws, 25)),
            "median_sec": round(_weighted_percentile(ow_vals_f, ow_sample_ws, 50)),
            "mean_sec": round(ow_mean_sec),
            "p75_sec": round(_weighted_percentile(ow_vals_f, ow_sample_ws, 75)),
            "p_surv": None,
            "fail_sec": None,
        }
    ]

    for idx in range(len(active_chain) - 1):
        curr_k = active_chain[idx]
        next_k = active_chain[idx + 1]
        stage_source = entry_runs if curr_k == "found_villager" else seg_pool
        # Prefer filtered runs; fall back to all_runs if late-game sample count is tiny
        seg_idxs, dist = _extract_segment_durations_with_indices(
            stage_source, curr_k, next_k, max_sec=max_seg_sec
        )
        used_fallback_all = False
        if len(dist) < 3 and len(all_runs) > len(stage_source):
            all_idxs, all_dist = _extract_segment_durations_with_indices(
                all_runs, curr_k, next_k, max_sec=max_seg_sec
            )
            if len(all_dist) > len(dist):
                seg_idxs, dist = all_idxs, all_dist
                used_fallback_all = True

        # Optional End fight max-time filter (e.g. zero-cycle <= 65s)
        if curr_k == "end_in" and next_k == "clear" and end_max_sec is not None:
            fast_pairs = [(i, d) for i, d in zip(seg_idxs, dist, strict=True) if d <= end_max_sec]
            if fast_pairs:
                seg_idxs = [i for i, _ in fast_pairs]
                dist = [d for _, d in fast_pairs]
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

        conv_source = all_runs if used_fallback_all else stage_source
        src_latest_idx = len(conv_source) - 1
        if use_auto_recency and not used_fallback_all:
            seg_ws, stage_h, stage_neff = _compute_stage_recency_weights(
                seg_idxs, src_latest_idx, base_half_life, min_neff=25.0
            )
        else:
            seg_ws = [1.0] * len(dist)
            stage_h = float("inf")
            stage_neff = float(len(dist))

        p_surv = (
            max(0.05, min(1.0, float(end_clear_rate)))
            if (curr_k == "end_in" and end_clear_rate is not None)
            else _compute_stage_conversion(
                conv_source,
                curr_k,
                next_k,
                latest_idx=src_latest_idx if use_auto_recency and not used_fallback_all else None,
                half_life=stage_h,
            )
        )
        fail_t = _compute_stage_fail_time(
            conv_source,
            curr_k,
            next_k,
            latest_idx=src_latest_idx if use_auto_recency and not used_fallback_all else None,
            half_life=stage_h,
            max_extra_sec=max_fail_extra,
            max_clip_sec=max_fail_clip,
        )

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
                dist_weights=_build_dist_weights(dist, seg_ws),
            )
        )
        dist_f = [float(v) for v in dist]
        stage_stats.append(
            {
                "from_key": curr_k,
                "to_key": next_k,
                "label": seg_label,
                "count": len(dist),
                "n_eff": round(stage_neff, 1),
                "min_sec": min(dist),
                "p25_sec": round(_weighted_percentile(dist_f, seg_ws, 25)),
                "median_sec": round(_weighted_percentile(dist_f, seg_ws, 50)),
                "mean_sec": round(_weighted_mean(dist_f, seg_ws)),
                "p75_sec": round(_weighted_percentile(dist_f, seg_ws, 75)),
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

    # 6. Solve Bellman optimal & selected sweet-spot policy
    opt_cuts = solve_bellman_optimal(
        stages, ow_vals, used_nether_cost, target_sec, ow_weights=ow_dist_weights
    )
    opt_ep, opt_et, opt_hrs = evaluate_policy(
        stages, ow_vals, used_nether_cost, target_sec, opt_cuts, ow_weights=ow_dist_weights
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
            ow_weights=ow_dist_weights,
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
            ow_weights=ow_dist_weights,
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
            ow_weights=ow_dist_weights,
        )

    # Enforce monotonic non-decreasing order
    prev_val = 0
    for st in stages:
        k = st.from_key
        pol[k] = max(prev_val, pol[k])
        prev_val = pol[k]

    pol_ep, pol_et, pol_hrs = evaluate_policy(
        stages, ow_vals, used_nether_cost, target_sec, pol, ow_weights=ow_dist_weights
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
            stages,
            ow_vals,
            used_nether_cost,
            target_sec,
            normalized_custom,
            ow_weights=ow_dist_weights,
        )
        custom_metrics = _format_metrics(c_ep, c_et, c_hrs, opt_hrs)

    # 7. Build output split table & exportable text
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

    dates = [r["date_only"] for r in entry_runs if r["date_only"]]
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
            "entry_stage": entry_key,
            "entry_stage_label": STAGE_META[entry_key]["label"],
            "entry_count": len(entry_runs),
            "nph": round(nph, 2),
            "empirical_nether_cost_sec": round(empirical_nether_cost, 1),
            "used_nether_cost_sec": round(used_nether_cost, 1),
            "total_runs_in_range": len(filtered_runs),
            "auto_recency": use_auto_recency,
            "half_life_runs": None if math.isinf(base_half_life) else round(base_half_life),
            "effective_n": round(ow_neff, 1),
            "effective_start_date": effective_start_date,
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
    auto_recency: bool | None = None,
    mode: PolicyMode = "best-real",
    end_clear_rate: float | None = None,
    end_max_sec: int | None = None,
    nether_cost_override_sec: float | None = None,
    custom_cutoffs: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Return SQLite-cached target splits if fresh for current sync, else compute & store."""
    has_manual_range = any(
        x is not None
        for x in (start_date, end_date, recent_runs, min_world_num, max_world_num)
    )
    use_auto = (not has_manual_range) if auto_recency is None else bool(auto_recency)
    synced_at = _get_category_synced_at(conn, category.id)
    cache_key = _build_cache_key(
        {
            "algo_v": 3,
            "mc_version": category.mc_version,
            "auto_recency": use_auto,
            "target_sec": target_sec,
            "start_date": None if use_auto else start_date,
            "end_date": None if use_auto else end_date,
            "recent_runs": None if use_auto else recent_runs,
            "min_world_num": None if use_auto else min_world_num,
            "max_world_num": None if use_auto else max_world_num,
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
        auto_recency=use_auto,
        mode=mode,
        end_clear_rate=end_clear_rate,
        end_max_sec=end_max_sec,
        nether_cost_override_sec=nether_cost_override_sec,
        custom_cutoffs=custom_cutoffs,
    )
    result["cached"] = False

    if result.get("feasible"):
        try:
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
        except sqlite3.OperationalError:
            # Skip cache write if another writer (e.g. startup sync) holds the lock
            pass
    return result


def prewarm_default_target_splits(
    conn: sqlite3.Connection, category: CategoryConfig
) -> None:
    """Invalidate stale cached calculations for category and precompute default view."""
    conn.execute(
        "DELETE FROM target_splits_cache WHERE category_id = ?",
        (category.id,),
    )
    get_or_calculate_target_splits(conn, category, auto_recency=True, mode="best-real")
