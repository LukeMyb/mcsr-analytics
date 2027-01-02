"""Automatic world-number normalization for inherited / reverted Atum attempt counters.

When a Minecraft instance is cloned from another category (inheriting its
``rsg-attempts.txt``) and later corrected downward, raw world numbers in historical
logs can either jump forward and later drop back (e.g. #26,123 -> #195,347..#201,872
-> #32,650) or start with an initial offset before dropping back (e.g. #2,511..#8,622
followed by ``rsg-attempts.txt = 6112`` and subsequent worlds starting at #6,113).

This module detects such displaced chronological segments from immutable raw DB tables
(``log_world_events``, ``log_files``, ``hermes_world_events``) plus the current Atum
counter, and computes per-segment offsets so materialized views (daily activity,
run reach, PBs, PB chokes, target splits, and total_worlds) remain monotonic,
collision-free, and aligned with actual reset counts.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

from mcsr_analytics.config import CategoryConfig
from mcsr_analytics.parsers.logs import _sort_key_filename
from mcsr_analytics.parsers.records import read_atum_attempts

# Ignore tiny overlap/flush jitter (<= 5 worlds across restart, < 50 worlds for live Atum lag)
_MIN_BACKWARD_DROP = 6
_MIN_ATUM_CORRECTION_DROP = 50


@dataclass(frozen=True)
class WorldSegment:
    """A chronologically contiguous run of raw world numbers sharing one offset."""

    index: int
    filenames: frozenset[str]
    min_sort_key: tuple[str, int, str]
    max_sort_key: tuple[str, int, str]
    start_date: str
    end_date: str
    raw_min: int
    raw_max: int
    count: int
    offset: int
    min_mtime: int
    max_mtime: int

    @property
    def norm_min(self) -> int:
        return self.raw_min + self.offset

    @property
    def norm_max(self) -> int:
        return self.raw_max + self.offset


def format_normalized_world_name(prefix: str, raw_w: int, norm_w: int) -> str:
    """Format a display world name, noting the original raw number when shifted."""
    if norm_w != raw_w:
        return f"{prefix} #{norm_w} (元 #{raw_w})"
    return f"{prefix} #{norm_w}"


def resolve_effective_atum_attempts(
    conn: sqlite3.Connection,
    category: CategoryConfig,
    live_atum_attempts: int | None = None,
) -> int:
    """Return on-disk Atum attempts if present, else fall back to cached DB value.

    Trusts a positive on-disk value directly (rather than latching ``max`` with the
    previous cached value) so manual downward corrections of ``rsg-attempts.txt``
    take effect immediately while deleted-file archives still retain their last value.
    """
    live = (
        read_atum_attempts(category)
        if live_atum_attempts is None
        else int(live_atum_attempts)
    )
    if live > 0:
        return live
    row = conn.execute(
        "SELECT atum_attempts FROM category_sync_state WHERE category_id = ?",
        (category.id,),
    ).fetchone()
    return int(row["atum_attempts"]) if row and row["atum_attempts"] else 0


class WorldNumberNormalizer:
    """Maps raw world numbers in logs, Hermes, records, saves, and PB archives."""

    def __init__(self, segments: list[WorldSegment]) -> None:
        self.segments: tuple[WorldSegment, ...] = tuple(segments)
        self._by_filename: dict[str, WorldSegment] = {}
        for seg in self.segments:
            for fn in seg.filenames:
                self._by_filename[fn] = seg
        self.has_adjustments: bool = any(s.offset != 0 for s in self.segments)

    def map_log_world(
        self,
        filename: str,
        raw_w: int,
        *,
        is_creation: bool = False,
        event_date: str | None = None,
    ) -> int:
        """Map a raw world number occurring in ``filename`` to its normalized number."""
        if not self.has_adjustments:
            return raw_w

        seg = self._by_filename.get(filename)
        if seg is not None:
            if is_creation or (seg.raw_min <= raw_w <= seg.raw_max):
                return raw_w + seg.offset
            # Non-creation reference to a world outside this segment's creation range
            # (e.g. re-opening an older world): search preceding segments newest-first.
            for prev in reversed(self.segments[: seg.index]):
                if prev.raw_min <= raw_w <= prev.raw_max:
                    return raw_w + prev.offset
            return raw_w + seg.offset

        # Log file with no creation events of its own: find latest segment at/before it
        fkey = _sort_key_filename(filename)
        for prev in reversed(self.segments):
            if prev.min_sort_key <= fkey and prev.raw_min <= raw_w <= prev.raw_max:
                return raw_w + prev.offset

        return self.map_dated_world(event_date, raw_w)

    def map_dated_world(
        self,
        event_date: str | None,
        raw_w: int,
        *,
        date_ms: int | None = None,
    ) -> int:
        """Map a raw world number from Hermes, global_records, saves, or PB archives."""
        if not self.has_adjustments:
            return raw_w

        candidates = [s for s in self.segments if s.raw_min <= raw_w <= s.raw_max]
        if not candidates:
            return raw_w
        if len(candidates) == 1:
            return raw_w + candidates[0].offset

        # Multiple segments cover the same raw_w (e.g. after a counter reset overlaps
        # an earlier shifted range): disambiguate using date / timestamp.
        if event_date:
            exact = [s for s in candidates if s.start_date <= event_date <= s.end_date]
            if len(exact) == 1:
                return raw_w + exact[0].offset
            if len(exact) > 1:
                return raw_w + self._pick_by_timestamp(exact, date_ms).offset

            # Midnight rollover tolerance (+-1 day)
            try:
                d_ev = date.fromisoformat(event_date[:10])
                d_prev = (d_ev - timedelta(days=1)).isoformat()
                d_next = (d_ev + timedelta(days=1)).isoformat()
                near = [
                    s
                    for s in candidates
                    if not (s.end_date < d_prev or s.start_date > d_next)
                ]
                if len(near) == 1:
                    return raw_w + near[0].offset
                if len(near) > 1:
                    return raw_w + self._pick_by_timestamp(near, date_ms).offset
            except ValueError:
                pass

            # Fallback: segment whose date interval is closest to event_date
            best = min(
                candidates,
                key=lambda s: _date_interval_distance(event_date[:10], s.start_date, s.end_date),
            )
            return raw_w + best.offset

        return raw_w + self._pick_by_timestamp(candidates, date_ms).offset

    @staticmethod
    def _pick_by_timestamp(
        candidates: list[WorldSegment], date_ms: int | None
    ) -> WorldSegment:
        if date_ms and date_ms > 0:
            ts_sec = date_ms / 1000.0
            return min(
                candidates,
                key=lambda s: (
                    0.0
                    if s.min_mtime <= ts_sec <= s.max_mtime
                    else min(abs(ts_sec - s.min_mtime), abs(ts_sec - s.max_mtime))
                ),
            )
        return candidates[-1]


def _date_interval_distance(target_iso: str, start_iso: str, end_iso: str) -> int:
    try:
        dt = date.fromisoformat(target_iso)
        ds = date.fromisoformat(start_iso)
        de = date.fromisoformat(end_iso)
    except ValueError:
        return 10**9
    if ds <= dt <= de:
        return 0
    return (ds - dt).days if dt < ds else (dt - de).days


def build_world_normalizer(
    conn: sqlite3.Connection,
    category: CategoryConfig,
    *,
    live_atum_attempts: int | None = None,
) -> WorldNumberNormalizer:
    """Detect displaced world-number segments for ``category`` from SQLite logs/Hermes."""
    cat_id = category.id
    file_rows = conn.execute(
        "SELECT lwe.filename, MIN(lwe.world_num) AS min_w, MAX(lwe.world_num) AS max_w, "
        "COUNT(DISTINCT lwe.world_num) AS cnt, "
        "MIN(lwe.created_date) AS min_d, MAX(lwe.created_date) AS max_d, "
        "COALESCE(lf.mtime, 0) AS mtime "
        "FROM log_world_events lwe "
        "LEFT JOIN log_files lf "
        "  ON lf.category_id = lwe.category_id AND lf.filename = lwe.filename "
        "WHERE lwe.category_id = ? AND lwe.created_date IS NOT NULL "
        "GROUP BY lwe.filename",
        (cat_id,),
    ).fetchall()

    if not file_rows:
        return WorldNumberNormalizer([])

    files_sorted = sorted(
        (
            {
                "filename": str(r["filename"]),
                "sort_key": _sort_key_filename(str(r["filename"])),
                "min_w": int(r["min_w"]),
                "max_w": int(r["max_w"]),
                "cnt": int(r["cnt"]),
                "min_d": str(r["min_d"]),
                "max_d": str(r["max_d"]),
                "mtime": int(r["mtime"] or 0),
            }
            for r in file_rows
        ),
        key=lambda x: x["sort_key"],
    )

    hermes_worlds: set[int] = {
        int(r["world_num"])
        for r in conn.execute(
            "SELECT DISTINCT world_num FROM hermes_world_events WHERE category_id = ?",
            (cat_id,),
        )
    }

    # 1. Partition chronological log files into contiguous raw-number segments.
    raw_groups: list[list[dict[str, object]]] = [[files_sorted[0]]]
    seg_max_w = int(files_sorted[0]["max_w"])

    for f in files_sorted[1:]:
        f_min = int(f["min_w"])
        f_max = int(f["max_w"])
        is_backward = (f_min <= seg_max_w - _MIN_BACKWARD_DROP) or (f_max <= seg_max_w)
        is_unfilled_forward = False
        if not is_backward and f_min > seg_max_w + 1:
            gap = f_min - seg_max_w - 1
            hermes_fill = (
                sum(1 for w in hermes_worlds if seg_max_w < w < f_min)
                if hermes_worlds
                else 0
            )
            if hermes_fill < gap * 0.5:
                is_unfilled_forward = True

        if is_backward or is_unfilled_forward:
            raw_groups.append([f])
            seg_max_w = f_max
        else:
            raw_groups[-1].append(f)
            seg_max_w = max(seg_max_w, f_max)

    seg_meta: list[dict[str, object]] = []
    for grp in raw_groups:
        seg_meta.append(
            {
                "filenames": frozenset(str(x["filename"]) for x in grp),
                "min_sort_key": grp[0]["sort_key"],
                "max_sort_key": grp[-1]["sort_key"],
                "start_date": min(str(x["min_d"]) for x in grp),
                "end_date": max(str(x["max_d"]) for x in grp),
                "raw_min": min(int(x["min_w"]) for x in grp),
                "raw_max": max(int(x["max_w"]) for x in grp),
                "count": sum(int(x["cnt"]) for x in grp),
                "min_mtime": min(int(x["mtime"]) for x in grp),
                "max_mtime": max(int(x["mtime"]) for x in grp),
            }
        )

    k = len(seg_meta)
    offsets = [0] * k

    # 2. Check live/cached Atum downward correction on the trailing segment
    # (e.g. hhh-1.15.2 started at #2,511..#8,622 and rsg-attempts.txt was fixed to 6112).
    eff_atum = resolve_effective_atum_attempts(
        conn, category, live_atum_attempts=live_atum_attempts
    )
    last = seg_meta[-1]
    last_raw_min = int(last["raw_min"])
    last_raw_max = int(last["raw_max"])
    if 0 < eff_atum <= last_raw_max - _MIN_ATUM_CORRECTION_DROP:
        cand_offset = eff_atum - last_raw_max
        cand_norm_min = last_raw_min + cand_offset
        first_raw_min = int(seg_meta[0]["raw_min"])
        if cand_norm_min >= 1:
            is_initial_offset_fix = (
                category.records_filter_mode != "log_matched_with_legacy"
                and 1 <= first_raw_min + cand_offset <= 10
            )
            is_trailing_jump_fix = (
                k >= 2
                and last_raw_min - int(seg_meta[-2]["raw_max"]) >= _MIN_ATUM_CORRECTION_DROP
            )
            if is_initial_offset_fix or is_trailing_jump_fix:
                offsets[-1] = cand_offset

    # 3. Resolve inter-segment backward jumps from right to left.
    for j in range(k - 1, 0, -1):
        next_norm_min = int(seg_meta[j]["raw_min"]) + offsets[j]
        prev_raw_min = int(seg_meta[j - 1]["raw_min"])
        prev_raw_max = int(seg_meta[j - 1]["raw_max"])
        prev_norm_max = prev_raw_max + offsets[j - 1]

        if prev_norm_max < next_norm_min:
            continue

        # If segment j was itself shifted downward and segment j-1 belonged to the
        # same displaced epoch (monotonically before j in raw space), reuse j's offset
        # to preserve any real missing-log gap between j-1 and j.
        if (
            offsets[j] < 0
            and prev_raw_max < int(seg_meta[j]["raw_min"])
            and prev_raw_min + offsets[j] >= 1
        ):
            offsets[j - 1] = offsets[j]
            continue

        # Otherwise snap segment j-1's end right before segment j's normalized start.
        cand_offset = (next_norm_min - 1) - prev_raw_max
        if prev_raw_min + cand_offset >= 1:
            offsets[j - 1] = cand_offset

    segments = [
        WorldSegment(
            index=idx,
            filenames=m["filenames"],  # type: ignore[arg-type]
            min_sort_key=m["min_sort_key"],  # type: ignore[arg-type]
            max_sort_key=m["max_sort_key"],  # type: ignore[arg-type]
            start_date=str(m["start_date"]),
            end_date=str(m["end_date"]),
            raw_min=int(m["raw_min"]),
            raw_max=int(m["raw_max"]),
            count=int(m["count"]),
            offset=offsets[idx],
            min_mtime=int(m["min_mtime"]),
            max_mtime=int(m["max_mtime"]),
        )
        for idx, m in enumerate(seg_meta)
    ]
    return WorldNumberNormalizer(segments)
