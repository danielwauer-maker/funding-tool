from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import httpx


@dataclass(frozen=True)
class MexcFuturesConfig:
    base_url: str = "https://api.mexc.com"
    timeout_s: float = 15.0


class MexcFuturesClient:
    def __init__(self, cfg: MexcFuturesConfig) -> None:
        self._cfg = cfg
        self._client = httpx.AsyncClient(
            base_url=self._cfg.base_url,
            timeout=httpx.Timeout(self._cfg.timeout_s),
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def get_all_tickers(self) -> List[Dict[str, Any]]:
        """
        GET /api/v1/contract/ticker
        Returns a list of ticker objects (data can be list or single dict depending on server).
        """
        r = await self._client.get("/api/v1/contract/ticker")
        r.raise_for_status()
        payload = r.json()
        data = payload.get("data")
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            return [data]
        return []

    async def get_funding_rate(self, symbol: str) -> Optional[Dict[str, Any]]:
        """
        GET /api/v1/contract/funding_rate/{symbol}
        Returns None if not found / not supported.
        """
        try:
            r = await self._client.get(f"/api/v1/contract/funding_rate/{symbol}")
            r.raise_for_status()
            payload = r.json()
            if not payload.get("success", True):
                return None
            data = payload.get("data")
            return data if isinstance(data, dict) else None
        except httpx.HTTPStatusError as e:
            # invalid symbols or temporarily unavailable
            if e.response is not None and e.response.status_code in (400, 404):
                return None
            raise