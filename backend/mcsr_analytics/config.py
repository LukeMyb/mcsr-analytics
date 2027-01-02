"""Configuration models, TOML loading/saving, and category CRUD helpers."""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Literal

import tomli_w
from pydantic import BaseModel, Field, field_validator, model_validator

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib  # type: ignore[no-redef]


DEFAULT_CONFIG_PATH = Path("config.toml")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,31}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def clean_path_str(value: str) -> str:
    """Trim whitespace and strip matching surrounding quotes from a path string."""
    cleaned = value.strip()
    while len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ('"', "'"):
        cleaned = cleaned[1:-1].strip()
    return cleaned


class AppSettings(BaseModel):
    host: str = "127.0.0.1"
    port: int = Field(default=3052, ge=1, le=65535)
    player_name: str = ""
    global_records_dir: str = ""
    db_path: str = "data/cache.db"

    @field_validator("global_records_dir", "db_path")
    @classmethod
    def normalize_app_paths(cls, value: str) -> str:
        return clean_path_str(value)


class CategoryConfig(BaseModel):
    id: str
    label: str
    instance_dir: str
    pb_archive_dir: str | None = None
    world_prefix: str = "Random Speedrun"
    uses_seedqueue: bool = True
    run_type: Literal["random_seed", "set_seed", "any"] = "random_seed"
    mc_version: str | None = "1.16.1"
    hardcore_filter: Literal["exclude", "only", "any"] = "exclude"
    records_filter_mode: Literal[
        "log_matched", "log_matched_with_legacy", "prefix_only"
    ] = "log_matched"
    legacy_before_date: str | None = None
    keep_overworld_runs: bool = False

    @field_validator("id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not SLUG_RE.match(cleaned) or ".." in cleaned or cleaned.endswith("."):
            raise ValueError(
                "Category id must match ^[a-z0-9][a-z0-9_.-]{0,31}$ "
                "(lowercase alphanumeric, '-', '_', '.'; no '..' or trailing '.')"
            )
        return cleaned

    @field_validator("label")
    @classmethod
    def validate_label(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Category label must not be empty")
        return cleaned

    @field_validator("instance_dir")
    @classmethod
    def validate_instance_dir(cls, value: str) -> str:
        cleaned = clean_path_str(value)
        if not cleaned:
            raise ValueError("Category instance_dir must not be empty")
        return cleaned

    @field_validator("pb_archive_dir", mode="before")
    @classmethod
    def normalize_pb_archive_dir(cls, value: Any) -> Any:
        if isinstance(value, str):
            cleaned = clean_path_str(value)
            return cleaned or None
        return value

    @field_validator("mc_version", "legacy_before_date", mode="before")
    @classmethod
    def empty_str_to_none(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("legacy_before_date")
    @classmethod
    def validate_legacy_date(cls, value: str | None) -> str | None:
        if value is not None and not DATE_RE.match(value):
            raise ValueError("legacy_before_date must be YYYY-MM-DD")
        return value

    @model_validator(mode="after")
    def validate_legacy_mode(self) -> CategoryConfig:
        if (
            self.records_filter_mode == "log_matched_with_legacy"
            and not self.legacy_before_date
        ):
            raise ValueError(
                "legacy_before_date is required when records_filter_mode is 'log_matched_with_legacy'"
            )
        return self

    @property
    def instance_path(self) -> Path:
        return Path(self.instance_dir)

    @property
    def logs_dir(self) -> Path:
        return self.instance_path / "logs"

    @property
    def saves_dir(self) -> Path:
        return self.instance_path / "saves"

    @property
    def hermes_dir(self) -> Path:
        return self.instance_path / "hermes" / "world_logs"

    @property
    def atum_dir(self) -> Path:
        return self.instance_path / "config" / "mcsr" / "atum"

    @property
    def pb_archive_path(self) -> Path | None:
        return Path(self.pb_archive_dir) if self.pb_archive_dir else None


class McsrConfig(BaseModel):
    app: AppSettings = Field(default_factory=AppSettings)
    categories: list[CategoryConfig] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_unique_category_ids(self) -> McsrConfig:
        seen: set[str] = set()
        for cat in self.categories:
            if cat.id in seen:
                raise ValueError(f"Duplicate category id: {cat.id}")
            seen.add(cat.id)
        return self

    def get_category(self, category_id: str) -> CategoryConfig | None:
        for cat in self.categories:
            if cat.id == category_id:
                return cat
        return None


def resolve_config_path(path: Path | str | None = None) -> Path:
    if path is not None:
        return Path(path)
    env_path = os.environ.get("MCSR_CONFIG")
    if env_path:
        return Path(env_path)
    return DEFAULT_CONFIG_PATH


def load_config(path: Path | str | None = None) -> McsrConfig:
    cfg_path = resolve_config_path(path)
    if not cfg_path.is_file():
        raise FileNotFoundError(
            f"Config file not found: {cfg_path.resolve()}. "
            "Copy config.example.toml to config.toml and edit your local paths."
        )
    with cfg_path.open("rb") as f:
        raw = tomllib.load(f)
    return McsrConfig.model_validate(raw)


def _strip_none_fields(data: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in data.items() if v is not None}


def save_config(config: McsrConfig, path: Path | str | None = None) -> Path:
    cfg_path = resolve_config_path(path)
    cfg_path.parent.mkdir(parents=True, exist_ok=True)

    payload: dict[str, Any] = {
        "app": _strip_none_fields(config.app.model_dump()),
        "categories": [_strip_none_fields(c.model_dump()) for c in config.categories],
    }
    toml_text = tomli_w.dumps(payload)

    fd, tmp_name = tempfile.mkstemp(
        dir=str(cfg_path.parent),
        prefix=f".{cfg_path.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(toml_text)
        os.replace(tmp_path, cfg_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return cfg_path


def add_category(config: McsrConfig, category: CategoryConfig) -> McsrConfig:
    if config.get_category(category.id) is not None:
        raise ValueError(f"Category '{category.id}' already exists")
    return McsrConfig(app=config.app, categories=[*config.categories, category])


def update_category(
    config: McsrConfig, category_id: str, updated: CategoryConfig
) -> McsrConfig:
    idx = next(
        (i for i, c in enumerate(config.categories) if c.id == category_id),
        None,
    )
    if idx is None:
        raise KeyError(f"Category '{category_id}' not found")
    if updated.id != category_id and config.get_category(updated.id) is not None:
        raise ValueError(f"Category '{updated.id}' already exists")
    new_cats = list(config.categories)
    new_cats[idx] = updated
    return McsrConfig(app=config.app, categories=new_cats)


def delete_category(config: McsrConfig, category_id: str) -> McsrConfig:
    new_cats = [c for c in config.categories if c.id != category_id]
    if len(new_cats) == len(config.categories):
        raise KeyError(f"Category '{category_id}' not found")
    return McsrConfig(app=config.app, categories=new_cats)


def _count_files(directory: Path, suffix: str | None = None) -> int:
    if not directory.is_dir():
        return 0
    try:
        count = 0
        with os.scandir(directory) as it:
            for entry in it:
                if not entry.is_file():
                    continue
                if suffix is None or entry.name.endswith(suffix):
                    count += 1
        return count
    except OSError:
        return 0


RE_MOD_MC_VERSION = re.compile(r"\+(?:MC)?(\d+\.\d+\.\d+)(?=[.+_-]|$)", re.IGNORECASE)


def detect_instance_settings(instance_path: Path) -> dict[str, Any]:
    """Auto-detect MC version, hardcore filter, run type, and SeedQueue from an instance."""
    if not instance_path.is_dir():
        return {"detected": False, "reasons": []}

    reasons: list[str] = []
    mc_version: str | None = None

    # 1. Launcher metadata (MCSRLauncher instance.json / MultiMC mmc-pack.json)
    parent_dir = instance_path.parent
    inst_json = parent_dir / "instance.json"
    if inst_json.is_file():
        try:
            data = json.loads(inst_json.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(data, dict) and data.get("minecraftVersion"):
                mc_version = str(data["minecraftVersion"]).strip()
                reasons.append(f"MC {mc_version} (instance.json)")
        except (OSError, ValueError):
            pass

    if mc_version is None:
        mmc_pack = parent_dir / "mmc-pack.json"
        if mmc_pack.is_file():
            try:
                data = json.loads(mmc_pack.read_text(encoding="utf-8", errors="ignore"))
                for comp in data.get("components", []) if isinstance(data, dict) else []:
                    if isinstance(comp, dict) and comp.get("uid") == "net.minecraft" and comp.get("version"):
                        mc_version = str(comp["version"]).strip()
                        reasons.append(f"MC {mc_version} (mmc-pack.json)")
                        break
            except (OSError, ValueError):
                pass

    # 2. Mods scan (SeedQueue, FSG, Half-Heart Hardcore, MC version fallback)
    mods_dir = instance_path / "mods"
    mod_names: list[str] = []
    if mods_dir.is_dir():
        try:
            mod_names = [
                entry.name.lower()
                for entry in mods_dir.iterdir()
                if entry.is_file() and entry.name.lower().endswith(".jar")
            ]
        except OSError:
            mod_names = []

    if mc_version is None and mod_names:
        for name in mod_names:
            m = RE_MOD_MC_VERSION.search(name)
            if m:
                mc_version = m.group(1)
                reasons.append(f"MC {mc_version} (mods)")
                break

    has_seedqueue = any("seedqueue" in m for m in mod_names)
    has_fsg_mod = (
        any("fsg" in m for m in mod_names)
        or (instance_path / "config" / "fsg-mod.json").is_file()
    )
    has_hhh_mod = any(
        "half-heart-hardcore" in m or "half_heart_hardcore" in m for m in mod_names
    )
    has_other_hc_mod = any("hardcore" in m for m in mod_names) and not has_hhh_mod

    # 3. Atum config (gameMode / fixed seed)
    atum_gamemode = ""
    atum_seed = ""
    atum_json = instance_path / "config" / "mcsr" / "atum.json"
    if atum_json.is_file():
        try:
            adata = json.loads(atum_json.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(adata, dict):
                atum_gamemode = str(adata.get("gameMode") or "").strip().upper()
                atum_seed = str(adata.get("seed") or "").strip()
        except (OSError, ValueError):
            pass

    if has_fsg_mod:
        run_type: Literal["random_seed", "set_seed", "any"] = "set_seed"
        world_prefix = "Set Speedrun"
        keep_overworld_runs = True
        reasons.append("FSG Mod 検出")
    elif atum_seed:
        run_type = "set_seed"
        world_prefix = "Set Speedrun"
        keep_overworld_runs = False
        reasons.append("Atum 固定シード (SSG)")
    else:
        run_type = "random_seed"
        world_prefix = "Random Speedrun"
        keep_overworld_runs = False

    if atum_gamemode == "HARDCORE":
        hardcore_filter: Literal["exclude", "only", "any"] = "only"
        reasons.append("Atum: HARDCORE → ハードコアのみ")
    elif has_hhh_mod:
        # Half-Heart Hardcore outputs is_hardcore=0 on non-completed runs in SpeedRunIGT
        hardcore_filter = "any"
        reasons.append("HHH Mod 検出 → 混在/両方（未完走の is_hardcore=0 取り込み対応）")
    elif has_other_hc_mod:
        hardcore_filter = "only"
        reasons.append("Hardcore Mod 検出 → ハードコアのみ")
    else:
        hardcore_filter = "exclude"

    uses_seedqueue: bool | None = has_seedqueue if mods_dir.is_dir() else None
    if uses_seedqueue is True:
        reasons.append("SeedQueue あり")
    elif uses_seedqueue is False:
        reasons.append("SeedQueue なし")

    return {
        "detected": True,
        "mc_version": mc_version,
        "run_type": run_type,
        "world_prefix": world_prefix,
        "hardcore_filter": hardcore_filter,
        "uses_seedqueue": uses_seedqueue,
        "keep_overworld_runs": keep_overworld_runs,
        "reasons": reasons,
    }


def inspect_category_paths(cat: CategoryConfig) -> dict[str, Any]:
    """Inspect whether configured directories for a category exist on disk."""
    pb_path = cat.pb_archive_path
    return {
        "instance_dir": {
            "path": str(cat.instance_path),
            "exists": cat.instance_path.is_dir(),
        },
        "logs_dir": {
            "path": str(cat.logs_dir),
            "exists": cat.logs_dir.is_dir(),
            "file_count": _count_files(cat.logs_dir),
        },
        "saves_dir": {
            "path": str(cat.saves_dir),
            "exists": cat.saves_dir.is_dir(),
        },
        "hermes_dir": {
            "path": str(cat.hermes_dir),
            "exists": cat.hermes_dir.is_dir(),
            "file_count": _count_files(cat.hermes_dir, ".log"),
        },
        "pb_archive_dir": {
            "path": str(pb_path) if pb_path else None,
            "exists": pb_path.is_dir() if pb_path else False,
        },
        "detected": detect_instance_settings(cat.instance_path),
    }
