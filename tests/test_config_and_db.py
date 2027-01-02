from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from mcsr_analytics.config import (
    CategoryConfig,
    McsrConfig,
    add_category,
    delete_category,
    inspect_category_paths,
    load_config,
    save_config,
    update_category,
)
from mcsr_analytics.db import (
    SCHEMA_VERSION,
    backup_db_daily,
    get_connection,
    get_schema_version,
    init_db,
    list_tables,
    purge_category_data,
)


def test_load_example_config() -> None:
    cfg = load_config(Path("config.example.toml"))
    assert cfg.app.port == 3052
    assert [c.id for c in cfg.categories] == ["rsg", "fsg", "hhh"]
    assert cfg.get_category("hhh") is not None
    assert cfg.get_category("hhh").hardcore_filter == "only"  # type: ignore[union-attr]


def test_save_and_reload_config_roundtrip(tmp_path: Path) -> None:
    cfg = load_config(Path("config.example.toml"))
    out = tmp_path / "config.toml"
    save_config(cfg, out)
    reloaded = load_config(out)
    assert reloaded == cfg


def test_category_crud_operations() -> None:
    cfg = McsrConfig()
    cat = CategoryConfig(
        id="afh",
        label="AFH",
        instance_dir="C:/instances/afh/.minecraft",
        hardcore_filter="any",
    )
    cfg = add_category(cfg, cat)
    assert [c.id for c in cfg.categories] == ["afh"]

    with pytest.raises(ValueError, match="already exists"):
        add_category(cfg, cat)

    updated = cat.model_copy(update={"label": "AFH 1.16.1", "keep_overworld_runs": True})
    cfg = update_category(cfg, "afh", updated)
    assert cfg.get_category("afh").label == "AFH 1.16.1"  # type: ignore[union-attr]
    assert cfg.get_category("afh").keep_overworld_runs is True  # type: ignore[union-attr]

    cfg = delete_category(cfg, "afh")
    assert cfg.categories == []

    with pytest.raises(KeyError, match="not found"):
        delete_category(cfg, "afh")


def test_category_validation_rules(tmp_path: Path) -> None:
    dotted = CategoryConfig(id="RSG-1.15.2", label="RSG(1.15.2)", instance_dir="C:/x")
    assert dotted.id == "rsg-1.15.2"
    cfg_path = tmp_path / "dotted.toml"
    save_config(McsrConfig(categories=[dotted]), cfg_path)
    assert load_config(cfg_path).get_category("rsg-1.15.2") == dotted

    for bad_id in ("bad id!", ".rsg", "rsg.", "rsg..1"):
        with pytest.raises(ValidationError):
            CategoryConfig(id=bad_id, label="Bad", instance_dir="C:/x")

    quoted = CategoryConfig(
        id="rsg-1.15.2",
        label="RSG(1.15.2)",
        instance_dir='  "C:\\instances\\rsg2\\.minecraft"  ',
        pb_archive_dir='"C:\\archives\\1.15.2\\rsg"',
    )
    assert quoted.instance_dir == "C:\\instances\\rsg2\\.minecraft"
    assert quoted.pb_archive_dir == "C:\\archives\\1.15.2\\rsg"

    empty_quoted_pb = CategoryConfig(
        id="rsg-1.15.2",
        label="RSG(1.15.2)",
        instance_dir="'C:/instances/rsg2/.minecraft'",
        pb_archive_dir='""',
    )
    assert empty_quoted_pb.instance_dir == "C:/instances/rsg2/.minecraft"
    assert empty_quoted_pb.pb_archive_dir is None

    with pytest.raises(ValidationError):
        CategoryConfig(id="rsg", label="RSG", instance_dir='""')

    with pytest.raises(ValidationError):
        CategoryConfig(
            id="rsg",
            label="RSG",
            instance_dir="C:/x",
            records_filter_mode="log_matched_with_legacy",
            legacy_before_date=None,
        )


def test_inspect_category_paths(tmp_path: Path) -> None:
    inst = tmp_path / "inst" / ".minecraft"
    (inst / "logs").mkdir(parents=True)
    (inst / "logs" / "latest.log").write_text("hello", encoding="utf-8")
    (inst / "hermes" / "world_logs").mkdir(parents=True)
    (inst / "hermes" / "world_logs" / "1.log").write_text("{}", encoding="utf-8")
    pb_dir = tmp_path / "pb"
    pb_dir.mkdir()

    cat = CategoryConfig(
        id="rsg",
        label="RSG",
        instance_dir=str(inst),
        pb_archive_dir=str(pb_dir),
    )
    info = inspect_category_paths(cat)
    assert info["instance_dir"]["exists"] is True
    assert info["logs_dir"]["exists"] is True
    assert info["logs_dir"]["file_count"] == 1
    assert info["saves_dir"]["exists"] is False
    assert info["hermes_dir"]["exists"] is True
    assert info["hermes_dir"]["file_count"] == 1
    assert info["pb_archive_dir"]["exists"] is True


