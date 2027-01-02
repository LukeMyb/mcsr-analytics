"""Command-line entrypoint for MCSR Analytics."""

from __future__ import annotations

import argparse
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

import uvicorn

from mcsr_analytics.api import create_app
from mcsr_analytics.config import (
    inspect_category_paths,
    load_config,
    resolve_config_path,
)
from mcsr_analytics.db import get_connection, get_schema_version, init_db, list_tables
from mcsr_analytics.parsers.common import fmt_mmss
from mcsr_analytics.services.sync import sync_categories
from mcsr_analytics.services.target_splits import (
    PolicyMode,
    calculate_target_splits,
    parse_mmss,
)
from mcsr_analytics.session import SessionTracker


def _status_mark(ok: bool) -> str:
    return "OK" if ok else "MISSING"


def cmd_check_config(config_path: Path | None, skip_db_init: bool) -> int:
    cfg_file = resolve_config_path(config_path)
    try:
        cfg = load_config(cfg_file)
    except (OSError, ValueError) as exc:
        print(f"[ERROR] Failed to load config ({cfg_file}): {exc}", file=sys.stderr)
        return 1

    print(f"Config file : {cfg_file.resolve()}")
    print(f"Server      : http://{cfg.app.host}:{cfg.app.port}")
    print(f"Player name : {cfg.app.player_name or '(not set)'}")

    records_path = Path(cfg.app.global_records_dir) if cfg.app.global_records_dir else None
    if records_path:
        rec_ok = records_path.is_dir()
        print(f"Records dir : [{_status_mark(rec_ok)}] {records_path}")
    else:
        print("Records dir : (not set)")

    db_path = Path(cfg.app.db_path)
    if not skip_db_init:
        init_db(db_path)
        ver = get_schema_version(db_path)
        tables = list_tables(db_path)
        print(
            f"SQLite DB   : [OK] {db_path.resolve()} "
            f"(schema v{ver}, {len(tables)} tables)"
        )
    else:
        print(f"SQLite DB   : {db_path} (init skipped)")

    print(f"\nCategories ({len(cfg.categories)}):")
    if not cfg.categories:
        print("  (none configured)")
    for cat in cfg.categories:
        info = inspect_category_paths(cat)
        print(
            f"  - {cat.id} ({cat.label}) "
            f"[prefix='{cat.world_prefix}', seedqueue={cat.uses_seedqueue}, "
            f"hardcore={cat.hardcore_filter}, records={cat.records_filter_mode}]"
        )
        print(
            f"      instance : [{_status_mark(info['instance_dir']['exists'])}] "
            f"{info['instance_dir']['path']}"
        )
        print(
            f"      logs     : [{_status_mark(info['logs_dir']['exists'])}] "
            f"{info['logs_dir']['path']} ({info['logs_dir']['file_count']} files)"
        )
        print(
            f"      saves    : [{_status_mark(info['saves_dir']['exists'])}] "
            f"{info['saves_dir']['path']}"
        )
        print(
            f"      hermes   : [{_status_mark(info['hermes_dir']['exists'])}] "
            f"{info['hermes_dir']['path']} ({info['hermes_dir']['file_count']} .log files)"
        )
        if info["pb_archive_dir"]["path"]:
            print(
                f"      pb_dir   : [{_status_mark(info['pb_archive_dir']['exists'])}] "
                f"{info['pb_archive_dir']['path']}"
            )
        else:
            print("      pb_dir   : (not set)")

    return 0


