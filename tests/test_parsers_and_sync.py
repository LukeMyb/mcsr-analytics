from __future__ import annotations

import gzip
import json
from datetime import datetime
from pathlib import Path

from mcsr_analytics.config import AppSettings, CategoryConfig, McsrConfig
from mcsr_analytics.db import get_connection
from mcsr_analytics.services.activity import get_activity_report
from mcsr_analytics.services.run_reach import get_runs_report
from mcsr_analytics.services.sync import sync_categories


def _make_record_json(
    *,
    world_name: str,
    date_iso: str,
    is_hardcore: bool = False,
    run_type: str = "random_seed",
    is_completed: bool = False,
    final_igt_ms: int = 300_000,
    timelines: list[dict[str, object]] | None = None,
) -> str:
    dt = datetime.fromisoformat(f"{date_iso}T12:00:00")
    payload = {
        "mc_version": "1.16.1",
        "world_name": world_name,
        "is_hardcore": is_hardcore,
        "run_type": run_type,
        "is_completed": is_completed,
        "final_igt": final_igt_ms,
        "retimed_igt": final_igt_ms,
        "date": int(dt.timestamp() * 1000),
        "timelines": timelines or [],
        "advancements": {},
        "stats": {
            "uuid": {
                "stats": {
                    "minecraft:picked_up": {"minecraft:blaze_rod": 7},
                    "minecraft:custom": {"minecraft:deaths": 0},
                }
            }
        },
        # Pad slightly so file size >= 2500 bytes (matching SpeedRunIGT files)
        "_padding": "x" * 2600,
    }
    return json.dumps(payload)


