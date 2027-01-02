"""FastAPI backend application for MCSR Analytics."""

from __future__ import annotations

import threading
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

import anyio
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from mcsr_analytics import __version__
from mcsr_analytics.config import (
    CategoryConfig,
    McsrConfig,
    add_category,
    delete_category,
    inspect_category_paths,
    load_config,
    resolve_config_path,
    save_config,
    update_category,
)
from mcsr_analytics.db import (
    get_connection,
    init_db,
    migrate_category_id,
    purge_category_data,
)
from mcsr_analytics.parsers.common import STAGE_ORDER, fmt_mmss
from mcsr_analytics.services.activity import get_activity_report
from mcsr_analytics.services.clipboard import copy_png_to_system_clipboard, is_png_bytes
from mcsr_analytics.services.export_storage import (
    ExportFormat,
    is_valid_date_dir,
    resolve_downloads_dir,
    save_export_file,
    validate_export_filename,
)
from mcsr_analytics.services.run_reach import get_runs_report
from mcsr_analytics.services.sync import sync_categories
from mcsr_analytics.services.target_splits import (
    PolicyMode,
    get_or_calculate_target_splits,
)
from mcsr_analytics.session import SessionTracker


class SyncRequest(BaseModel):
    category_ids: list[str] | None = None
    full_rescan: bool = False


class PathValidationRequest(BaseModel):
    instance_dir: str
    pb_archive_dir: str | None = None


class TargetSplitsRequest(BaseModel):
    target_sec: int | None = Field(default=None, ge=30, le=7200)
    start_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    end_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    recent_runs: int | None = Field(default=None, ge=1, le=100000)
    min_world_num: int | None = Field(default=None, ge=0)
    max_world_num: int | None = Field(default=None, ge=0)
    auto_recency: bool | None = None
    mode: PolicyMode = "best-real"
    end_clear_rate: float | None = Field(default=None, ge=0.05, le=1.0)
    end_max_sec: int | None = Field(default=None, ge=15, le=1800)
    nether_cost_override_sec: float | None = Field(default=None, ge=10.0, le=7200.0)
    custom_cutoffs: dict[str, int] | None = None


class CategoryResponse(CategoryConfig):
    paths: dict[str, Any] = Field(default_factory=dict)
    sync_state: dict[str, Any] = Field(default_factory=dict)


def _load_sync_states(db_path: Path) -> dict[str, dict[str, Any]]:
    init_db(db_path)
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT category_id, last_synced_at, total_worlds, max_log_wid, "
            "atum_attempts, log_files_count, hermes_files_count, pb_count "
            "FROM category_sync_state"
        ).fetchall()
    return {
        str(r["category_id"]): {
            "last_synced_at": r["last_synced_at"],
            "total_worlds": int(r["total_worlds"]),
            "max_log_wid": int(r["max_log_wid"]),
            "atum_attempts": int(r["atum_attempts"]),
            "log_files_count": int(r["log_files_count"]),
            "hermes_files_count": int(r["hermes_files_count"]),
            "pb_count": int(r["pb_count"]),
        }
        for r in rows
    }