def test_detect_instance_settings_variants(tmp_path: Path) -> None:
    import json

    from mcsr_analytics.config import detect_instance_settings

    # 1. MCSRLauncher HHH 1.15.2 with half-heart-hardcore + seedqueue
    hhh_root = tmp_path / "hhh2"
    hhh_mc = hhh_root / ".minecraft"
    (hhh_mc / "mods").mkdir(parents=True)
    (hhh_root / "instance.json").write_text(
        json.dumps({"minecraftVersion": "1.15.2"}), encoding="utf-8"
    )
    (hhh_mc / "mods" / "half-heart-hardcore-1.0.0+1.3-1.20.jar").write_bytes(b"jar")
    (hhh_mc / "mods" / "seedqueue-1.5.4+1.15.2.jar").write_bytes(b"jar")
    det_hhh = detect_instance_settings(hhh_mc)
    assert det_hhh["detected"] is True
    assert det_hhh["mc_version"] == "1.15.2"
    assert det_hhh["hardcore_filter"] == "any"
    assert det_hhh["run_type"] == "random_seed"
    assert det_hhh["world_prefix"] == "Random Speedrun"
    assert det_hhh["uses_seedqueue"] is True

    # 2. MultiMC standard Hardcore via atum.json gameMode=HARDCORE
    hc_root = tmp_path / "hc"
    hc_mc = hc_root / ".minecraft"
    (hc_mc / "config" / "mcsr").mkdir(parents=True)
    (hc_mc / "mods").mkdir(parents=True)
    (hc_root / "mmc-pack.json").write_text(
        json.dumps({"components": [{"uid": "net.minecraft", "version": "1.16.1"}]}),
        encoding="utf-8",
    )
    (hc_mc / "config" / "mcsr" / "atum.json").write_text(
        json.dumps({"gameMode": "HARDCORE", "seed": ""}), encoding="utf-8"
    )
    det_hc = detect_instance_settings(hc_mc)
    assert det_hc["mc_version"] == "1.16.1"
    assert det_hc["hardcore_filter"] == "only"
    assert det_hc["uses_seedqueue"] is False

    # 3. FSG instance without SeedQueue (MC version inferred from mod jar)
    fsg_mc = tmp_path / "fsg" / ".minecraft"
    (fsg_mc / "mods").mkdir(parents=True)
    (fsg_mc / "mods" / "FSG-Mod-5.3.0+MC1.16.1.jar").write_bytes(b"jar")
    det_fsg = detect_instance_settings(fsg_mc)
    assert det_fsg["mc_version"] == "1.16.1"
    assert det_fsg["run_type"] == "set_seed"
    assert det_fsg["world_prefix"] == "Set Speedrun"
    assert det_fsg["keep_overworld_runs"] is True
    assert det_fsg["hardcore_filter"] == "exclude"
    assert det_fsg["uses_seedqueue"] is False


def test_db_init_and_purge_category(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "cache.db"
    init_db(db_path)
    init_db(db_path)  # idempotent

    assert get_schema_version(db_path) == SCHEMA_VERSION
    tables = set(list_tables(db_path))
    assert {
        "schema_meta",
        "category_sync_state",
        "log_files",
        "log_world_events",
        "log_file_sessions",
        "log_runs",
        "hermes_files",
        "hermes_world_events",
        "global_records",
        "save_runs",
        "category_daily_activity",
        "category_pbs",
        "category_runs",
    }.issubset(tables)

    backup_1 = backup_db_daily(db_path, max_backups=2)
    assert backup_1 is not None and backup_1.is_file()
    # Second call on the same day is a no-op
    assert backup_db_daily(db_path, max_backups=2) is None

    with get_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO category_sync_state (category_id, total_worlds) VALUES ('rsg', 100)"
        )
        conn.execute(
            "INSERT INTO category_sync_state (category_id, total_worlds) VALUES ('fsg', 50)"
        )
        purge_category_data(conn, "rsg")
        rows = conn.execute("SELECT category_id FROM category_sync_state").fetchall()
        assert [r["category_id"] for r in rows] == ["fsg"]
