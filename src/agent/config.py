"""Configuration loading and the kill switch."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import yaml


class KillSwitchEngaged(RuntimeError):
    """Raised when automated work is disabled."""


def project_root(start: Path | None = None) -> Path:
    here = (start or Path.cwd()).resolve()
    for candidate in [here, *here.parents]:
        if (candidate / "config" / "settings.yaml").exists():
            return candidate
    raise FileNotFoundError("Could not find config/settings.yaml above the current folder.")


def load_yaml(path: Path) -> dict[str, Any]:
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def file_hash(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]


class Config:
    def __init__(self, root: Path | None = None):
        self.root = root or project_root()
        self.settings = load_yaml(self.root / "config" / "settings.yaml")
        self.sources = load_yaml(self.root / "config" / "sources.yaml").get("sources", {})
        self.budgets = load_yaml(self.root / "config" / "budgets.yaml")

    def scoring(self) -> dict[str, Any]:
        path = self.root / "config" / "scoring.yaml"
        data = load_yaml(path)
        data["_hash"] = file_hash(path)
        return data

    def deal(self) -> dict[str, Any]:
        return load_yaml(self.root / "config" / "deal.yaml")

    def market(self, market_id: str) -> dict[str, Any]:
        path = self.root / "config" / "markets" / f"{market_id}.yaml"
        if not path.exists():
            raise FileNotFoundError(f"No market config at {path}")
        data = load_yaml(path)
        data["_hash"] = file_hash(path)
        return data

    @property
    def db_path(self) -> Path:
        return self.root / self.settings.get("database_path", "data/agent.sqlite")

    @property
    def reports_dir(self) -> Path:
        return self.root / self.settings.get("reports_dir", "reports")

    def check_kill_switch(self) -> None:
        if (self.root / "STOP").exists():
            raise KillSwitchEngaged("STOP file present in project root; all jobs halted.")
        if not self.settings.get("enabled", False):
            raise KillSwitchEngaged("settings.yaml has enabled: false; all jobs halted.")

    def require_approved(self, source_id: str) -> dict[str, Any]:
        src = self.sources.get(source_id)
        if src is None:
            raise KeyError(f"Unknown source '{source_id}'. Add it to config/sources.yaml first.")
        if not src.get("approved"):
            raise PermissionError(
                f"Source '{source_id}' is not approved in config/sources.yaml. "
                "Verify its terms and field mapping, then set approved: true."
            )
        return src
