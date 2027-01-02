"""Incremental synchronization orchestrator across categories."""

from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path
from typing import Any

from mcsr_analytics.config import CategoryConfig, McsrConfig
from mcsr_analytics.db import backup_db_daily, get_connection, init_db
from mcsr_analytics.parsers.hermes import sync_category_hermes
from mcsr_analytics.parsers.logs import sync_category_logs
from mcsr_analytics.parsers.records import sync_global_records
from mcsr_analytics.services.activity import (
    load_merged_category_pbs,
    rebuild_category_activity,
)
from mcsr_analytics.services.run_reach import rebuild_category_runs
from mcsr_analytics.services.target_splits import prewarm_default_target_splits


def sync_categories(
    config: McsrConfig,
    category_ids: list[str] | None = None,
    full_rescan: bool = False,
) -> dict[str, Any]:
    """Incrementally sync global records + requested categories into SQLite."""
    t0 = time.perf_counter()
    db_path = Path(config.app.db_path)
    backup_path = backup_db_daily(db_path)
    init_db(db_path)

    targets: list[CategoryConfig]
    if category_ids:
        targets = []
        for cid in category_ids:
            cat = config.get_category(cid)
            if cat is None:
                raise KeyError(f"Category '{cid}' not found in config")
            targets.append(cat)
    else:
        targets = list(config.categories)

    records_dir = (
        Path(config.app.global_records_dir) if config.app.global_records_dir else None
    )

    results: list[dict[str, Any]] = []
    with get_connection(db_path) as conn:
        t_rec = time.perf_counter()
        global_rec_stats = sync_global_records(
            conn, records_dir, full_rescan=full_rescan
        )
        global_rec_stats["elapsed_sec"] = round(time.perf_counter() - t_rec, 2)

        for cat in targets:
            t_cat = time.perf_counter()
            log_stats = sync_category_logs(
                conn, cat, config.app.player_name, full_rescan=full_rescan
            )
            hermes_stats = sync_category_hermes(conn, cat, full_rescan=full_rescan)
            act_stats = rebuild_category_activity(conn, cat)
            run_stats = rebuild_category_runs(conn, cat)
            merged_pb_count = len(load_merged_category_pbs(conn, cat.id))
            act_stats["pb_count"] = merged_pb_count

            now_iso = datetime.now().isoformat(timespec="seconds")
            conn.execute(
                "INSERT INTO category_sync_state "
                "(category_id, last_synced_at, total_worlds, max_log_wid, "
                "atum_attempts, log_files_count, hermes_files_count, pb_count) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(category_id) DO UPDATE SET "
                "last_synced_at=excluded.last_synced_at, "
                "total_worlds=excluded.total_worlds, "
                "max_log_wid=excluded.max_log_wid, "
                "atum_attempts=excluded.atum_attempts, "
                "log_files_count=excluded.log_files_count, "
                "hermes_files_count=excluded.hermes_files_count, "
                "pb_count=excluded.pb_count",
                (
                    cat.id,
                    now_iso,
                    run_stats["total_worlds"],
                    run_stats["max_log_wid"],
                    run_stats["atum_attempts"],
                    log_stats["total_files"],
                    hermes_stats["total_files"],
                    act_stats["pb_count"],
                ),
            )

            prewarm_default_target_splits(conn, cat)

            results.append(
                {
                    "category_id": cat.id,
                    "label": cat.label,
                    "elapsed_sec": round(time.perf_counter() - t_cat, 2),
                    "logs": log_stats,
                    "hermes": hermes_stats,
                    "activity": act_stats,
                    "run_reach": run_stats,
                    "synced_at": now_iso,
                }
            )

    return {
        "elapsed_sec": round(time.perf_counter() - t0, 2),
        "full_rescan": full_rescan,
        "backup_created": str(backup_path) if backup_path else None,
        "global_records": global_rec_stats,
        "categories": results,
    }
