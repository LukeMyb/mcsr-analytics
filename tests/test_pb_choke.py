from __future__ import annotations

import json
from pathlib import Path

from mcsr_analytics.config import CategoryConfig
from mcsr_analytics.db import get_connection, init_db
from mcsr_analytics.services.activity import get_activity_report
from mcsr_analytics.services.pb_choke import (
    DEFAULT_END_THRESHOLD_SEC,
    DEFAULT_SH_TO_END_SEC,
    detect_pb_chokes,
)
from mcsr_analytics.services.run_reach import get_runs_report


def _insert_run(
    conn,
    category_id: str,
    world_num: int,
    date_only: str,
    duration_sec: float,
    splits: dict[str, float],
    *,
    status: str = "reset",
    outcome_short: str = "Reset",
    death_msg: str | None = None,
    rods_collected: int = 0,
    is_pb: int = 0,
) -> None:
    furthest = "overworld"
    for key in (
        "nether_in",
        "bastion_in",
        "fort_in",
        "first_rod",
        "blind",
        "sh_in",
        "end_in",
        "clear",
    ):
        if key in splits:
            furthest = key
    conn.execute(
        "INSERT INTO category_runs "
        "(category_id, world_num, world_name, date, date_only, epoch_ms, duration_sec, "
        "splits_json, furthest, status, outcome_short, death_msg, deaths, rods_collected, "
        "is_pb, source) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            category_id,
            world_num,
            f"Random Speedrun #{world_num}",
            date_only,
            date_only,
            0,
            duration_sec,
            json.dumps(splits),
            furthest,
            status,
            outcome_short,
            death_msg,
            1 if status == "death" else 0,
            rods_collected,
            is_pb,
            "record_json",
        ),
    )


def test_detect_pb_chokes_zero_cycle_median_and_edge_cases(tmp_path: Path) -> None:
    db_path = tmp_path / "cache.db"
    init_db(db_path)

    with get_connection(db_path) as conn:
        # 1) Initial PB: 15:00 (900s), zero-cycle end->clear = 50s, sh->end = 80s
        _insert_run(
            conn,
            "rsg",
            10,
            "2026-09-01",
            900.0,
            {"nether_in": 120.0, "fort_in": 350.0, "sh_in": 770.0, "end_in": 850.0, "clear": 900.0},
            status="clear",
            outcome_short="CLEAR",
            is_pb=1,
        )
        # 2) Another zero-cycle clear (new PB 14:00 = 840s): end->clear = 58s, sh->end = 100s
        #    -> zero-cycle median = 54.0s, sh->end median = 90.0s, sh_thr = 144.0s
        _insert_run(
            conn,
            "rsg",
            20,
            "2026-09-02",
            840.0,
            {"nether_in": 110.0, "fort_in": 320.0, "sh_in": 682.0, "end_in": 782.0, "clear": 840.0},
            status="clear",
            outcome_short="CLEAR",
            is_pb=1,
        )
        # 3) Non-zero-cycle slow clear (14:20 = 860s) that entered End at 12:50 (770s -> rem 70s >= 54s)
        #    -> should be flagged as END choke (non-PB clear included!)
        _insert_run(
            conn,
            "rsg",
            30,
            "2026-09-03",
            860.0,
            {"nether_in": 115.0, "fort_in": 330.0, "sh_in": 680.0, "end_in": 770.0, "clear": 860.0},
            status="clear",
            outcome_short="CLEAR",
        )
        # 4) End death with 100s left -> END choke
        _insert_run(
            conn,
            "rsg",
            40,
            "2026-09-04",
            800.0,
            {"nether_in": 100.0, "fort_in": 300.0, "sh_in": 650.0, "end_in": 740.0},
            status="death",
            outcome_short="×Dragon",
            death_msg="Player was slain by Ender Dragon",
        )
        # 5) End entry with only 20s left (820s vs 840s) -> NOT a choke (< 54s)
        _insert_run(
            conn,
            "rsg",
            50,
            "2026-09-05",
            835.0,
            {"nether_in": 120.0, "fort_in": 350.0, "sh_in": 730.0, "end_in": 820.0},
            status="reset",
        )
        # 6) SH choke: entered SH at 11:00 (660s -> rem 180s >= 144s), got lost & died in SH
        _insert_run(
            conn,
            "rsg",
            60,
            "2026-09-06",
            820.0,
            {"nether_in": 110.0, "fort_in": 310.0, "first_rod": 400.0, "sh_in": 660.0},
            status="death",
            outcome_short="×Silverfish",
            death_msg="Player was slain by Silverfish",
        )
        # 7) SH choke even though End was reached later too slow for PB:
        #    SH at 11:10 (670s -> rem 170s >= 144s), lost in SH, End at 13:50 (830s -> rem 10s < 54s)
        _insert_run(
            conn,
            "rsg",
            70,
            "2026-09-07",
            910.0,
            {"nether_in": 110.0, "fort_in": 300.0, "sh_in": 670.0, "end_in": 830.0, "clear": 910.0},
            status="clear",
            outcome_short="CLEAR",
        )
        # 8) Early accidental overworld SH without fortress/rods -> NOT a choke
        _insert_run(
            conn,
            "rsg",
            80,
            "2026-09-08",
            400.0,
            {"nether_in": 150.0, "blind": 220.0, "sh_in": 221.0},
            status="reset",
            rods_collected=0,
        )

        # Daily activity rows for Activity report integration check
        for idx, d in enumerate(
            ("2026-09-01", "2026-09-02", "2026-09-03", "2026-09-04", "2026-09-05", "2026-09-06", "2026-09-07", "2026-09-08"),
            start=1,
        ):
            conn.execute(
                "INSERT INTO category_daily_activity "
                "(category_id, date, weekday, resets, complemented, played, sessions, min_num, max_num, cumulative) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("rsg", d, idx % 7, 10, 0, 5, 1, idx * 10, idx * 10, idx * 10),
            )

        chokes, thresholds = detect_pb_chokes(conn, "rsg")

        assert thresholds["zero_cycle_count"] == 2
        assert thresholds["zero_cycle_fallback"] is False
        assert thresholds["end_threshold_sec"] == 54.0
        # sh->end samples: 80, 100, 90, 90, 90, 160 -> median = 90.0
        assert thresholds["sh_to_end_median_sec"] == 90.0
        assert thresholds["sh_threshold_sec"] == 144.0

        assert set(chokes.keys()) == {30, 40, 60, 70}
        assert chokes[30]["stage"] == "end_in"
        assert chokes[30]["status"] == "clear"
        assert chokes[30]["split_label"] == "12:50"
        assert chokes[30]["pb_at_time_label"] == "14:00"
        assert chokes[30]["remaining_label"] == "1:10"

        assert chokes[40]["stage"] == "end_in"
        assert chokes[40]["outcome_short"] == "×Dragon"

        assert chokes[60]["stage"] == "sh_in"
        assert chokes[60]["split_label"] == "11:00"

        assert chokes[70]["stage"] == "sh_in"
        assert chokes[70]["split_label"] == "11:10"

        cat = CategoryConfig(id="rsg", label="RSG", instance_dir=str(tmp_path))
        act = get_activity_report(conn, cat, granularity="daily")
        assert act["summary"]["pb_choke_total_count"] == 4
        assert act["summary"]["pb_choke_in_range_count"] == 4
        day3 = next(r for r in act["records"] if r["date"] == "2026-09-03")
        assert len(day3["chokes"]) == 1
        assert day3["chokes"][0]["stage"] == "end_in"

        act_m = get_activity_report(conn, cat, granularity="monthly")
        assert len(act_m["records"][0]["chokes"]) == 4

        runs_rep = get_runs_report(conn, cat)
        assert len(runs_rep["pb_chokes"]) == 4
        r60 = next(r for r in runs_rep["runs"] if r["world_num"] == 60)
        assert r60["is_pb_choke"] is True
        assert r60["pb_choke"]["stage"] == "sh_in"