def test_sync_incremental_activity_and_reach(tmp_path: Path) -> None:
    rsg_inst = tmp_path / "instances" / "rsg" / ".minecraft"
    hhh_inst = tmp_path / "instances" / "hhh" / ".minecraft"
    records_dir = tmp_path / "records"
    pb_dir = tmp_path / "archives" / "rsg"

    (rsg_inst / "logs").mkdir(parents=True)
    (rsg_inst / "hermes" / "world_logs").mkdir(parents=True)
    (hhh_inst / "logs").mkdir(parents=True)
    records_dir.mkdir(parents=True)
    (pb_dir / "15m10s_2026-08-01").mkdir(parents=True)
    (pb_dir / "15m10s_2026-08-01" / "Random Speedrun #2.zip").write_bytes(b"zip")

    rsg_log = (
        '[10:00:00] [Render thread/INFO]: Creating "Random Speedrun #1"\n'
        '[10:00:05] [Render thread/INFO]: Creating "Random Speedrun #2"\n'
        "[10:00:10] [Server thread #2/INFO]: TestPlayer joined the game\n"
        "[10:02:00] [Server thread #2/INFO]: TestPlayer has made the advancement [We Need to Go Deeper]\n"
        '[10:16:00] [Render thread/INFO]: Creating "Random Speedrun #3"\n'
        "[10:16:05] [Server thread #3/INFO]: TestPlayer joined the game\n"
        "[10:18:00] [Server thread #3/INFO]: TestPlayer has made the advancement [We Need to Go Deeper]\n"
        "[10:19:00] [Server thread #3/INFO]: TestPlayer was slain by Piglin Brute\n"
        "[10:19:02] [Server thread #3/INFO]: TestPlayer left the game\n"
    )
    with gzip.open(rsg_inst / "logs" / "2026-08-01-1.log.gz", "wt", encoding="utf-8") as f:
        f.write(rsg_log)

    # Hermes complements missing world #4 on the same day
    hermes_ts = int(datetime.fromisoformat("2026-08-01T11:00:00").timestamp() * 1000)
    (rsg_inst / "hermes" / "world_logs" / "2026-08-01.log").write_text(
        json.dumps(
            {
                "type": "seedqueue_create",
                "time": hermes_ts,
                "world": {"path": "saves/Random Speedrun #4"},
            }
        )
        + "\n",
        encoding="utf-8",
    )

    # HHH log has its own Random Speedrun #2 (hardcore!) to test zero contamination
    hhh_log = (
        '[12:00:00] [Render thread/INFO]: Creating "Random Speedrun #2"\n'
        "[12:00:05] [Server thread #2/INFO]: TestPlayer joined the game\n"
    )
    with gzip.open(hhh_inst / "logs" / "2026-08-01-1.log.gz", "wt", encoding="utf-8") as f:
        f.write(hhh_log)

    # Global SpeedRunIGT records: one RSG clear (#2), one HHH hardcore run (#2)
    (records_dir / "rsg_w2.json").write_text(
        _make_record_json(
            world_name="Random Speedrun #2",
            date_iso="2026-08-01",
            is_hardcore=False,
            is_completed=True,
            final_igt_ms=910_000,
            timelines=[
                {"name": "enter_nether", "igt": 180_000},
                {"name": "enter_bastion", "igt": 250_000},
                {"name": "enter_fortress", "igt": 480_000},
                {"name": "nether_travel", "igt": 650_000},
                {"name": "enter_stronghold", "igt": 760_000},
                {"name": "enter_end", "igt": 840_000},
            ],
        ),
        encoding="utf-8",
    )
    (records_dir / "hhh_w2.json").write_text(
        _make_record_json(
            world_name="Random Speedrun #2",
            date_iso="2026-08-01",
            is_hardcore=True,
            is_completed=False,
            final_igt_ms=400_000,
            timelines=[{"name": "enter_nether", "igt": 200_000}],
        ),
        encoding="utf-8",
    )

    db_path = tmp_path / "data" / "cache.db"
    cfg = McsrConfig(
        app=AppSettings(
            player_name="TestPlayer",
            global_records_dir=str(records_dir),
            db_path=str(db_path),
        ),
        categories=[
            CategoryConfig(
                id="rsg",
                label="RSG",
                instance_dir=str(rsg_inst),
                pb_archive_dir=str(pb_dir),
                world_prefix="Random Speedrun",
                uses_seedqueue=True,
                hardcore_filter="exclude",
                records_filter_mode="log_matched",
            ),
            CategoryConfig(
                id="hhh",
                label="HHH",
                instance_dir=str(hhh_inst),
                world_prefix="Random Speedrun",
                uses_seedqueue=True,
                hardcore_filter="only",
                records_filter_mode="log_matched",
            ),
        ],
    )

    # First sync (parses everything)
    s1 = sync_categories(cfg)
    assert s1["global_records"]["parsed_files"] == 2
    rsg_res = next(c for c in s1["categories"] if c["category_id"] == "rsg")
    hhh_res = next(c for c in s1["categories"] if c["category_id"] == "hhh")

    assert rsg_res["activity"]["total_resets"] == 4  # 3 log + 1 hermes
    assert rsg_res["activity"]["hermes_complemented"] == 1
    assert rsg_res["activity"]["total_played"] == 2
    assert rsg_res["run_reach"]["runs_count"] == 2  # #2 clear (record_json) + #3 death (log_fallback)
    assert rsg_res["run_reach"]["stage_counts"]["clear"] == 1

    assert hhh_res["activity"]["total_resets"] == 1
    assert hhh_res["run_reach"]["runs_count"] == 1  # only hardcore #2
    assert hhh_res["run_reach"]["stage_counts"]["nether_in"] == 1
    assert hhh_res["run_reach"]["stage_counts"]["clear"] == 0

    # Verify query reports
    with get_connection(db_path) as conn:
        act = get_activity_report(conn, cfg.categories[0])
        assert act["summary"]["total_resets"] == 4
        assert act["summary"]["pb_total_count"] == 1

        runs = get_runs_report(conn, cfg.categories[0])
        assert len(runs["runs"]) == 2
        w2 = next(r for r in runs["runs"] if r["world_num"] == 2)
        w3 = next(r for r in runs["runs"] if r["world_num"] == 3)
        assert w2["is_pb"] is True
        assert w2["status"] == "clear"
        assert w3["status"] == "death"
        assert w3["outcome_short"] == "×Brute"

    # Second sync (incremental: 0 files re-parsed!)
    s2 = sync_categories(cfg)
    assert s2["global_records"]["parsed_files"] == 0
    assert s2["global_records"]["skipped_files"] == 2
    for c in s2["categories"]:
        assert c["logs"]["parsed_files"] == 0
        assert c["hermes"]["parsed_files"] == 0


