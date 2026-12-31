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