def test_detect_pb_chokes_fallback_to_all_clear_median_when_no_zero_cycle(tmp_path: Path) -> None:
    db_path = tmp_path / "cache.db"
    init_db(db_path)

    with get_connection(db_path) as conn:
        # Two non-zero-cycle clears (end->clear = 170s, 210s -> median 190s; sh->end = 80s, 100s -> median 90s)
        _insert_run(
            conn,
            "hhh",
            100,
            "2026-09-17",
            2000.0,
            {"nether_in": 200.0, "fort_in": 600.0, "sh_in": 1750.0, "end_in": 1830.0, "clear": 2000.0},
            status="clear",
            outcome_short="CLEAR",
            is_pb=1,
        )
        _insert_run(
            conn,
            "hhh",
            110,
            "2026-09-18",
            2100.0,
            {"nether_in": 200.0, "fort_in": 600.0, "sh_in": 1790.0, "end_in": 1890.0, "clear": 2100.0},
            status="clear",
            outcome_short="CLEAR",
        )
        # End death with 100s left (< 190s all-clear median) -> NOT a choke in this category
        _insert_run(
            conn,
            "hhh",
            115,
            "2026-09-20",
            1950.0,
            {"nether_in": 200.0, "fort_in": 600.0, "sh_in": 1810.0, "end_in": 1900.0},
            status="death",
            outcome_short="×Explode",
        )
        # End death with 704s left (>= 190s) -> IS an end choke
        _insert_run(
            conn,
            "hhh",
            120,
            "2026-09-22",
            1547.0,
            {"nether_in": 200.0, "fort_in": 600.0, "sh_in": 1206.0, "end_in": 1296.0},
            status="death",
            outcome_short="×Explode",
        )

        chokes, thresholds = detect_pb_chokes(conn, "hhh")
        assert thresholds["zero_cycle_count"] == 0
        assert thresholds["all_end_clear_count"] == 2
        assert thresholds["end_threshold_source"] == "all_clear_median"
        assert thresholds["zero_cycle_fallback"] is True
        assert thresholds["end_threshold_sec"] == 190.0
        assert thresholds["sh_to_end_median_sec"] == 90.0
        assert thresholds["sh_threshold_sec"] == 280.0
        assert set(chokes.keys()) == {120}
        assert chokes[120]["stage"] == "end_in"
        assert chokes[120]["pb_at_time_sec"] == 2000.0


def test_detect_pb_chokes_empty_category(tmp_path: Path) -> None:
    db_path = tmp_path / "cache.db"
    init_db(db_path)

    with get_connection(db_path) as conn:
        chokes, thresholds = detect_pb_chokes(conn, "empty")
        assert chokes == {}
        assert thresholds["end_threshold_source"] == "default"
        assert thresholds["end_threshold_sec"] == DEFAULT_END_THRESHOLD_SEC
        assert thresholds["sh_to_end_median_sec"] == DEFAULT_SH_TO_END_SEC
