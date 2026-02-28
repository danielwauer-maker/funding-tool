from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Set

import httpx


@dataclass(frozen=True)
class BinanceFuturesConfig:
    base_url: str = "https://fapi.binance.com"
    timeout_s: float = 15.0


class BinanceFuturesClient:
    def __init__(self, cfg: BinanceFuturesConfig) -> None:
        self._cfg = cfg
        self._client = httpx.AsyncClient(
            base_url=self._cfg.base_url,
            timeout=httpx.Timeout(self._cfg.timeout_s),
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def fetch_usdt_perp_symbols(self) -> Set[str]:
        r = await self._client.get("/fapi/v1/exchangeInfo")
        r.raise_for_status()
        data = r.json()

        out: Set[str] = set()
        for s in data.get("symbols", []):
            try:
                if s.get("contractType") != "PERPETUAL":
                    continue
                if s.get("quoteAsset") != "USDT":
                    continue
                if s.get("status") != "TRADING":
                    continue
                sym = s.get("symbol")
                if isinstance(sym, str) and sym:
                    out.add(sym)
            except Exception:
                continue
        return out

    async def get_premium_index(self, symbol: str) -> Optional[Dict[str, Any]]:
        """
        GET /fapi/v1/premiumIndex
        lastFundingRate is returned as decimal fraction (e.g. 0.000032 == 0.0032%).
        """
        try:
            r = await self._client.get("/fapi/v1/premiumIndex", params={"symbol": symbol})
            r.raise_for_status()
            return r.json()
        except httpx.HTTPStatusError as e:
            # Binance returns 400 for invalid symbols
            if e.response is not None and e.response.status_code == 400:
                return None
            raise

    async def get_all_24h_tickers(self) -> List[Dict[str, Any]]:
        """
        GET /fapi/v1/ticker/24hr without symbol returns an array for all symbols.
        Response contains 'volume' (base) and 'quoteVolume' (quote) among others.
        """
        r = await self._client.get("/fapi/v1/ticker/24hr")
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, list) else []