def test_legacy_record_activity_estimation_and_mixed_month(tmp_path: Path) -> None:
    rsg_inst = tmp_path / "instances" / "rsg" / ".minecraft"
    records_dir = tmp_path / "records"
    pb_dir = tmp_path / "archives" / "rsg"

    (rsg_inst / "logs").mkdir(parents=True)
    records_dir.mkdir(parents=True)
    (pb_dir / "20m00s_2026-06-30").mkdir(parents=True)
    (pb_dir / "20m00s_2026-06-30" / "Random Speedrun #25.zip").write_bytes(b"zip")

    # Logs begin on 2026-07-03 at world #61
    rsg_log = (
        '[10:00:00] [Render thread/INFO]: Creating "Random Speedrun #61"\n'
        "[10:00:05] [Server thread #61/INFO]: TestPlayer joined the game\n"
        '[10:01:00] [Render thread/INFO]: Creating "Random Speedrun #62"\n'
    )
    with gzip.open(rsg_inst / "logs" / "2026-07-03-1.log.gz", "wt", encoding="utf-8") as f:
        f.write(rsg_log)

    # Pre-log records on 2026-06-30 (#10, #25) and 2026-07-02 (#40, #50, plus stray #5)
    # Plus hardcore #99 (excluded) and post-cutoff #61 (measured by log, not estimated)
    record_specs = [
        ("r_10.json", "Random Speedrun #10", "2026-06-30", False),
        ("r_25.json", "Random Speedrun #25", "2026-06-30", False),
        ("r_40.json", "Random Speedrun #40", "2026-07-02", False),
        ("r_50.json", "Random Speedrun #50", "2026-07-02", False),
        ("r_stray.json", "Random Speedrun #5", "2026-07-02", False),
        ("r_hc.json", "Random Speedrun #99", "2026-07-01", True),
        ("r_61.json", "Random Speedrun #61", "2026-07-03", False),
    ]
    for fname, wname, d_iso, is_hc in record_specs:
        (records_dir / fname).write_text(
            _make_record_json(
                world_name=wname,
                date_iso=d_iso,
                is_hardcore=is_hc,
                is_completed=False,
                final_igt_ms=120_000,
            ),
            encoding="utf-8",
        )

    db_path = tmp_path / "data" / "cache.db"
    cfg = McsrConfig(
        app=AppSettings(
            player_name="TestPlayer",
            global_records_dir=str(records_dir),
            db_path=str(db_path),
        ),
        categories=[
            CategoryConfig(
                id="rsg",
                label="RSG",
                instance_dir=str(rsg_inst),
                pb_archive_dir=str(pb_dir),
                world_prefix="Random Speedrun",
                uses_seedqueue=True,
                hardcore_filter="exclude",
                records_filter_mode="log_matched_with_legacy",
                legacy_before_date="2026-07-03",
            ),
        ],
    )

    sync_res = sync_categories(cfg)
    act_stats = sync_res["categories"][0]["activity"]
    assert act_stats["total_resets"] == 62
    assert act_stats["legacy_estimated"] == 60
    assert act_stats["total_played"] == 1
    assert act_stats["active_days"] == 3

    with get_connection(db_path) as conn:
        daily = get_activity_report(conn, cfg.categories[0], granularity="daily")
        s = daily["summary"]
        assert s["start_date"] == "2026-06-30"
        assert s["end_date"] == "2026-07-03"
        assert s["total_resets"] == 62
        assert s["measured_resets"] == 2
        assert s["legacy_estimated"] == 60
        assert s["total_played"] == 1
        # Play rate is computed only over measured resets (1 / 2 = 50.0%)
        assert s["play_rate_pct"] == 50.0
        assert s["pb_in_range_count"] == 1
        assert daily["pbs"][0]["in_log_range"] is True

        by_date = {r["date"]: r for r in daily["records"]}
        assert by_date["2026-06-30"]["resets"] == 25
        assert by_date["2026-06-30"]["estimated"] == 25
        assert by_date["2026-06-30"]["min_num"] == 1
        assert by_date["2026-06-30"]["max_num"] == 25
        assert by_date["2026-06-30"]["cumulative"] == 25
        assert len(by_date["2026-06-30"]["pbs"]) == 1

        assert by_date["2026-07-01"]["resets"] == 0
        assert by_date["2026-07-01"]["estimated"] == 0

        # 2026-07-02 gets (50 - 25) + 10 tail worlds (#51..#60) = 35
        assert by_date["2026-07-02"]["resets"] == 35
        assert by_date["2026-07-02"]["estimated"] == 35
        assert by_date["2026-07-02"]["min_num"] == 26
        assert by_date["2026-07-02"]["max_num"] == 60
        assert by_date["2026-07-02"]["cumulative"] == 60

        assert by_date["2026-07-03"]["resets"] == 2
        assert by_date["2026-07-03"]["estimated"] == 0
        assert by_date["2026-07-03"]["played"] == 1
        assert by_date["2026-07-03"]["cumulative"] == 62

        # Monthly aggregation preserves mixed estimated + measured breakdown
        monthly = get_activity_report(conn, cfg.categories[0], granularity="monthly")
        m_map = {r["date"]: r for r in monthly["records"]}
        assert m_map["2026-06"]["resets"] == 25
        assert m_map["2026-06"]["estimated"] == 25
        assert m_map["2026-07"]["resets"] == 37
        assert m_map["2026-07"]["estimated"] == 35
        assert m_map["2026-07"]["played"] == 1


