from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from mcsr_analytics.api import create_app
from mcsr_analytics.config import AppSettings, CategoryConfig, McsrConfig, save_config
from mcsr_analytics.db import get_connection, init_db
from mcsr_analytics.services.target_splits import (
    calculate_target_splits,
    get_or_calculate_target_splits,
    parse_mmss,
    prewarm_default_target_splits,
)


def _seed_synthetic_runs(db_path: Path, cat_id: str, include_blind: bool = True) -> None:
    init_db(db_path)
    with get_connection(db_path) as conn:
        # 20 hours of active log time
        conn.execute(
            "INSERT INTO log_files (category_id, filename, mtime, size, parsed_at, file_date, active_sec) "
            "VALUES (?, '2026-10-01-1.log.gz', 1, 100, '2026-10-01T12:00:00', '2026-10-01', 72000)",
            (cat_id,),
        )
        rows = []
        for i in range(1, 31):
            n = 150 + (i % 6) * 15
            b = n + 75 + (i % 5) * 10
            f = b + 200 + (i % 4) * 20
            rod = f + 60 + (i % 3) * 10
            bl = rod + 80 + (i % 4) * 10
            sh = bl + 110 + (i % 5) * 12
            end = sh + 50 + (i % 3) * 8
            clr = end + 55 + (i % 4) * 6

            splits: dict[str, float] = {"nether_in": float(n)}
            status = "reset"
            dur = float(n + 50)
            furthest = "nether_in"

            if i <= 20:
                splits["bastion_in"] = float(b)
                furthest = "bastion_in"
                dur = float(b + 80)
            if i <= 14:
                splits["fort_in"] = float(f)
                furthest = "fort_in"
                dur = float(f + 70)
            if i <= 12:
                splits["first_rod"] = float(rod)
                furthest = "first_rod"
                dur = float(rod + 60)
            if i <= 10 and include_blind:
                splits["blind"] = float(bl)
                furthest = "blind"
                dur = float(bl + 70)
            if i <= 8:
                splits["sh_in"] = float(sh)
                furthest = "sh_in"
                dur = float(sh + 40)
            if i <= 7:
                splits["end_in"] = float(end)
                furthest = "end_in"
                dur = float(end + 35)
            if i <= 5:
                splits["clear"] = float(clr)
                furthest = "clear"
                status = "clear"
                dur = float(clr)

            rows.append(
                (
                    cat_id,
                    i,
                    f"Random Speedrun #{i}",
                    "2026-10-01 12:00",
                    "2026-10-01",
                    1_790_000_000_000 + i * 1000,
                    dur,
                    json.dumps(splits),
                    furthest,
                    status,
                    "CLEAR" if status == "clear" else "Reset",
                    None,
                    0,
                    7 if i <= 10 else 0,
                    1 if i == 1 else 0,
                    "record_json",
                )
            )
        conn.executemany(
            "INSERT INTO category_runs "
            "(category_id, world_num, world_name, date, date_only, epoch_ms, duration_sec, "
            "splits_json, furthest, status, outcome_short, death_msg, deaths, rods_collected, is_pb, source) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )


def test_parse_mmss() -> None:
    assert parse_mmss("14:25") == 865
    assert parse_mmss("24m01s") == 1441


def test_target_splits_dp_and_whatif(tmp_path: Path) -> None:
    db_path = tmp_path / "cache.db"
    _seed_synthetic_runs(db_path, "rsg", include_blind=True)
    cat = CategoryConfig(id="rsg", label="RSG", instance_dir=str(tmp_path))

    with get_connection(db_path) as conn:
        res = calculate_target_splits(conn, cat, mode="best-real")

    assert res["feasible"] is True
    assert res["target_sec"] == res["current_pb_sec"] - 1
    assert res["metrics"]["hours_per_pb"] is not None
    assert 0 < res["metrics"]["efficiency_pct"] <= 100.0
    keys = [s["key"] for s in res["splits"]]
    assert keys == [
        "nether_in",
        "bastion_in",
        "fort_in",
        "first_rod",
        "blind",
        "sh_in",
        "end_in",
        "clear",
    ]
    # Monotonic non-decreasing
    times = [s["target_sec"] for s in res["splits"]]
    assert times == sorted(times)
    assert times[-1] == res["target_sec"]

    # What-if evaluation with tighter nether_in cutoff
    custom = {s["key"]: s["target_sec"] for s in res["splits"] if s["key"] != "clear"}
    custom["nether_in"] = max(60, custom["nether_in"] - 30)
    with get_connection(db_path) as conn:
        res_custom = calculate_target_splits(
            conn, cat, mode="best-real", custom_cutoffs=custom
        )
    assert res_custom["custom_metrics"] is not None
    assert res_custom["custom_metrics"]["efficiency_pct"] <= 100.0


def test_target_splits_skips_sparse_optional_stage_and_handles_infeasible(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "cache.db"
    _seed_synthetic_runs(db_path, "hhh", include_blind=False)
    cat = CategoryConfig(id="hhh", label="HHH", instance_dir=str(tmp_path))

    with get_connection(db_path) as conn:
        res = calculate_target_splits(conn, cat, mode="bellman-opt")
    assert res["feasible"] is True
    assert "blind" not in [s["key"] for s in res["splits"]]
    assert any("blind" in w for w in res["warnings"])

    # Infeasible target faster than SoB
    with get_connection(db_path) as conn:
        infeasible = calculate_target_splits(conn, cat, target_sec=120)
    assert infeasible["feasible"] is False
    assert "SoB" in infeasible["error"]


def test_v1_to_v2_db_migration(tmp_path: Path) -> None:
    db_path = tmp_path / "v1.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "CREATE TABLE log_files (category_id TEXT, filename TEXT, mtime INT, size INT, parsed_at TEXT, PRIMARY KEY (category_id, filename))"
    )
    conn.commit()
    conn.close()

    init_db(db_path)
    with get_connection(db_path) as c2:
        cols = {str(r["name"]) for r in c2.execute("PRAGMA table_info(log_files)")}
    assert {"file_date", "active_sec"}.issubset(cols)


def test_target_splits_api_endpoint(tmp_path: Path) -> None:
    db_path = tmp_path / "cache.db"
    _seed_synthetic_runs(db_path, "rsg", include_blind=True)
    cfg_path = tmp_path / "config.toml"
    cfg = McsrConfig(
        app=AppSettings(db_path=str(db_path)),
        categories=[CategoryConfig(id="rsg", label="RSG", instance_dir=str(tmp_path))],
    )
    save_config(cfg, cfg_path)

    client = TestClient(create_app(config_path=cfg_path, frontend_dist=tmp_path / "none"))
    r = client.post("/api/categories/rsg/target-splits", json={"mode": "best-real"})
    assert r.status_code == 200
    body = r.json()
    assert body["feasible"] is True
    assert "clear " in body["export_text"]

    # Test recent_runs and min_world_num filters + /pbs endpoint
    r_pbs = client.get("/api/categories/rsg/pbs")
    assert r_pbs.status_code == 200
    assert len(r_pbs.json()) == 1

    r_recent = client.get("/api/categories/rsg/runs?recent_runs=10")
    assert r_recent.status_code == 200
    assert len(r_recent.json()["runs"]) == 10

    r_world = client.get("/api/categories/rsg/runs?min_world_num=11&max_world_num=20")
    assert r_world.status_code == 200
    assert [x["world_num"] for x in r_world.json()["runs"]] == list(range(11, 21))

    r_ts_recent = client.post(
        "/api/categories/rsg/target-splits",
        json={"mode": "best-real", "recent_runs": 20},
    )
    assert r_ts_recent.status_code == 200
    assert r_ts_recent.json()["data_summary"]["nether_count"] == 20


def test_target_splits_sqlite_cache_and_prewarm(tmp_path: Path) -> None:
    db_path = tmp_path / "cache.db"
    _seed_synthetic_runs(db_path, "rsg", include_blind=True)
    cat = CategoryConfig(id="rsg", label="RSG", instance_dir=str(tmp_path))

    with get_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO category_sync_state (category_id, last_synced_at) VALUES (?, ?)",
            ("rsg", "2026-10-01T12:00:00"),
        )
        conn.commit()

        # First call computes & caches
        r1 = get_or_calculate_target_splits(conn, cat, mode="best-real")
        assert r1["feasible"] is True
        assert r1["cached"] is False

        # Second identical call hits SQLite cache
        r2 = get_or_calculate_target_splits(conn, cat, mode="best-real")
        assert r2["cached"] is True
        assert r2["splits"] == r1["splits"]
        assert r2["metrics"] == r1["metrics"]

        # Updating sync timestamp invalidates stale cache entries
        conn.execute(
            "UPDATE category_sync_state SET last_synced_at = ? WHERE category_id = ?",
            ("2026-10-02T12:00:00", "rsg"),
        )
        conn.commit()
        r3 = get_or_calculate_target_splits(conn, cat, mode="best-real")
        assert r3["cached"] is False

        # Prewarm populates cache cleanly
        conn.execute("DELETE FROM target_splits_cache")
        conn.commit()
        prewarm_default_target_splits(conn, cat)
        r4 = get_or_calculate_target_splits(conn, cat, mode="best-real")
        assert r4["cached"] is True