def cmd_sync(
    config_path: Path | None, category_ids: list[str] | None, full_rescan: bool
) -> int:
    cfg_file = resolve_config_path(config_path)
    try:
        cfg = load_config(cfg_file)
    except (OSError, ValueError) as exc:
        print(f"[ERROR] Failed to load config ({cfg_file}): {exc}", file=sys.stderr)
        return 1

    try:
        summary = sync_categories(
            cfg,
            category_ids=category_ids or None,
            full_rescan=full_rescan,
        )
    except KeyError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    gr = summary["global_records"]
    print(
        f"Sync completed in {summary['elapsed_sec']:.2f}s "
        f"(full_rescan={summary['full_rescan']})"
    )
    gr_err = f", errors={gr['error_files']:,}" if gr.get("error_files") else ""
    gr_arch = f", archived={gr['archived_files']:,}" if gr.get("archived_files") else ""
    print(
        f"Global records: {gr['total_files']:,} files "
        f"(parsed={gr['parsed_files']:,}, cached={gr['skipped_files']:,}{gr_arch}{gr_err}, "
        f"{gr['elapsed_sec']:.2f}s)"
    )
    print()

    for c in summary["categories"]:
        act = c["activity"]
        rr = c["run_reach"]
        st = rr["stage_counts"]
        lg = c["logs"]
        hm = c["hermes"]
        lg_err = f", errors={lg['error_files']}" if lg.get("error_files") else ""
        lg_arch = f", archived={lg['archived_files']}" if lg.get("archived_files") else ""
        hm_err = f", errors={hm['error_files']}" if hm.get("error_files") else ""
        hm_arch = f", archived={hm['archived_files']}" if hm.get("archived_files") else ""
        print(f"[{c['label']}] ({c['category_id']}) - {c['elapsed_sec']:.2f}s")
        print(
            f"  Files    : logs={lg['total_files']} (parsed={lg['parsed_files']}, "
            f"cached={lg['skipped_files']}{lg_arch}{lg_err}), hermes={hm['total_files']} "
            f"(parsed={hm['parsed_files']}, cached={hm['skipped_files']}{hm_arch}{hm_err})"
        )
        est_part = (
            f", legacy_est={act['legacy_estimated']:,}"
            if act.get("legacy_estimated")
            else ""
        )
        print(
            f"  Activity : resets={act['total_resets']:,}, played={act['total_played']:,}, "
            f"active_days={act['active_days']}, hermes_comp={act['hermes_complemented']:,}"
            f"{est_part}, archive_pbs={act['pb_count']}"
        )
        print(
            f"  Reach    : worlds={rr['total_worlds']:,}, tracked_runs={rr['runs_count']:,}, "
            f"nether={st['nether_in']:,}, bastion={st['bastion_in']:,}, fort={st['fort_in']:,}, "
            f"rod={st['first_rod']:,}, blind={st['blind']:,}, sh={st['sh_in']:,}, "
            f"end={st['end_in']:,}, clear={st['clear']:,}, run_pbs={rr['pb_count']}"
        )
    return 0


def _is_server_healthy(url: str, timeout: float = 0.5) -> bool:
    try:
        with urllib.request.urlopen(f"{url}/api/health", timeout=timeout) as resp:
            return int(resp.status) == 200
    except (OSError, urllib.error.URLError):
        return False


def _open_browser_when_ready(url: str, timeout_sec: float = 30.0) -> None:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if _is_server_healthy(url, timeout=0.5):
            webbrowser.open(url)
            return
        time.sleep(0.25)


def cmd_serve(
    config_path: Path | None,
    host: str | None,
    port: int | None,
    sync_on_start: bool,
    bg_sync: bool,
    open_browser: bool,
    exit_on_close: bool,
    exit_grace_sec: float,
) -> int:
    cfg_file = resolve_config_path(config_path)
    try:
        cfg = load_config(cfg_file)
    except (OSError, ValueError) as exc:
        print(f"[ERROR] Failed to load config ({cfg_file}): {exc}", file=sys.stderr)
        return 1

    bind_host = host or cfg.app.host
    bind_port = port or cfg.app.port
    browser_host = "127.0.0.1" if bind_host in ("0.0.0.0", "::") else bind_host
    url = f"http://{browser_host}:{bind_port}"

    if _is_server_healthy(url, timeout=0.6):
        print(f"MCSR Analytics is already running at {url}")
        if open_browser:
            webbrowser.open(url)
            print("Opened existing instance in your default browser.")
        return 0

    init_db(Path(cfg.app.db_path))
    if sync_on_start:
        print("Running incremental sync on startup...")
        res = sync_categories(cfg)
        print(f"Startup sync finished in {res['elapsed_sec']:.2f}s.")

    server_ref: list[uvicorn.Server] = []

    def _on_all_tabs_closed() -> None:
        print("[mcsr-analytics] All browser tabs closed. Stopping server...")
        if server_ref:
            server_ref[0].should_exit = True

    tracker = SessionTracker(
        enabled=exit_on_close,
        exit_grace_sec=exit_grace_sec,
        on_all_closed=_on_all_tabs_closed,
    )
    app = create_app(
        config_path=cfg_file,
        session_tracker=tracker,
        bg_sync_on_start=bg_sync and not sync_on_start,
    )
    uv_config = uvicorn.Config(app, host=bind_host, port=bind_port)
    server = uvicorn.Server(uv_config)
    server_ref.append(server)

    print(f"Starting MCSR Analytics server at {url}")
    if exit_on_close:
        print(
            "[mcsr-analytics] Auto-exit enabled: server will stop after all browser tabs close."
        )
    if open_browser:
        threading.Thread(
            target=_open_browser_when_ready,
            args=(url,),
            daemon=True,
        ).start()
    server.run()
    return 0