def test_persistent_archive_survives_file_deletions_and_full_rescan(tmp_path: Path) -> None:
    import shutil

    rsg_inst = tmp_path / "instances" / "rsg" / ".minecraft"
    records_dir = tmp_path / "records"
    pb_dir = tmp_path / "archives" / "rsg"

    (rsg_inst / "logs").mkdir(parents=True)
    (rsg_inst / "hermes" / "world_logs").mkdir(parents=True)
    (rsg_inst / "config" / "mcsr" / "atum").mkdir(parents=True)
    records_dir.mkdir(parents=True)
    (pb_dir / "15m00s_2026-08-01").mkdir(parents=True)
    (pb_dir / "15m00s_2026-08-01" / "Random Speedrun #2.zip").write_bytes(b"zip")
    (rsg_inst / "config" / "mcsr" / "atum" / "rsg-attempts.txt").write_text("500", encoding="utf-8")

    # Log with #1, #2
    log_path = rsg_inst / "logs" / "2026-08-01-1.log.gz"
    with gzip.open(log_path, "wt", encoding="utf-8") as f:
        f.write(
            '[10:00:00] [Render thread/INFO]: Creating "Random Speedrun #1"\n'
            '[10:00:05] [Render thread/INFO]: Creating "Random Speedrun #2"\n'
            "[10:00:10] [Server thread #2/INFO]: TestPlayer joined the game\n"
        )

    # Hermes complements #3
    hermes_ts = int(datetime.fromisoformat("2026-08-01T11:00:00").timestamp() * 1000)
    hermes_path = rsg_inst / "hermes" / "world_logs" / "2026-08-01.log"
    hermes_path.write_text(
        json.dumps(
            {
                "type": "seedqueue_create",
                "time": hermes_ts,
                "world": {"path": "saves/Random Speedrun #3"},
            }
        )
        + "\n",
        encoding="utf-8",
    )

    # Global record for #2 (clear)
    rec_path = records_dir / "w2.json"
    rec_path.write_text(
        _make_record_json(
            world_name="Random Speedrun #2",
            date_iso="2026-08-01",
            is_completed=True,
            final_igt_ms=900_000,
            timelines=[{"name": "enter_nether", "igt": 120_000}],
        ),
        encoding="utf-8",
    )

    # Live save-only run #4 with hermes/play.log bastion enrichment (no global record!)
    save_dir = rsg_inst / "saves" / "Random Speedrun #4"
    (save_dir / "speedrunigt").mkdir(parents=True)
    (save_dir / "hermes").mkdir(parents=True)
    (save_dir / "speedrunigt" / "record.json").write_text(
        _make_record_json(
            world_name="Random Speedrun #4",
            date_iso="2026-08-01",
            is_completed=False,
            final_igt_ms=200_000,
            timelines=[{"name": "enter_nether", "igt": 100_000}],
        ),
        encoding="utf-8",
    )
    (save_dir / "hermes" / "play.log").write_text(
        json.dumps(
            {
                "type": "advancement",
                "speedrunigt": {"igt": 180_000},
                "data": {"id": "minecraft:nether/find_bastion"},
            }
        )
        + "\n",
        encoding="utf-8",
    )

    db_path = tmp_path / "data" / "cache.db"
    cfg = McsrConfig(
        app=AppSettings(
            player_name="TestPlayer",
            global_records_dir=str(records_dir),
            db_path=str(db_path),
        ),
        categories=[
            CategoryConfig(
                id="rsg",
                label="RSG",
                instance_dir=str(rsg_inst),
                pb_archive_dir=str(pb_dir),
                world_prefix="Random Speedrun",
                uses_seedqueue=True,
                hardcore_filter="exclude",
                records_filter_mode="log_matched",
            ),
        ],
    )

    # 1. Initial sync ingests everything
    s1 = sync_categories(cfg)
    c1 = s1["categories"][0]
    assert c1["activity"]["total_resets"] == 3
    assert c1["activity"]["total_played"] == 1
    assert c1["activity"]["pb_count"] == 1
    assert c1["run_reach"]["total_worlds"] == 500
    assert c1["run_reach"]["runs_count"] == 2  # #2 (record_json) + #4 (save)

    # 2. Delete ALL source files from disk (logs, hermes, records, saves, pb archive, atum)
    log_path.unlink()
    hermes_path.unlink()
    rec_path.unlink()
    shutil.rmtree(save_dir)
    shutil.rmtree(pb_dir)
    (rsg_inst / "config" / "mcsr" / "atum" / "rsg-attempts.txt").unlink()

    # 3. Incremental sync AND full_rescan must preserve every ingested datum!
    for full in (False, True):
        s_after = sync_categories(cfg, full_rescan=full)
        c_after = s_after["categories"][0]
        assert s_after["global_records"]["total_files"] == 1
        assert s_after["global_records"]["archived_files"] == 1
        assert c_after["logs"]["total_files"] == 1
        assert c_after["logs"]["archived_files"] == 1
        assert c_after["hermes"]["total_files"] == 1
        assert c_after["hermes"]["archived_files"] == 1
        assert c_after["activity"]["total_resets"] == 3
        assert c_after["activity"]["total_played"] == 1
        assert c_after["activity"]["hermes_complemented"] == 1
        assert c_after["activity"]["pb_count"] == 1
        assert c_after["run_reach"]["total_worlds"] == 500
        assert c_after["run_reach"]["runs_count"] == 2

    with get_connection(db_path) as conn:
        runs = get_runs_report(conn, cfg.categories[0])
        r4 = next(r for r in runs["runs"] if r["world_num"] == 4)
        assert r4["source"] == "save"
        assert "bastion_in" in r4["splits"]
        act = get_activity_report(conn, cfg.categories[0])
        assert act["summary"]["total_resets"] == 3
        assert act["summary"]["pb_total_count"] == 1