def test_target_splits_auto_recency_tracks_skill_improvement(tmp_path: Path) -> None:
    """When a player dramatically improves over time, auto recency should pick a finite half-life
    and produce faster weighted medians + lower hours/PB than uniform all-time weighting."""
    db_path = tmp_path / "drift.db"
    init_db(db_path)
    cat = CategoryConfig(id="rsg", label="RSG", instance_dir=str(tmp_path))

    with get_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO log_files (category_id, filename, mtime, size, parsed_at, file_date, active_sec) "
            "VALUES ('rsg', '2026-10-01-1.log.gz', 1, 100, '2026-10-01T12:00:00', '2026-10-01', 144000)"
        )
        rows = []
        for i in range(1, 161):
            # First 80 runs: slow beginner era; last 80 runs: much faster current skill
            slow = i <= 80
            n = (360 if slow else 140) + (i % 5) * 10
            b = n + (180 if slow else 70) + (i % 4) * 8
            f = b + (320 if slow else 160) + (i % 4) * 12
            rod = f + 35 + (i % 3) * 5
            bl = rod + (140 if slow else 75) + (i % 3) * 8
            sh = bl + (220 if slow else 110) + (i % 4) * 10
            end = sh + 50 + (i % 3) * 6
            clr = end + 60 + (i % 3) * 6

            splits: dict[str, float] = {"nether_in": float(n)}
            furthest = "nether_in"
            status = "reset"
            dur = float(n + 50)
            if i % 2 == 0:
                splits["bastion_in"] = float(b)
                furthest = "bastion_in"
                dur = float(b + 70)
            if i % 4 == 0:
                splits["fort_in"] = float(f)
                splits["first_rod"] = float(rod)
                furthest = "first_rod"
                dur = float(rod + 60)
            if i % 6 == 0:
                splits["blind"] = float(bl)
                splits["sh_in"] = float(sh)
                splits["end_in"] = float(end)
                furthest = "end_in"
                dur = float(end + 40)
            if i % 12 == 0:
                splits["clear"] = float(clr)
                furthest = "clear"
                status = "clear"
                dur = float(clr)

            day = "2026-06-01" if slow else "2026-10-01"
            rows.append(
                (
                    "rsg",
                    i,
                    f"Random Speedrun #{i}",
                    f"{day} 12:00",
                    day,
                    1_780_000_000_000 + i * 1000,
                    dur,
                    json.dumps(splits),
                    furthest,
                    status,
                    "CLEAR" if status == "clear" else "Reset",
                    None,
                    0,
                    7 if "first_rod" in splits else 0,
                    1 if i == 156 else 0,
                    "record_json",
                )
            )
        conn.executemany(
            "INSERT INTO category_runs "
            "(category_id, world_num, world_name, date, date_only, epoch_ms, duration_sec, "
            "splits_json, furthest, status, outcome_short, death_msg, deaths, rods_collected, is_pb, source) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        conn.commit()

        res_auto = calculate_target_splits(
            conn, cat, target_sec=820, auto_recency=True, mode="best-real"
        )
        res_unif = calculate_target_splits(
            conn, cat, target_sec=820, auto_recency=False, mode="best-real"
        )

    assert res_auto["feasible"] is True
    assert res_unif["feasible"] is True
    assert res_auto["data_summary"]["auto_recency"] is True
    assert res_auto["data_summary"]["half_life_runs"] is not None
    assert res_unif["data_summary"]["auto_recency"] is False
    # Auto recency must track the newer faster skill distribution
    assert res_auto["stage_stats"][0]["median_sec"] < res_unif["stage_stats"][0]["median_sec"]
    assert res_auto["metrics"]["hours_per_pb"] < res_unif["metrics"]["hours_per_pb"]