def cmd_target_splits(
    config_path: Path | None,
    category_id: str,
    target_str: str | None,
    since_date: str | None,
    until_date: str | None,
    no_auto_recency: bool,
    mode: PolicyMode,
    end_rate: float | None,
    end_max_sec: int | None,
    nether_cost_sec: float | None,
) -> int:
    cfg_file = resolve_config_path(config_path)
    try:
        cfg = load_config(cfg_file)
    except (OSError, ValueError) as exc:
        print(f"[ERROR] Failed to load config ({cfg_file}): {exc}", file=sys.stderr)
        return 1

    cat = cfg.get_category(category_id)
    if cat is None:
        print(f"[ERROR] Category '{category_id}' not found.", file=sys.stderr)
        return 1

    target_sec: int | None = None
    if target_str:
        try:
            target_sec = parse_mmss(target_str)
        except ValueError as exc:
            print(f"[ERROR] {exc}", file=sys.stderr)
            return 1

    db_path = Path(cfg.app.db_path)
    init_db(db_path)
    auto_recency = not (no_auto_recency or since_date or until_date)
    with get_connection(db_path) as conn:
        res = calculate_target_splits(
            conn,
            cat,
            target_sec=target_sec,
            start_date=since_date,
            end_date=until_date,
            auto_recency=auto_recency,
            mode=mode,
            end_clear_rate=end_rate,
            end_max_sec=end_max_sec,
            nether_cost_override_sec=nether_cost_sec,
        )

    if not res["feasible"]:
        print(f"[ERROR] {res.get('error', 'Target splits infeasible.')}", file=sys.stderr)
        return 1

    ds = res["data_summary"]
    m = res["metrics"]
    om = res["optimal_metrics"]
    pb_lbl = fmt_mmss(res["current_pb_sec"])
    tgt_lbl = fmt_mmss(res["target_sec"])
    sob_lbl = fmt_mmss(res["sum_of_best_sec"])

    recency_desc = ""
    if ds.get("auto_recency"):
        hl = ds.get("half_life_runs")
        if hl is None:
            recency_desc = f" | Auto(uniform, N_eff={ds['effective_n']})"
        else:
            recency_desc = (
                f" | Auto(H={hl}, N_eff={ds['effective_n']}, ~{ds.get('effective_start_date')}..)"
            )
    print(f"[{cat.label}] Target Splits ({pb_lbl} -> {tgt_lbl}, SoB={sob_lbl}, mode={mode})")
    print(
        f"Data   : {ds['start_date']} .. {ds['end_date']} | "
        f"{ds['active_hours']:.1f}h active | N={ds['nether_count']} (NPH {ds['nph']:.2f}) | "
        f"Nether cost={fmt_mmss(ds['used_nether_cost_sec'])}{recency_desc}"
    )
    print(
        f"Result : {m['hours_per_pb']}h/PB "
        f"(Eff {m['efficiency_pct']}% of {om['hours_per_pb']}h opt) | "
        f"P(PB|N)={m['pb_prob_per_nether_pct']:.3f}% | "
        f"Median ~{m['median_hours']}h ({m['median_nethers']} N)"
    )
    if res["warnings"]:
        for w in res["warnings"]:
            print(f"  [WARN] {w}")

    print()
    print(f"{'Split':<20} {'Target':>7} {'Delta':>7} {'Opt':>7} {'Diff':>7}")
    print("-" * 52)
    for sp in res["splits"]:
        diff = sp["diff_sec"]
        diff_s = f"{diff:+d}s" if diff != 0 else "0s"
        print(
            f"{sp['label']:<20} {fmt_mmss(sp['target_sec']):>7} "
            f"{fmt_mmss(sp['delta_sec']):>7} {fmt_mmss(sp['optimal_sec']):>7} {diff_s:>7}"
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mcsr-analytics",
        description="MCSR Analytics CLI (config check, incremental sync, local web server)",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Path to config.toml (default: ./config.toml or MCSR_CONFIG env var)",
    )
    sub = parser.add_subparsers(dest="command")

    p_check = sub.add_parser(
        "check-config",
        help="Validate config.toml, inspect local paths, and initialize SQLite cache DB",
    )
    p_check.add_argument(
        "--no-init-db",
        action="store_true",
        help="Skip initializing the SQLite cache database",
    )

    p_sync = sub.add_parser(
        "sync",
        help="Incrementally sync logs, Hermes, SpeedRunIGT records, and PBs into SQLite",
    )
    p_sync.add_argument(
        "--category",
        dest="categories",
        action="append",
        default=None,
        help="Sync only the specified category id (repeatable)",
    )
    p_sync.add_argument(
        "--full",
        action="store_true",
        help="Force full rescan instead of incremental cache",
    )

    p_serve = sub.add_parser(
        "serve",
        help="Start the local FastAPI backend (and built frontend if available)",
    )
    p_serve.add_argument("--host", default=None, help="Override bind host")
    p_serve.add_argument("--port", type=int, default=None, help="Override bind port")
    p_serve.add_argument(
        "--sync-on-start",
        action="store_true",
        help="Run blocking incremental sync before starting the server",
    )
    p_serve.add_argument(
        "--bg-sync",
        action="store_true",
        help="Run non-blocking incremental sync in the background right after startup",
    )
    p_serve.add_argument(
        "--open",
        dest="open_browser",
        action="store_true",
        help="Open the app in the default browser once ready (or reuse running instance)",
    )
    p_serve.add_argument(
        "--exit-on-close",
        action="store_true",
        help="Automatically stop the server after all browser tabs close",
    )
    p_serve.add_argument(
        "--exit-grace-sec",
        type=float,
        default=2.5,
        help="Grace period in seconds before exiting after the last tab closes (default: 2.5)",
    )

    p_ts = sub.add_parser(
        "target-splits",
        help="Calculate optimal reset split thresholds via Bellman DP + Dinkelbach method",
    )
    p_ts.add_argument("category", help="Category id (e.g. rsg, fsg, hhh)")
    p_ts.add_argument("--target", default=None, help="Target clear time (M:SS, default: PB-1s)")
    p_ts.add_argument("--since", default=None, help="Start date YYYY-MM-DD (disables auto recency)")
    p_ts.add_argument("--until", default=None, help="End date YYYY-MM-DD (disables auto recency)")
    p_ts.add_argument(
        "--no-auto-recency",
        action="store_true",
        help="Use uniform weights instead of automatic prequential-CV recency weighting",
    )
    p_ts.add_argument(
        "--mode",
        choices=["best-real", "sweet-98", "sweet-95", "bellman-opt"],
        default="best-real",
        help="Cutoff policy mode (default: best-real)",
    )
    p_ts.add_argument(
        "--end-rate",
        type=float,
        default=None,
        help="Override end_in -> clear success rate (0.05..1.0)",
    )
    p_ts.add_argument(
        "--end-max-sec",
        type=int,
        default=None,
        help="Filter end_in -> clear durations <= N seconds (e.g. 65 for zero-cycle)",
    )
    p_ts.add_argument(
        "--nether-cost",
        type=float,
        default=None,
        help="Override average seconds to reach Nether",
    )

    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "check-config":
        raise SystemExit(cmd_check_config(args.config, args.no_init_db))
    if args.command == "sync":
        raise SystemExit(cmd_sync(args.config, args.categories, args.full))
    if args.command == "serve":
        raise SystemExit(
            cmd_serve(
                args.config,
                args.host,
                args.port,
                args.sync_on_start,
                args.bg_sync,
                args.open_browser,
                args.exit_on_close,
                args.exit_grace_sec,
            )
        )
    if args.command == "target-splits":
        raise SystemExit(
            cmd_target_splits(
                args.config,
                args.category,
                args.target,
                args.since,
                args.until,
                args.no_auto_recency,
                args.mode,
                args.end_rate,
                args.end_max_sec,
                args.nether_cost,
            )
        )

    parser.print_help()


if __name__ == "__main__":
    main()