def test_latest_log_overwrite_without_rotation_is_archived(tmp_path: Path) -> None:
    import os

    rsg_inst = tmp_path / "instances" / "rsg" / ".minecraft"
    (rsg_inst / "logs").mkdir(parents=True)
    db_path = tmp_path / "data" / "cache.db"
    cfg = McsrConfig(
        app=AppSettings(player_name="TestPlayer", db_path=str(db_path)),
        categories=[
            CategoryConfig(
                id="rsg",
                label="RSG",
                instance_dir=str(rsg_inst),
                world_prefix="Random Speedrun",
                uses_seedqueue=True,
                records_filter_mode="log_matched",
            )
        ],
    )

    latest = rsg_inst / "logs" / "latest.log"
    latest.write_text(
        '[10:00:00] [Render thread/INFO]: Creating "Random Speedrun #10"\n'
        '[10:00:05] [Render thread/INFO]: Creating "Random Speedrun #11"\n',
        encoding="utf-8",
    )
    os.utime(latest, (1_785_600_000, 1_785_600_000))
    s1 = sync_categories(cfg)
    assert s1["categories"][0]["activity"]["total_resets"] == 2

    # Crash overwrite: latest.log replaced with #12, #13 without creating a .log.gz!
    latest.write_text(
        '[11:00:00] [Render thread/INFO]: Creating "Random Speedrun #12"\n'
        '[11:00:05] [Render thread/INFO]: Creating "Random Speedrun #13"\n',
        encoding="utf-8",
    )
    os.utime(latest, (1_785_603_600, 1_785_603_600))
    s2 = sync_categories(cfg)
    assert s2["categories"][0]["activity"]["total_resets"] == 4
    assert s2["categories"][0]["logs"]["archived_files"] == 1

    # Normal rotation: #12, #13 moved into .log.gz and new latest.log has #14
    with gzip.open(rsg_inst / "logs" / "2026-08-01-1.log.gz", "wt", encoding="utf-8") as f:
        f.write(
            '[11:00:00] [Render thread/INFO]: Creating "Random Speedrun #12"\n'
            '[11:00:05] [Render thread/INFO]: Creating "Random Speedrun #13"\n'
        )
    latest.write_text(
        '[12:00:00] [Render thread/INFO]: Creating "Random Speedrun #14"\n',
        encoding="utf-8",
    )
    os.utime(latest, (1_785_607_200, 1_785_607_200))
    s3 = sync_categories(cfg)
    assert s3["categories"][0]["activity"]["total_resets"] == 5
    # Normal rotation must NOT create an extra archived latest snapshot
    assert s3["categories"][0]["logs"]["archived_files"] == 1
