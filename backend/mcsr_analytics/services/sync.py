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
        conn.commit()
        global_rec_stats["elapsed_sec"] = round(time.perf_counter() - t_rec, 2)

        # Pass 1: Sync logs & hermes for all target categories first so cross-category
        # record ownership arbitration sees up-to-date evidence across every category.
        per_cat_ingest: dict[str, tuple[float, dict[str, Any], dict[str, Any]]] = {}
        for cat in targets:
            t_cat = time.perf_counter()
            log_stats = sync_category_logs(
                conn, cat, config.app.player_name, full_rescan=full_rescan
            )
            hermes_stats = sync_category_hermes(conn, cat, full_rescan=full_rescan)
            conn.commit()
            per_cat_ingest[cat.id] = (t_cat, log_stats, hermes_stats)

        # Pass 2: Materialize activity & run_reach with full-config exclusive ownership.
        all_categories = list(config.categories)
        for cat in targets:
            t_cat, log_stats, hermes_stats = per_cat_ingest[cat.id]
            act_stats = rebuild_category_activity(conn, cat)
            run_stats = rebuild_category_runs(
                conn, cat, all_categories=all_categories
            )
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
            conn.commit()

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

        # Pass 2b: Refresh sibling categories sharing the same world_prefix when only
        # a subset was synced, so newly ingested logs immediately evict any overlap.
        target_ids = {c.id for c in targets}
        target_prefixes = {c.world_prefix for c in targets}
        for peer in all_categories:
            if peer.id in target_ids or peer.world_prefix not in target_prefixes:
                continue
            has_state = conn.execute(
                "SELECT 1 FROM category_sync_state WHERE category_id = ?",
                (peer.id,),
            ).fetchone()
            if has_state is None:
                continue
            peer_run_stats = rebuild_category_runs(
                conn, peer, all_categories=all_categories
            )
            peer_pb_count = len(load_merged_category_pbs(conn, peer.id))
            conn.execute(
                "UPDATE category_sync_state SET total_worlds = ?, max_log_wid = ?, "
                "atum_attempts = ?, pb_count = ? WHERE category_id = ?",
                (
                    peer_run_stats["total_worlds"],
                    peer_run_stats["max_log_wid"],
                    peer_run_stats["atum_attempts"],
                    peer_pb_count,
                    peer.id,
                ),
            )

    return {
        "elapsed_sec": round(time.perf_counter() - t0, 2),
        "full_rescan": full_rescan,
        "backup_created": str(backup_path) if backup_path else None,
        "global_records": global_rec_stats,
        "categories": results,
    }
