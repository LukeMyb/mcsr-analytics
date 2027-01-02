from __future__ import annotations

import gzip
import json
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient

from mcsr_analytics.api import create_app
from mcsr_analytics.cli import build_parser
from mcsr_analytics.config import AppSettings, CategoryConfig, McsrConfig, save_config


def _setup_test_env(tmp_path: Path) -> tuple[Path, Path]:
    inst = tmp_path / "instances" / "rsg" / ".minecraft"
    (inst / "logs").mkdir(parents=True)
    records_dir = tmp_path / "records"
    records_dir.mkdir(parents=True)

    log_text = (
        '[10:00:00] [Render thread/INFO]: Creating "Random Speedrun #1"\n'
        "[10:00:05] [Server thread #1/INFO]: ApiPlayer joined the game\n"
        "[10:02:00] [Server thread #1/INFO]: ApiPlayer has made the advancement [We Need to Go Deeper]\n"
        '[10:05:00] [Render thread/INFO]: Creating "Random Speedrun #2"\n'
    )
    with gzip.open(inst / "logs" / "2026-09-01-1.log.gz", "wt", encoding="utf-8") as f:
        f.write(log_text)

    dt_ms = int(datetime.fromisoformat("2026-09-01T10:00:00").timestamp() * 1000)
    (records_dir / "w1.json").write_text(
        json.dumps(
            {
                "mc_version": "1.16.1",
                "world_name": "Random Speedrun #1",
                "is_hardcore": False,
                "run_type": "random_seed",
                "is_completed": True,
                "final_igt": 800_000,
                "retimed_igt": 800_000,
                "date": dt_ms,
                "timelines": [
                    {"name": "enter_nether", "igt": 120_000},
                    {"name": "enter_stronghold", "igt": 600_000},
                    {"name": "enter_end", "igt": 700_000},
                ],
                "advancements": {},
                "_padding": "x" * 2600,
            }
        ),
        encoding="utf-8",
    )

    cfg_path = tmp_path / "config.toml"
    db_path = tmp_path / "data" / "cache.db"
    cfg = McsrConfig(
        app=AppSettings(
            player_name="ApiPlayer",
            global_records_dir=str(records_dir),
            db_path=str(db_path),
        ),
        categories=[
            CategoryConfig(
                id="rsg",
                label="RSG",
                instance_dir=str(inst),
                world_prefix="Random Speedrun",
                uses_seedqueue=True,
                hardcore_filter="exclude",
                records_filter_mode="log_matched",
            )
        ],
    )
    save_config(cfg, cfg_path)
    return cfg_path, inst


def test_api_health_sync_and_reports(tmp_path: Path) -> None:
    cfg_path, _inst = _setup_test_env(tmp_path)
    client = TestClient(create_app(config_path=cfg_path, frontend_dist=tmp_path / "no-dist"))

    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    health_body = r_health.json()
    assert health_body["categories_count"] == 1
    assert health_body["syncing"] is False
    assert health_body["sync_seq"] == 0

    r_sync = client.post("/api/sync", json={"category_ids": ["rsg"]})
    assert r_sync.status_code == 200
    assert r_sync.json()["categories"][0]["activity"]["total_resets"] == 2

    r_act = client.get("/api/categories/rsg/activity?granularity=daily")
    assert r_act.status_code == 200
    act = r_act.json()
    assert act["summary"]["total_resets"] == 2
    assert len(act["records"]) == 1

    r_act_w = client.get("/api/categories/rsg/activity?granularity=weekly")
    assert r_act_w.status_code == 200
    assert len(r_act_w.json()["records"]) == 1

    r_runs = client.get("/api/categories/rsg/runs")
    assert r_runs.status_code == 200
    runs_data = r_runs.json()
    assert runs_data["total_runs"] == 1
    assert runs_data["runs"][0]["status"] == "clear"
    assert runs_data["runs"][0]["is_pb"] is True

    r_bad_stage = client.get("/api/categories/rsg/runs?min_stage=bogus")
    assert r_bad_stage.status_code == 400


