from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict

import yaml


@dataclass(frozen=True)
class FiltersConfig:
    min_quote_volume: float = 10_000_000.0


@dataclass(frozen=True)
class AppConfig:
    title: str = "Funding Rates Exchange Tool"


@dataclass(frozen=True)
class Config:
    app: AppConfig = AppConfig()
    filters: FiltersConfig = FiltersConfig()


def _deep_get(d: Dict[str, Any], path: str, default: Any) -> Any:
    cur: Any = d
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


def load_config(config_path: str | Path = "config.yaml") -> Config:
    p = Path(config_path)
    raw: Dict[str, Any] = {}
    if p.exists():
        raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}

    title = _deep_get(raw, "app.title", "Funding Rates Exchange Tool")
    min_qv = float(_deep_get(raw, "filters.min_quote_volume", 10_000_000.0))

    return Config(
        app=AppConfig(title=title),
        filters=FiltersConfig(min_quote_volume=min_qv),
    )