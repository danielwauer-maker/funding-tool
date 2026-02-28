from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Dict, List

import yaml
import requests


COINGECKO_MARKETS_URL = "https://api.coingecko.com/api/v3/coins/markets"


def load_config(path: Path) -> Dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"Config not found: {path}")
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def save_config(path: Path, cfg: Dict[str, Any]) -> None:
    with path.open("w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f, sort_keys=False, allow_unicode=True)


def backup_config(path: Path) -> Path:
    ts = time.strftime("%Y%m%d_%H%M%S")
    backup = path.with_suffix(path.suffix + f".bak_{ts}")
    backup.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    return backup


def fetch_top_symbols(limit: int = 200) -> List[str]:
    # CoinGecko: per_page max 250, wir holen 200 in einem Call
    params = {
        "vs_currency": "usd",
        "order": "market_cap_desc",
        "per_page": str(limit),
        "page": "1",
        "sparkline": "false",
    }
    r = requests.get(COINGECKO_MARKETS_URL, params=params, timeout=20)
    r.raise_for_status()
    data = r.json()

    symbols: List[str] = []
    seen = set()
    for item in data:
        sym = str(item.get("symbol", "")).upper().strip()
        if not sym:
            continue
        # einige Tokens haben gleiche Symbole; wir deduplizieren stabil
        if sym in seen:
            continue
        seen.add(sym)
        symbols.append(sym)

    if len(symbols) < 50:
        raise RuntimeError(f"Got too few symbols from CoinGecko: {len(symbols)}")

    return symbols


def ensure_path(cfg: Dict[str, Any], *keys: str) -> Dict[str, Any]:
    cur = cfg
    for k in keys:
        if k not in cur or not isinstance(cur[k], dict):
            cur[k] = {}
        cur = cur[k]
    return cur


def main() -> None:
    config_path = Path(os.getenv("CONFIG_PATH", "./config.yaml")).resolve()
    cfg = load_config(config_path)

    top_n = int(cfg.get("symbols", {}).get("top_marketcap_n", 200))
    top_n = max(1, min(top_n, 250))

    symbols = fetch_top_symbols(limit=top_n)

    backup = backup_config(config_path)

    symbols_cfg = ensure_path(cfg, "symbols")
    # Wir setzen coins komplett auf Top-N (klar & reproduzierbar)
    symbols_cfg["coins"] = symbols
    symbols_cfg["top_marketcap_n"] = top_n
    symbols_cfg["source"] = "coingecko:/coins/markets?order=market_cap_desc"

    save_config(config_path, cfg)

    print(f"OK: updated {config_path}")
    print(f"Backup: {backup}")
    print(f"Coins: {len(symbols)} (top {top_n} by market cap)")


if __name__ == "__main__":
    main()