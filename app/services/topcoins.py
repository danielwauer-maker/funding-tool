from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import List

import httpx


@dataclass(frozen=True)
class TopCoinsConfig:
    base_url: str = "https://api.coingecko.com/api/v3"
    vs_currency: str = "usd"
    order: str = "market_cap_desc"
    per_page: int = 250
    timeout_s: float = 20.0
    polite_sleep_s: float = 0.35  # small delay between pages


async def fetch_top_coin_symbols(cfg: TopCoinsConfig, n: int) -> List[str]:
    """
    Fetch top N coin symbols by market cap from CoinGecko.
    Returns uppercase symbols, de-duplicated, preserving order.
    """
    n = max(1, int(n))
    per_page = max(1, min(int(cfg.per_page), 250))
    pages = (n + per_page - 1) // per_page

    out: List[str] = []
    seen = set()

    async with httpx.AsyncClient(
        base_url=cfg.base_url,
        timeout=httpx.Timeout(cfg.timeout_s),
        headers={"Accept": "application/json"},
    ) as client:
        for page in range(1, pages + 1):
            r = await client.get(
                "/coins/markets",
                params={
                    "vs_currency": cfg.vs_currency,
                    "order": cfg.order,
                    "per_page": str(per_page),
                    "page": str(page),
                    "sparkline": "false",
                },
            )
            r.raise_for_status()
            data = r.json()
            if not isinstance(data, list):
                break

            for item in data:
                try:
                    sym = str(item.get("symbol", "")).upper().strip()
                    if sym and sym not in seen:
                        out.append(sym)
                        seen.add(sym)
                except Exception:
                    continue

            # polite delay to reduce risk of throttling
            if page != pages:
                await asyncio.sleep(cfg.polite_sleep_s)

    return out[:n]