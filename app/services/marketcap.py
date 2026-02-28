from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Dict, List, Optional

import httpx


@dataclass(frozen=True)
class MarketCapConfig:
    base_url: str = "https://api.coingecko.com/api/v3"
    timeout_s: float = 15.0
    refresh_seconds: int = 3600  # 1h


class MarketCapService:
    """
    Fetches market caps by SYMBOL using CoinGecko /coins/markets (top 250).
    Robust cache with TTL; no paid API, no scraping.
    """
    def __init__(self, cfg: MarketCapConfig) -> None:
        self._cfg = cfg
        self._client = httpx.AsyncClient(
            base_url=self._cfg.base_url,
            timeout=httpx.Timeout(self._cfg.timeout_s),
            headers={"Accept": "application/json"},
        )
        self._cache: Dict[str, float] = {}
        self._cache_ts: float = 0.0

    async def aclose(self) -> None:
        await self._client.aclose()

    def _expired(self) -> bool:
        return (time.time() - self._cache_ts) > float(self._cfg.refresh_seconds)

    async def refresh_if_needed(self) -> None:
        if self._cache and not self._expired():
            return
        await self.refresh()

    async def refresh(self) -> None:
        # One request for top 250 by marketcap
        params = {
            "vs_currency": "usd",
            "order": "market_cap_desc",
            "per_page": "250",
            "page": "1",
            "sparkline": "false",
        }
        r = await self._client.get("/coins/markets", params=params)
        r.raise_for_status()
        data = r.json()
        if not isinstance(data, list):
            return

        new_map: Dict[str, float] = {}
        for item in data:
            try:
                sym = str(item.get("symbol", "")).upper().strip()
                mc = item.get("market_cap")
                if sym and mc is not None:
                    new_map[sym] = float(mc)
            except Exception:
                continue

        # only replace cache if we got something useful
        if new_map:
            self._cache = new_map
            self._cache_ts = time.time()

    def get_market_cap(self, symbol: str) -> Optional[float]:
        return self._cache.get(symbol.upper().strip())