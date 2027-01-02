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
    mc_version: str = "1.16.1",
    is_hardcore: bool = False,
    run_type: str = "random_seed",
    is_completed: bool = False,
    final_igt_ms: int = 300_000,
    timelines: list[dict[str, object]] | None = None,
) -> str:
    dt = datetime.fromisoformat(f"{date_iso}T12:00:00")
    payload = {
        "mc_version": mc_version,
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


def test_scan_pb_archives_versioned_prefix_hours_and_unzipped_world(tmp_path: Path) -> None:
    from mcsr_analytics.parsers.pb_archives import scan_pb_archives

    pb_dir = tmp_path / "archives" / "1.15.2" / "rsg"
    (pb_dir / "rsg-1.15.2_1h24m39s_2026-12-25").mkdir(parents=True)
    d2 = pb_dir / "rsg-1.15.2_44m09s_2026-12-26" / "submit"
    d2.mkdir(parents=True)
    (d2 / "Random Speedrun #2419.zip").write_bytes(b"zip")
    d3 = pb_dir / "rsg-1.15.2_32m42s_2026-12-28"
    (d3 / "choke").mkdir(parents=True)
    (d3 / "choke" / "Random Speedrun #9999.zip").write_bytes(b"zip")
    (d3 / "submit" / "Random Speedrun #4517").mkdir(parents=True)

    pbs = scan_pb_archives(pb_dir)
    assert [(p["date"], p["time_str"], p["time_label"], p["time_sec"], p["world_num"]) for p in pbs] == [
        ("2026-12-25", "1h24m39s", "1:24:39", 5079, None),
        ("2026-12-26", "44m09s", "44:09", 2649, 2419),
        ("2026-12-28", "32m42s", "32:42", 1962, 4517),
    ]


def test_activity_pb_fallback_without_archive_and_merge_dedup(tmp_path: Path) -> None:
    inst = tmp_path / "instances" / "rsg1152" / ".minecraft"
    records_dir = tmp_path / "records"
    (inst / "logs").mkdir(parents=True)
    records_dir.mkdir(parents=True)

    with gzip.open(inst / "logs" / "2026-12-25-1.log.gz", "wt", encoding="utf-8") as f:
        f.write(
            '[22:00:00] [Render thread/INFO]: Creating "Random Speedrun #1836"\n'
            "[22:00:05] [Server thread #1836/INFO]: TestPlayer joined the game\n"
        )
    with gzip.open(inst / "logs" / "2026-12-26-1.log.gz", "wt", encoding="utf-8") as f:
        f.write(
            '[01:00:00] [Render thread/INFO]: Creating "Random Speedrun #2419"\n'
            "[01:00:05] [Server thread #2419/INFO]: TestPlayer joined the game\n"
        )

    (records_dir / "w1836.json").write_text(
        _make_record_json(
            world_name="Random Speedrun #1836",
            date_iso="2026-12-25",
            mc_version="1.15.2",
            is_completed=True,
            final_igt_ms=5_079_140,
            timelines=[{"name": "enter_nether", "igt": 180_000}],
        ),
        encoding="utf-8",
    )
    (records_dir / "w2419.json").write_text(
        _make_record_json(
            world_name="Random Speedrun #2419",
            date_iso="2026-12-26",
            mc_version="1.15.2",
            is_completed=True,
            final_igt_ms=2_649_550,
            timelines=[{"name": "enter_nether", "igt": 150_000}],
        ),
        encoding="utf-8",
    )

    db_path = tmp_path / "data" / "cache.db"
    cat = CategoryConfig(
        id="rsg-1.15.2",
        label="RSG(1.15.2)",
        instance_dir=str(inst),
        pb_archive_dir=None,
        mc_version="1.15.2",
        world_prefix="Random Speedrun",
        uses_seedqueue=True,
        records_filter_mode="log_matched",
    )
    cfg = McsrConfig(
        app=AppSettings(
            player_name="TestPlayer",
            global_records_dir=str(records_dir),
            db_path=str(db_path),
        ),
        categories=[cat],
    )

    # 1. Without any PB archive directory, PBs fall back to category_runs
    s1 = sync_categories(cfg)
    assert s1["categories"][0]["activity"]["pb_count"] == 2
    with get_connection(db_path) as conn:
        act = get_activity_report(conn, cat)
    assert [(p["date"], p["time_label"], p["world_num"], p["source"]) for p in act["pbs"]] == [
        ("2026-12-25", "1:24:39", 1836, "run"),
        ("2026-12-26", "44:09", 2419, "run"),
    ]
    assert act["summary"]["current_pb"]["time_label"] == "44:09"
    assert [r["pbs"][0]["time_label"] for r in act["records"] if r["pbs"]] == ["1:24:39", "44:09"]

    # 2. Partial archive: dedupes #1836 (even when archive lacks world_num), enriches world_num,
    #    keeps unarchived #2419 as run fallback
    pb_dir = tmp_path / "archives" / "1.15.2" / "rsg"
    (pb_dir / "rsg-1.15.2_1h24m39s_2026-12-25").mkdir(parents=True)
    cat_with_arch = cat.model_copy(update={"pb_archive_dir": str(pb_dir)})
    cfg_with_arch = McsrConfig(app=cfg.app, categories=[cat_with_arch])
    s2 = sync_categories(cfg_with_arch)
    assert s2["categories"][0]["activity"]["pb_count"] == 2
    with get_connection(db_path) as conn:
        act2 = get_activity_report(conn, cat_with_arch)
    assert [(p["date"], p["time_label"], p["world_num"], p["source"]) for p in act2["pbs"]] == [
        ("2026-12-25", "1:24:39", 1836, "archive"),
        ("2026-12-26", "44:09", 2419, "run"),
    ]

    # 3. Faster earlier archive PB suppresses slower pseudo-PB runs
    (pb_dir / "rsg-1.15.2_20m00s_2026-12-20").mkdir(parents=True)
    s3 = sync_categories(cfg_with_arch)
    assert s3["categories"][0]["activity"]["pb_count"] == 2
    with get_connection(db_path) as conn:
        act3 = get_activity_report(conn, cat_with_arch)
    assert [(p["date"], p["time_label"], p["source"]) for p in act3["pbs"]] == [
        ("2026-12-20", "20:00", "archive"),
        ("2026-12-25", "1:24:39", "archive"),
    ]


def test_cross_category_exclusive_ownership_prevents_contamination(
    tmp_path: Path,
) -> None:
    rsg_inst = tmp_path / "instances" / "rsg2" / ".minecraft"
    hhh_inst = tmp_path / "instances" / "hhh2" / ".minecraft"
    records_dir = tmp_path / "records"
    (rsg_inst / "logs").mkdir(parents=True)
    (hhh_inst / "logs").mkdir(parents=True)
    records_dir.mkdir(parents=True)

    # RSG 1.15.2: plays & clears #4517 on 2026-12-28; also joins & instant-resets #3793 on 2026-12-26 (no nether)
    with gzip.open(rsg_inst / "logs" / "2026-12-26-1.log.gz", "wt", encoding="utf-8") as f:
        f.write(
            '[10:00:00] [Render thread/INFO]: Creating "Random Speedrun #3793"\n'
            "[10:00:02] [Server thread #3793/INFO]: TestPlayer joined the game\n"
        )
    with gzip.open(rsg_inst / "logs" / "2026-12-28-1.log.gz", "wt", encoding="utf-8") as f:
        f.write(
            '[22:40:00] [Render thread/INFO]: Creating "Random Speedrun #4517"\n'
            "[22:40:05] [Server thread #4517/INFO]: TestPlayer joined the game\n"
            "[22:52:00] [Server thread #4517/INFO]: TestPlayer has made the advancement [We Need to Go Deeper]\n"
            "[23:12:47] [Server thread #4517/INFO]: TestPlayer has made the advancement [Free the End]\n"
        )

    # HHH 1.15.2: unjoined #4517 on 2026-12-26, deep run #3793 on 2026-12-26, clear #8604 on 2026-12-28
    with gzip.open(hhh_inst / "logs" / "2026-12-26-1.log.gz", "wt", encoding="utf-8") as f:
        f.write(
            '[15:00:00] [Render thread/INFO]: Creating "Random Speedrun #3793"\n'
            "[15:00:05] [Server thread #3793/INFO]: TestPlayer joined the game\n"
            "[15:08:00] [Server thread #3793/INFO]: TestPlayer has made the advancement [We Need to Go Deeper]\n"
            "[15:43:00] [Server thread #3793/INFO]: TestPlayer has made the advancement [The End?]\n"
            '[16:00:00] [Render thread/INFO]: Creating "Random Speedrun #4517"\n'
        )
    with gzip.open(hhh_inst / "logs" / "2026-12-28-1.log.gz", "wt", encoding="utf-8") as f:
        f.write(
            '[18:00:00] [Render thread/INFO]: Creating "Random Speedrun #8604"\n'
            "[18:00:05] [Server thread #8604/INFO]: TestPlayer joined the game\n"
            "[18:30:00] [Server thread #8604/INFO]: TestPlayer has made the advancement [We Need to Go Deeper]\n"
        )

    # Global records:
    # - #4517 (RSG clear, is_hardcore=0, 2026-12-28)
    # - #3793 (HHH non-completed run, is_hardcore=0 as produced by half-heart-hardcore, 2026-12-26)
    # - #8604 (HHH clear, is_hardcore=1, 2026-12-28)
    (records_dir / "rsg_4517.json").write_text(
        _make_record_json(
            world_name="Random Speedrun #4517",
            date_iso="2026-12-28",
            mc_version="1.15.2",
            is_hardcore=False,
            is_completed=True,
            final_igt_ms=1_962_140,
            timelines=[{"name": "enter_nether", "igt": 720_000}],
        ),
        encoding="utf-8",
    )
    (records_dir / "hhh_3793.json").write_text(
        _make_record_json(
            world_name="Random Speedrun #3793",
            date_iso="2026-12-26",
            mc_version="1.15.2",
            is_hardcore=False,
            is_completed=False,
            final_igt_ms=2_686_000,
            timelines=[
                {"name": "enter_nether", "igt": 480_000},
                {"name": "enter_end", "igt": 2_580_000},
            ],
        ),
        encoding="utf-8",
    )
    (records_dir / "hhh_8604.json").write_text(
        _make_record_json(
            world_name="Random Speedrun #8604",
            date_iso="2026-12-28",
            mc_version="1.15.2",
            is_hardcore=True,
            is_completed=True,
            final_igt_ms=3_693_690,
            timelines=[{"name": "enter_nether", "igt": 1_800_000}],
        ),
        encoding="utf-8",
    )

    db_path = tmp_path / "data" / "cache.db"
    rsg_cat = CategoryConfig(
        id="rsg-1.15.2",
        label="RSG(1.15.2)",
        instance_dir=str(rsg_inst),
        mc_version="1.15.2",
        hardcore_filter="exclude",
        records_filter_mode="log_matched",
    )
    # Even if user misconfigures hhh-1.15.2 with hardcore_filter="exclude", RSG #4517 must NOT leak in
    hhh_misconfigured = CategoryConfig(
        id="hhh-1.15.2",
        label="HHH(1.15.2)",
        instance_dir=str(hhh_inst),
        mc_version="1.15.2",
        hardcore_filter="exclude",
        records_filter_mode="log_matched",
    )
    cfg1 = McsrConfig(
        app=AppSettings(
            player_name="TestPlayer",
            global_records_dir=str(records_dir),
            db_path=str(db_path),
        ),
        categories=[rsg_cat, hhh_misconfigured],
    )
    sync_categories(cfg1)
    with get_connection(db_path) as conn:
        rsg_runs1 = get_runs_report(conn, rsg_cat)["runs"]
        hhh_runs1 = get_runs_report(conn, hhh_misconfigured)["runs"]
    # RSG gets ONLY #4517 (not HHH's #3793 even though RSG also touched #3793 on same day)
    assert [r["world_num"] for r in rsg_runs1] == [4517]
    # HHH does NOT get RSG's #4517 clear!
    assert 4517 not in [r["world_num"] for r in hhh_runs1]

    # With recommended hardcore_filter="any" for HHH Mod, HHH gets both #3793 (record_json) and #8604 (clear)
    # while RSG still gets only #4517.
    hhh_any = hhh_misconfigured.model_copy(update={"hardcore_filter": "any"})
    cfg2 = McsrConfig(app=cfg1.app, categories=[rsg_cat, hhh_any])
    sync_categories(cfg2)
    with get_connection(db_path) as conn:
        rsg_runs2 = get_runs_report(conn, rsg_cat)["runs"]
        hhh_runs2 = get_runs_report(conn, hhh_any)["runs"]
    assert [(r["world_num"], r["source"]) for r in rsg_runs2] == [(4517, "record_json")]
    assert [(r["world_num"], r["status"], r["source"]) for r in hhh_runs2] == [
        (3793, "reset", "record_json"),
        (8604, "clear", "record_json"),
    ]


def test_1_15_2_profile_stages_and_village_runs(tmp_path: Path) -> None:
    inst = tmp_path / "instances" / "rsg2" / ".minecraft"
    records_dir = tmp_path / "records"
    (inst / "logs").mkdir(parents=True)
    records_dir.mkdir(parents=True)

    with gzip.open(inst / "logs" / "2026-12-28-1.log.gz", "wt", encoding="utf-8") as f:
        f.write(
            '[10:00:00] [Render thread/INFO]: Creating "Random Speedrun #10"\n'
            "[10:00:02] [Server thread #10/INFO]: TestPlayer joined the game\n"
            '[10:10:00] [Render thread/INFO]: Creating "Random Speedrun #11"\n'
            "[10:10:02] [Server thread #11/INFO]: TestPlayer joined the game\n"
        )

    # #10: Village-only reset (never reached nether) -> kept in 1.15.2 Run Reach
    (records_dir / "w10.json").write_text(
        _make_record_json(
            world_name="Random Speedrun #10",
            date_iso="2026-12-28",
            mc_version="1.15.2",
            is_completed=False,
            final_igt_ms=420_000,
            timelines=[{"name": "found_villager", "igt": 90_000}],
        ),
        encoding="utf-8",
    )
    # #11: Full 1.15.2 clear with found_villager, nether_travel_home, crafted_ender_eye
    (records_dir / "w11.json").write_text(
        _make_record_json(
            world_name="Random Speedrun #11",
            date_iso="2026-12-28",
            mc_version="1.15.2",
            is_completed=True,
            final_igt_ms=1_962_000,
            timelines=[
                {"name": "found_villager", "igt": 65_000},
                {"name": "enter_nether", "igt": 716_000},
                {"name": "enter_fortress", "igt": 747_000},
                {"name": "nether_travel", "igt": 926_000},
                {"name": "nether_travel_home", "igt": 926_000},
                {"name": "crafted_ender_eye", "igt": 1_451_000},
                {"name": "enter_stronghold", "igt": 1_788_000},
                {"name": "enter_end", "igt": 1_866_000},
            ],
        ),
        encoding="utf-8",
    )

    db_path = tmp_path / "data" / "cache.db"
    cat = CategoryConfig(
        id="rsg-1.15.2",
        label="RSG(1.15.2)",
        instance_dir=str(inst),
        mc_version="1.15.2",
        world_prefix="Random Speedrun",
        uses_seedqueue=True,
        records_filter_mode="log_matched",
        keep_overworld_runs=False,
    )
    cfg = McsrConfig(
        app=AppSettings(
            player_name="TestPlayer",
            global_records_dir=str(records_dir),
            db_path=str(db_path),
        ),
        categories=[cat],
    )
    sync_categories(cfg)

    with get_connection(db_path) as conn:
        rep = get_runs_report(conn, cat)

    stage_keys = [s["key"] for s in rep["stages"]]
    assert stage_keys == [
        "overworld",
        "found_villager",
        "nether_in",
        "fort_in",
        "nether_travel",
        "crafted_ender_eye",
        "sh_in",
        "end_in",
        "clear",
    ]
    assert "bastion_in" not in stage_keys
    assert "first_rod" not in stage_keys

    assert [r["world_num"] for r in rep["runs"]] == [10, 11]
    r10 = rep["runs"][0]
    r11 = rep["runs"][1]
    assert r10["furthest"] == "found_villager"
    assert set(r11["splits"].keys()) == {
        "found_villager",
        "nether_in",
        "fort_in",
        "nether_travel",
        "crafted_ender_eye",
        "sh_in",
        "end_in",
        "clear",
    }
    vill_stat = next(s for s in rep["reach_stats"] if s["key"] == "found_villager")
    assert vill_stat["count"] == 2
    assert vill_stat["pct_of_nether"] is None


def test_world_number_normalization_mid_history_jump_and_revert(tmp_path: Path) -> None:
    """Mid-history counter jump (e.g. cloned instance) + later revert aligns to continuous IDs."""
    inst = tmp_path / "instances" / "hhh" / ".minecraft"
    (inst / "logs").mkdir(parents=True)
    (inst / "hermes" / "world_logs").mkdir(parents=True)
    (inst / "config" / "mcsr" / "atum").mkdir(parents=True)
    (inst / "config" / "mcsr" / "atum" / "rsg-attempts.txt").write_text("30", encoding="utf-8")

    # Epoch 0: 2026-09-26 -> #1..#10 (run on #5)
    with gzip.open(inst / "logs" / "2026-09-26-1.log.gz", "wt", encoding="utf-8") as f:
        for w in range(1, 11):
            f.write(f'[10:00:{w:02d}] [Render thread/INFO]: Creating "Random Speedrun #{w}"\n')
        f.write("[10:01:00] [Server thread #5/INFO]: TestPlayer joined the game\n")
        f.write("[10:03:00] [Server thread #5/INFO]: TestPlayer has made the advancement [We Need to Go Deeper]\n")

    # Epoch 1 (jumped +9990): 2026-10-26 (#10001..#10005) & 2026-12-10-1 (#10006..#10010, run on #10008)
    with gzip.open(inst / "logs" / "2026-10-26-1.log.gz", "wt", encoding="utf-8") as f:
        for w in range(10001, 10006):
            f.write(f'[10:00:{w - 10000:02d}] [Render thread/INFO]: Creating "Random Speedrun #{w}"\n')
    with gzip.open(inst / "logs" / "2026-12-10-1.log.gz", "wt", encoding="utf-8") as f:
        for w in range(10006, 10011):
            f.write(f'[10:00:{w - 10000:02d}] [Render thread/INFO]: Creating "Random Speedrun #{w}"\n')
        f.write("[10:01:00] [Server thread #10008/INFO]: TestPlayer joined the game\n")
        f.write("[10:03:00] [Server thread #10008/INFO]: TestPlayer has made the advancement [We Need to Go Deeper]\n")

    # Hermes duplicate of jumped #10008 on 2026-12-10 must deduplicate after normalization
    h_ts = int(datetime.fromisoformat("2026-12-10T10:01:00").timestamp() * 1000)
    (inst / "hermes" / "world_logs" / f"worlds_{h_ts}.log").write_text(
        json.dumps(
            {
                "type": "seedqueue_create",
                "time": h_ts,
                "world": {"path": "saves/Random Speedrun #10008"},
            }
        )
        + "\n",
        encoding="utf-8",
    )

    # Epoch 2 (reverted same day 2026-12-10-2): #21..#30 (run on #25)
    with gzip.open(inst / "logs" / "2026-12-10-2.log.gz", "wt", encoding="utf-8") as f:
        for w in range(21, 31):
            f.write(f'[15:00:{w - 20:02d}] [Render thread/INFO]: Creating "Random Speedrun #{w}"\n')
        f.write("[15:01:00] [Server thread #25/INFO]: TestPlayer joined the game\n")
        f.write("[15:03:00] [Server thread #25/INFO]: TestPlayer has made the advancement [We Need to Go Deeper]\n")

    db_path = tmp_path / "data" / "cache.db"
    cat = CategoryConfig(
        id="hhh",
        label="HHH",
        instance_dir=str(inst),
        world_prefix="Random Speedrun",
        uses_seedqueue=True,
        hardcore_filter="only",
        records_filter_mode="log_matched",
    )
    cfg = McsrConfig(
        app=AppSettings(player_name="TestPlayer", db_path=str(db_path)),
        categories=[cat],
    )
    res = sync_categories(cfg)
    c_res = res["categories"][0]

    assert c_res["activity"]["total_resets"] == 30
    assert c_res["activity"]["hermes_complemented"] == 0
    assert c_res["run_reach"]["total_worlds"] == 30
    assert c_res["run_reach"]["max_log_wid"] == 30

    with get_connection(db_path) as conn:
        act = get_activity_report(conn, cat)
        by_date = {r["date"]: r for r in act["records"]}
        assert (by_date["2026-09-26"]["min_num"], by_date["2026-09-26"]["max_num"]) == (1, 10)
        assert (by_date["2026-10-26"]["min_num"], by_date["2026-10-26"]["max_num"]) == (11, 15)
        assert (by_date["2026-12-10"]["min_num"], by_date["2026-12-10"]["max_num"]) == (16, 30)

        runs = get_runs_report(conn, cat)
        assert runs["total_worlds"] == 30
        assert [(r["world_num"], r["world_name"]) for r in runs["runs"]] == [
            (5, "Random Speedrun #5"),
            (18, "Random Speedrun #18 (元 #10008)"),
            (25, "Random Speedrun #25"),
        ]


def test_world_number_normalization_initial_offset_fix_and_future_overlap(
    tmp_path: Path,
) -> None:
    """Fixing an inherited initial offset via rsg-attempts.txt normalizes history & prevents future collisions."""
    inst = tmp_path / "instances" / "hhh2" / ".minecraft"
    records_dir = tmp_path / "records"
    pb_dir = tmp_path / "archives" / "hhh2"
    (inst / "logs").mkdir(parents=True)
    (inst / "config" / "mcsr" / "atum").mkdir(parents=True)
    records_dir.mkdir(parents=True)
    (pb_dir / "hhh-1.15.2_1h01m33s_2026-12-28").mkdir(parents=True)
    (
        pb_dir
        / "hhh-1.15.2_1h01m33s_2026-12-28"
        / "Random Speedrun #2600.zip"
    ).write_bytes(b"zip")

    # Initial inherited offset (+2510): raw #2511..#2610 (100 worlds), PB clear on raw #2600
    with gzip.open(inst / "logs" / "2026-12-28-1.log.gz", "wt", encoding="utf-8") as f:
        for w in range(2511, 2611):
            f.write(f'[10:00:00] [Render thread/INFO]: Creating "Random Speedrun #{w}"\n')
        f.write("[10:01:00] [Server thread #2600/INFO]: TestPlayer joined the game\n")
        f.write("[10:15:00] [Server thread #2600/INFO]: TestPlayer has made the advancement [We Need to Go Deeper]\n")

    (records_dir / "old_2600.json").write_text(
        _make_record_json(
            world_name="Random Speedrun #2600",
            date_iso="2026-12-28",
            mc_version="1.15.2",
            is_hardcore=True,
            is_completed=True,
            final_igt_ms=3_693_000,
            timelines=[{"name": "enter_nether", "igt": 840_000}],
        ),
        encoding="utf-8",
    )

    atum_file = inst / "config" / "mcsr" / "atum" / "rsg-attempts.txt"
    atum_file.write_text("2610", encoding="utf-8")

    db_path = tmp_path / "data" / "cache.db"
    cat = CategoryConfig(
        id="hhh-1.15.2",
        label="HHH(1.15.2)",
        instance_dir=str(inst),
        pb_archive_dir=str(pb_dir),
        mc_version="1.15.2",
        world_prefix="Random Speedrun",
        uses_seedqueue=True,
        hardcore_filter="only",
        records_filter_mode="log_matched",
    )
    cfg = McsrConfig(
        app=AppSettings(
            player_name="TestPlayer",
            global_records_dir=str(records_dir),
            db_path=str(db_path),
        ),
        categories=[cat],
    )

    # 1. Before editing rsg-attempts.txt: raw values as-is
    s1 = sync_categories(cfg)
    assert s1["categories"][0]["run_reach"]["total_worlds"] == 2610

    # 2. Rewrite rsg-attempts.txt from 2610 -> 100 (actual count) BEFORE any new session
    atum_file.write_text("100", encoding="utf-8")
    s2 = sync_categories(cfg)
    c2 = s2["categories"][0]
    assert c2["activity"]["total_resets"] == 100
    assert c2["run_reach"]["total_worlds"] == 100
    assert c2["run_reach"]["atum_attempts"] == 100

    with get_connection(db_path) as conn:
        act2 = get_activity_report(conn, cat)
        assert act2["records"][0]["min_num"] == 1
        assert act2["records"][0]["max_num"] == 100
        assert act2["pbs"][0]["world_num"] == 90

        runs2 = get_runs_report(conn, cat)
        assert runs2["total_worlds"] == 100
        assert [(r["world_num"], r["world_name"]) for r in runs2["runs"]] == [
            (90, "Random Speedrun #90 (元 #2600)")
        ]

    # 3. Later session starts at #101 and reaches #2605 (overlapping old raw #2511..#2605!)
    #    including a brand-new clear on raw #2600!
    with gzip.open(inst / "logs" / "2027-01-05-1.log.gz", "wt", encoding="utf-8") as f:
        for w in range(101, 2606):
            f.write(f'[10:00:00] [Render thread/INFO]: Creating "Random Speedrun #{w}"\n')
        f.write("[11:00:00] [Server thread #2600/INFO]: TestPlayer joined the game\n")
        f.write("[11:10:00] [Server thread #2600/INFO]: TestPlayer has made the advancement [We Need to Go Deeper]\n")
    (records_dir / "new_2600.json").write_text(
        _make_record_json(
            world_name="Random Speedrun #2600",
            date_iso="2027-01-05",
            mc_version="1.15.2",
            is_hardcore=True,
            is_completed=True,
            final_igt_ms=2_400_000,
            timelines=[{"name": "enter_nether", "igt": 600_000}],
        ),
        encoding="utf-8",
    )
    atum_file.write_text("2605", encoding="utf-8")

    s3 = sync_categories(cfg)
    c3 = s3["categories"][0]
    # All 100 old worlds + 2505 new worlds counted with ZERO dropped resets!
    assert c3["activity"]["total_resets"] == 2605
    assert c3["run_reach"]["total_worlds"] == 2605

    with get_connection(db_path) as conn:
        runs3 = get_runs_report(conn, cat)
        assert [(r["world_num"], r["world_name"], r["is_pb"]) for r in runs3["runs"]] == [
            (90, "Random Speedrun #90 (元 #2600)", True),
            (2600, "Random Speedrun #2600", True),
        ]


def test_world_number_normalization_preserves_legitimate_missing_log_gap(
    tmp_path: Path,
) -> None:
    """A forward gap from a deleted log (without any backward revert) must NOT be shifted."""
    inst = tmp_path / "instances" / "rsg" / ".minecraft"
    (inst / "logs").mkdir(parents=True)
    (inst / "config" / "mcsr" / "atum").mkdir(parents=True)
    (inst / "config" / "mcsr" / "atum" / "rsg-attempts.txt").write_text("520", encoding="utf-8")

    with gzip.open(inst / "logs" / "2026-08-01-1.log.gz", "wt", encoding="utf-8") as f:
        for w in range(1, 101):
            f.write(f'[10:00:00] [Render thread/INFO]: Creating "Random Speedrun #{w}"\n')
    with gzip.open(inst / "logs" / "2026-08-05-1.log.gz", "wt", encoding="utf-8") as f:
        for w in range(501, 521):
            f.write(f'[10:00:00] [Render thread/INFO]: Creating "Random Speedrun #{w}"\n')
        f.write("[10:01:00] [Server thread #510/INFO]: TestPlayer joined the game\n")
        f.write("[10:03:00] [Server thread #510/INFO]: TestPlayer has made the advancement [We Need to Go Deeper]\n")

    db_path = tmp_path / "data" / "cache.db"
    cat = CategoryConfig(
        id="rsg",
        label="RSG",
        instance_dir=str(inst),
        world_prefix="Random Speedrun",
        uses_seedqueue=True,
        records_filter_mode="log_matched",
    )
    cfg = McsrConfig(
        app=AppSettings(player_name="TestPlayer", db_path=str(db_path)),
        categories=[cat],
    )
    res = sync_categories(cfg)
    assert res["categories"][0]["activity"]["total_resets"] == 120
    assert res["categories"][0]["run_reach"]["total_worlds"] == 520

    with get_connection(db_path) as conn:
        runs = get_runs_report(conn, cat)
        assert [(r["world_num"], r["world_name"]) for r in runs["runs"]] == [
            (510, "Random Speedrun #510")
        ]