def _enrich_category(
    cat: CategoryConfig, sync_states: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    data = cat.model_dump()
    data["paths"] = inspect_category_paths(cat)
    data["sync_state"] = sync_states.get(
        cat.id,
        {
            "last_synced_at": None,
            "total_worlds": 0,
            "max_log_wid": 0,
            "atum_attempts": 0,
            "log_files_count": 0,
            "hermes_files_count": 0,
            "pb_count": 0,
        },
    )
    return data


def create_app(
    config_path: Path | str | None = None,
    frontend_dist: Path | str | None = None,
    session_tracker: SessionTracker | None = None,
    bg_sync_on_start: bool = False,
    downloads_dir: Path | str | None = None,
    copy_image_to_clipboard: Callable[[bytes], None] | None = None,
) -> FastAPI:
    cfg_path = resolve_config_path(config_path)
    workspace_root = cfg_path.resolve().parent
    clipboard_writer = copy_image_to_clipboard or copy_png_to_system_clipboard
    sync_lock = threading.Lock()
    config_lock = threading.Lock()
    sync_meta: dict[str, Any] = {
        "seq": 0,
        "last_elapsed_sec": None,
        "last_error": None,
    }
    tracker = session_tracker or SessionTracker(enabled=False)

    def _run_bg_startup_sync() -> None:
        if not sync_lock.acquire(blocking=False):
            return
        try:
            cfg = load_config(cfg_path)
            res = sync_categories(cfg, category_ids=None, full_rescan=False)
            sync_meta["last_elapsed_sec"] = res["elapsed_sec"]
            sync_meta["last_error"] = None
            sync_meta["seq"] = int(sync_meta["seq"]) + 1
        except (OSError, ValueError, KeyError) as exc:
            sync_meta["last_error"] = str(exc)
            sync_meta["seq"] = int(sync_meta["seq"]) + 1
        finally:
            sync_lock.release()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        tracker.start()
        if bg_sync_on_start:
            threading.Thread(target=_run_bg_startup_sync, daemon=True).start()
        try:
            yield
        finally:
            await tracker.stop(notify_shutdown=True)

    app = FastAPI(
        title="MCSR Analytics API",
        version=__version__,
        description="Local analytics API for MCSR Activity & Run Reach",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://127.0.0.1:5173",
            "http://localhost:5173",
            "http://127.0.0.1:3052",
            "http://localhost:3052",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def _get_cfg() -> McsrConfig:
        try:
            return load_config(cfg_path)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=500, detail=f"Invalid config: {exc}") from exc

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        cfg = _get_cfg()
        return {
            "status": "ok",
            "version": __version__,
            "syncing": sync_lock.locked(),
            "sync_seq": sync_meta["seq"],
            "last_sync_elapsed_sec": sync_meta["last_elapsed_sec"],
            "last_sync_error": sync_meta["last_error"],
            "categories_count": len(cfg.categories),
        }

    @app.get("/api/session", include_in_schema=False)
    async def session_stream(
        client_id: str | None = Query(default=None, alias="clientId", max_length=128),
    ) -> StreamingResponse:
        return StreamingResponse(
            tracker.stream_events(client_id),
            media_type="text/event-stream; charset=utf-8",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.post("/api/session/pong", status_code=204, include_in_schema=False)
    def session_pong(
        client_id: str | None = Query(default=None, alias="clientId", max_length=128),
    ) -> Response:
        if client_id:
            tracker.record_pong(client_id.strip())
        return Response(status_code=204, headers={"Cache-Control": "no-store"})

    @app.post("/api/session/close", status_code=204, include_in_schema=False)
    def session_close(
        client_id: str | None = Query(default=None, alias="clientId", max_length=128),
    ) -> Response:
        if client_id:
            tracker.record_close(client_id.strip())
        return Response(status_code=204, headers={"Cache-Control": "no-store"})

    @app.get("/api/config")
    def get_app_config() -> dict[str, Any]:
        cfg = _get_cfg()
        rec_dir = Path(cfg.app.global_records_dir) if cfg.app.global_records_dir else None
        return {
            "host": cfg.app.host,
            "port": cfg.app.port,
            "player_name": cfg.app.player_name,
            "global_records_dir": cfg.app.global_records_dir,
            "global_records_exists": bool(rec_dir and rec_dir.is_dir()),
            "db_path": cfg.app.db_path,
            "config_path": str(cfg_path.resolve()),
        }

    @app.get("/api/categories")
    def list_categories() -> list[dict[str, Any]]:
        cfg = _get_cfg()
        states = _load_sync_states(Path(cfg.app.db_path))
        return [_enrich_category(cat, states) for cat in cfg.categories]

    @app.post("/api/categories/validate-path")
    def validate_paths(req: PathValidationRequest) -> dict[str, Any]:
        dummy = CategoryConfig(
            id="validate-tmp",
            label="Validate",
            instance_dir=req.instance_dir,
            pb_archive_dir=req.pb_archive_dir,
        )
        return inspect_category_paths(dummy)

    @app.post("/api/categories", status_code=201)
    def create_category_endpoint(category: CategoryConfig) -> dict[str, Any]:
        with config_lock:
            cfg = _get_cfg()
            try:
                new_cfg = add_category(cfg, category)
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            save_config(new_cfg, cfg_path)
            states = _load_sync_states(Path(new_cfg.app.db_path))
            return _enrich_category(category, states)

    @app.put("/api/categories/{category_id}")
    def update_category_endpoint(
        category_id: str, category: CategoryConfig
    ) -> dict[str, Any]:
        with config_lock:
            cfg = _get_cfg()
            prev = cfg.get_category(category_id)
            if prev is None:
                raise HTTPException(
                    status_code=404, detail=f"Category '{category_id}' not found"
                )
            try:
                new_cfg = update_category(cfg, category_id, category)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc

            save_config(new_cfg, cfg_path)

            # Preserve archived data on category edits; migrate category_id if renamed
            db_path = Path(new_cfg.app.db_path)
            init_db(db_path)
            if category.id != category_id:
                with get_connection(db_path) as conn:
                    migrate_category_id(conn, category_id, category.id)

            states = _load_sync_states(db_path)
            return _enrich_category(category, states)

    @app.delete("/api/categories/{category_id}")
    def delete_category_endpoint(category_id: str) -> dict[str, str]:
        with config_lock:
            cfg = _get_cfg()
            try:
                new_cfg = delete_category(cfg, category_id)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

            save_config(new_cfg, cfg_path)
            db_path = Path(new_cfg.app.db_path)
            init_db(db_path)
            with get_connection(db_path) as conn:
                purge_category_data(conn, category_id)
            return {"deleted": category_id}

    @app.post("/api/sync")
    async def trigger_sync(req: SyncRequest | None = None) -> dict[str, Any]:
        payload = req or SyncRequest()
        if not sync_lock.acquire(blocking=False):
            raise HTTPException(
                status_code=409, detail="A synchronization is already in progress"
            )
        try:
            cfg = _get_cfg()
            if payload.category_ids:
                for cid in payload.category_ids:
                    if cfg.get_category(cid) is None:
                        raise HTTPException(
                            status_code=404, detail=f"Category '{cid}' not found"
                        )
            res = await anyio.to_thread.run_sync(
                lambda: sync_categories(
                    cfg,
                    category_ids=payload.category_ids,
                    full_rescan=payload.full_rescan,
                )
            )
            sync_meta["last_elapsed_sec"] = res["elapsed_sec"]
            sync_meta["last_error"] = None
            sync_meta["seq"] = int(sync_meta["seq"]) + 1
            return res
        finally:
            sync_lock.release()

    @app.get("/api/categories/{category_id}/pbs")
    def get_category_pbs(category_id: str) -> list[dict[str, Any]]:
        cfg = _get_cfg()
        cat = cfg.get_category(category_id)
        if cat is None:
            raise HTTPException(
                status_code=404, detail=f"Category '{category_id}' not found"
            )
        db_path = Path(cfg.app.db_path)
        init_db(db_path)
        with get_connection(db_path) as conn:
            run_pbs = conn.execute(
                "SELECT world_num, date_only, duration_sec "
                "FROM category_runs WHERE category_id = ? AND is_pb = 1 "
                "ORDER BY world_num",
                (cat.id,),
            ).fetchall()
            arch_pbs = conn.execute(
                "SELECT world_num, date, time_sec, time_label "
                "FROM category_pbs WHERE category_id = ? "
                "ORDER BY date, time_sec DESC",
                (cat.id,),
            ).fetchall()

        merged: list[dict[str, Any]] = []
        seen_worlds: set[int] = set()
        for r in run_pbs:
            wnum = int(r["world_num"])
            seen_worlds.add(wnum)
            dur = round(float(r["duration_sec"]))
            merged.append(
                {
                    "world_num": wnum,
                    "date": str(r["date_only"] or ""),
                    "time_sec": dur,
                    "time_label": fmt_mmss(dur),
                    "source": "run",
                }
            )
        for a in arch_pbs:
            wnum_raw = a["world_num"]
            if wnum_raw is not None and int(wnum_raw) in seen_worlds:
                continue
            merged.append(
                {
                    "world_num": int(wnum_raw) if wnum_raw is not None else None,
                    "date": str(a["date"]),
                    "time_sec": int(a["time_sec"]),
                    "time_label": str(a["time_label"]),
                    "source": "archive",
                }
            )
        merged.sort(
            key=lambda p: (
                p["date"] or "9999-99-99",
                p["world_num"] if p["world_num"] is not None else -1,
                -p["time_sec"],
            )
        )
        return merged

    @app.get("/api/categories/{category_id}/activity")
    def get_category_activity(
        category_id: str,
        start_date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
        end_date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
        granularity: Literal["daily", "weekly", "monthly"] = Query(default="daily"),
        recent_runs: int | None = Query(default=None, ge=1, le=100000),
    ) -> dict[str, Any]:
        cfg = _get_cfg()
        cat = cfg.get_category(category_id)
        if cat is None:
            raise HTTPException(
                status_code=404, detail=f"Category '{category_id}' not found"
            )
        db_path = Path(cfg.app.db_path)
        init_db(db_path)
        with get_connection(db_path) as conn:
            return get_activity_report(
                conn,
                cat,
                start_date=start_date,
                end_date=end_date,
                granularity=granularity,
                recent_runs=recent_runs,
            )

    @app.get("/api/categories/{category_id}/runs")
    def get_category_runs(
        category_id: str,
        min_stage: str | None = Query(default=None),
        start_date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
        end_date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
        recent_runs: int | None = Query(default=None, ge=1, le=100000),
        min_world_num: int | None = Query(default=None, ge=0),
        max_world_num: int | None = Query(default=None, ge=0),
    ) -> dict[str, Any]:
        cfg = _get_cfg()
        cat = cfg.get_category(category_id)
        if cat is None:
            raise HTTPException(
                status_code=404, detail=f"Category '{category_id}' not found"
            )
        if min_stage is not None and min_stage not in STAGE_ORDER:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid min_stage '{min_stage}'. Must be one of: {', '.join(STAGE_ORDER)}",
            )
        db_path = Path(cfg.app.db_path)
        init_db(db_path)
        with get_connection(db_path) as conn:
            return get_runs_report(
                conn,
                cat,
                min_stage=min_stage,
                start_date=start_date,
                end_date=end_date,
                recent_runs=recent_runs,
                min_world_num=min_world_num,
                max_world_num=max_world_num,
            )

    @app.post("/api/categories/{category_id}/target-splits")
    def compute_target_splits(
        category_id: str,
        req: TargetSplitsRequest | None = None,
    ) -> dict[str, Any]:
        cfg = _get_cfg()
        cat = cfg.get_category(category_id)
        if cat is None:
            raise HTTPException(
                status_code=404, detail=f"Category '{category_id}' not found"
            )
        payload = req or TargetSplitsRequest()
        db_path = Path(cfg.app.db_path)
        init_db(db_path)
        with get_connection(db_path) as conn:
            return get_or_calculate_target_splits(
                conn,
                cat,
                target_sec=payload.target_sec,
                start_date=payload.start_date,
                end_date=payload.end_date,
                recent_runs=payload.recent_runs,
                min_world_num=payload.min_world_num,
                max_world_num=payload.max_world_num,
                auto_recency=payload.auto_recency,
                mode=payload.mode,
                end_clear_rate=payload.end_clear_rate,
                end_max_sec=payload.end_max_sec,
                nether_cost_override_sec=payload.nether_cost_override_sec,
                custom_cutoffs=payload.custom_cutoffs,
            )

    # --- clipboard fallback (for non-secure HTTP origins) ---

    max_clipboard_image_bytes = 25 * 1024 * 1024

    @app.post("/api/clipboard/image")
    async def copy_clipboard_image(request: Request) -> dict[str, bool]:
        content_type = (request.headers.get("content-type") or "").lower()
        if "image/png" not in content_type:
            raise HTTPException(
                status_code=415,
                detail="Content-Type は image/png を指定してください",
            )

        body = await request.body()
        if len(body) == 0:
            raise HTTPException(status_code=400, detail="画像データが空です")
        if len(body) > max_clipboard_image_bytes:
            raise HTTPException(
                status_code=413,
                detail="画像サイズが大きすぎます（上限 25MB）",
            )
        if not is_png_bytes(body):
            raise HTTPException(
                status_code=400,
                detail="有効な PNG 画像データではありません",
            )

        try:
            await anyio.to_thread.run_sync(clipboard_writer, body)
        except Exception as exc:
            raise HTTPException(
                status_code=500,
                detail=f"クリップボードへのコピーに失敗しました: {exc}",
            ) from exc
        return {"copied": True}

    # --- export file save (auto-organized under data/downloads/YYYY-MM-DD/) ---

    max_export_file_bytes = 25 * 1024 * 1024

    @app.post("/api/exports", status_code=201)
    async def save_export(
        request: Request,
        filename: str = Query(default=""),
        date: str | None = Query(default=None),
    ) -> dict[str, Any]:
        content_type = (request.headers.get("content-type") or "").lower()
        fmt: ExportFormat
        if "image/png" in content_type:
            fmt = "png"
        elif "text/html" in content_type:
            fmt = "html"
        else:
            raise HTTPException(
                status_code=415,
                detail="Content-Type は image/png または text/html を指定してください",
            )

        safe_filename = validate_export_filename(filename, fmt)
        if safe_filename is None:
            raise HTTPException(
                status_code=400,
                detail=f'不正なファイル名です: "{filename}" (.{fmt} 形式で指定してください)',
            )

        date_dir = date.strip() if date and date.strip() else None
        if date_dir is not None and not is_valid_date_dir(date_dir):
            raise HTTPException(
                status_code=400,
                detail=f'不正な date です: "{date_dir}" (YYYY-MM-DD 形式で指定してください)',
            )

        body = await request.body()
        if len(body) == 0:
            raise HTTPException(status_code=400, detail="ファイルデータが空です")
        if len(body) > max_export_file_bytes:
            raise HTTPException(
                status_code=413,
                detail="ファイルサイズが大きすぎます（上限 25MB）",
            )
        if fmt == "png" and not is_png_bytes(body):
            raise HTTPException(
                status_code=400,
                detail="有効な PNG 画像データではありません",
            )

        cfg = _get_cfg()
        target_downloads = resolve_downloads_dir(
            cfg,
            workspace_root=workspace_root,
            override_dir=downloads_dir,
        )
        try:
            return await anyio.to_thread.run_sync(
                lambda: save_export_file(
                    downloads_dir=target_downloads,
                    workspace_root=workspace_root,
                    filename=safe_filename,
                    fmt=fmt,
                    data=body,
                    date_dir=date_dir,
                )
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(
                status_code=500,
                detail=f"エクスポートファイルの保存に失敗しました: {exc}",
            ) from exc

    # Optional static frontend serving when built
    if frontend_dist is not None:
        dist_dir = Path(frontend_dist)
    else:
        cwd_dist = Path("frontend/dist")
        repo_dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
        dist_dir = cwd_dist if (cwd_dist / "index.html").is_file() else repo_dist
    index_html = dist_dir / "index.html"
    if index_html.is_file():
        assets_dir = dist_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        no_cache_headers = {"Cache-Control": "no-cache, no-store, must-revalidate"}

        @app.get("/", include_in_schema=False)
        def serve_root() -> FileResponse:
            return FileResponse(index_html, headers=no_cache_headers)

        @app.get("/{full_path:path}", include_in_schema=False)
        def serve_spa(full_path: str) -> FileResponse:
            candidate = (dist_dir / full_path).resolve()
            if (
                candidate.is_file()
                and dist_dir.resolve() in candidate.parents
            ):
                return FileResponse(candidate)
            return FileResponse(index_html, headers=no_cache_headers)

    return app