def test_api_category_crud_and_path_validation(tmp_path: Path) -> None:
    cfg_path, inst = _setup_test_env(tmp_path)
    client = TestClient(create_app(config_path=cfg_path, frontend_dist=tmp_path / "no-dist"))

    # Path validation
    r_val = client.post(
        "/api/categories/validate-path",
        json={"instance_dir": str(inst), "pb_archive_dir": None},
    )
    assert r_val.status_code == 200
    assert r_val.json()["logs_dir"]["exists"] is True

    # Create category
    new_cat = {
        "id": "custom_cat",
        "label": "Custom",
        "instance_dir": str(inst),
        "world_prefix": "Random Speedrun",
        "uses_seedqueue": True,
        "run_type": "random_seed",
        "mc_version": "1.16.1",
        "hardcore_filter": "any",
        "records_filter_mode": "log_matched",
        "keep_overworld_runs": False,
    }
    r_create = client.post("/api/categories", json=new_cat)
    assert r_create.status_code == 201
    assert r_create.json()["id"] == "custom_cat"

    # Duplicate returns 409
    assert client.post("/api/categories", json=new_cat).status_code == 409

    # Update category
    updated_cat = {**new_cat, "label": "Custom Updated"}
    r_upd = client.put("/api/categories/custom_cat", json=updated_cat)
    assert r_upd.status_code == 200
    assert r_upd.json()["label"] == "Custom Updated"

    # List reflects both
    r_list = client.get("/api/categories")
    assert [c["id"] for c in r_list.json()] == ["rsg", "custom_cat"]

    # Delete category
    r_del = client.delete("/api/categories/custom_cat")
    assert r_del.status_code == 200
    assert client.delete("/api/categories/custom_cat").status_code == 404
    assert [c["id"] for c in client.get("/api/categories").json()] == ["rsg"]

    # Category ID containing dots (e.g. versioned categories)
    dotted_cat = {**new_cat, "id": "rsg-1.15.2", "label": "RSG(1.15.2)", "mc_version": "1.15.2"}
    r_dot_create = client.post("/api/categories", json=dotted_cat)
    assert r_dot_create.status_code == 201
    assert r_dot_create.json()["id"] == "rsg-1.15.2"

    r_dot_upd = client.put(
        "/api/categories/rsg-1.15.2",
        json={**dotted_cat, "label": "RSG 1.15.2"},
    )
    assert r_dot_upd.status_code == 200
    assert r_dot_upd.json()["label"] == "RSG 1.15.2"

    assert client.get("/api/categories/rsg-1.15.2/activity").status_code == 200
    assert client.get("/api/categories/rsg-1.15.2/runs").status_code == 200
    assert client.delete("/api/categories/rsg-1.15.2").status_code == 200

    # Paths wrapped in surrounding double quotes (e.g. Windows "Copy as path")
    pb_dir = inst.parent / "pb_quoted"
    pb_dir.mkdir(parents=True)
    r_qval = client.post(
        "/api/categories/validate-path",
        json={"instance_dir": f'"{inst}"', "pb_archive_dir": f'"{pb_dir}"'},
    )
    assert r_qval.status_code == 200
    assert r_qval.json()["instance_dir"]["exists"] is True
    assert r_qval.json()["pb_archive_dir"]["exists"] is True

    quoted_cat = {
        **new_cat,
        "id": "quoted-path",
        "label": "Quoted",
        "instance_dir": f'"{inst}"',
        "pb_archive_dir": f'"{pb_dir}"',
    }
    r_qcreate = client.post("/api/categories", json=quoted_cat)
    assert r_qcreate.status_code == 201
    assert r_qcreate.json()["instance_dir"] == str(inst)
    assert r_qcreate.json()["pb_archive_dir"] == str(pb_dir)
    assert r_qcreate.json()["paths"]["instance_dir"]["exists"] is True
    assert r_qcreate.json()["paths"]["pb_archive_dir"]["exists"] is True
    assert client.delete("/api/categories/quoted-path").status_code == 200


def test_api_category_update_preserves_archived_data(tmp_path: Path) -> None:
    cfg_path, _inst = _setup_test_env(tmp_path)
    client = TestClient(create_app(config_path=cfg_path, frontend_dist=tmp_path / "no-dist"))

    # Sync initial data into rsg
    assert client.post("/api/sync", json={"category_ids": ["rsg"]}).status_code == 200
    assert client.get("/api/categories/rsg/activity").json()["summary"]["total_resets"] == 2

    # Change instance_dir to a brand-new empty instance AND rename category id -> rsg_v2
    new_inst = tmp_path / "instances" / "rsg_new" / ".minecraft"
    (new_inst / "logs").mkdir(parents=True)
    r_upd = client.put(
        "/api/categories/rsg",
        json={
            "id": "rsg_v2",
            "label": "RSG v2",
            "instance_dir": str(new_inst),
            "world_prefix": "Random Speedrun",
            "uses_seedqueue": True,
            "run_type": "random_seed",
            "mc_version": "1.16.1",
            "hardcore_filter": "exclude",
            "records_filter_mode": "log_matched",
            "keep_overworld_runs": False,
        },
    )
    assert r_upd.status_code == 200
    assert r_upd.json()["id"] == "rsg_v2"

    # Re-sync against empty new instance: archived data must still be present!
    assert client.post("/api/sync", json={"category_ids": ["rsg_v2"]}).status_code == 200
    act = client.get("/api/categories/rsg_v2/activity").json()
    assert act["summary"]["total_resets"] == 2
    runs = client.get("/api/categories/rsg_v2/runs").json()
    assert runs["total_runs"] == 1


def test_cli_serve_open_flag() -> None:
    parser = build_parser()
    args = parser.parse_args(
        ["serve", "--open", "--sync-on-start", "--bg-sync", "--port", "8123"]
    )
    assert args.command == "serve"
    assert args.open_browser is True
    assert args.sync_on_start is True
    assert args.bg_sync is True
    assert args.port == 8123


def test_read_endpoints_succeed_while_writer_holds_db_lock(tmp_path: Path) -> None:
    import sqlite3

    cfg_path, _inst = _setup_test_env(tmp_path)
    app = create_app(config_path=cfg_path, frontend_dist=tmp_path / "no-dist")
    with TestClient(app) as client:
        assert client.post("/api/sync", json={"category_ids": ["rsg"]}).status_code == 200

        # Hold a SQLite write lock in another connection to simulate active background sync
        db_path = tmp_path / "data" / "cache.db"
        writer = sqlite3.connect(str(db_path), isolation_level=None)
        try:
            writer.execute("BEGIN IMMEDIATE")
            assert client.get("/api/categories").status_code == 200
            assert client.get("/api/categories/rsg/pbs").status_code == 200
            assert client.get("/api/categories/rsg/activity").status_code == 200
            assert client.get("/api/categories/rsg/runs").status_code == 200
        finally:
            writer.execute("ROLLBACK")
            writer.close()

