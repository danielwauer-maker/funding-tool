from __future__ import annotations

import httpx
from typing import Any

from app.models import UnifiedFundingData, ms_to_datetime, now_utc


class MexcFuturesClient:
    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")
        self.timeout = httpx.Timeout(8.0)

    @staticmethod
    def _normalize_collect_cycle_to_minutes(raw: int) -> int:
        """
        MEXC collectCycle is often returned as HOURS (e.g. 8), but sometimes as minutes.
        Heuristic:
          - if 0 -> 0
          - if <= 24 -> treat as hours (common: 1,2,4,8,12)
          - else -> treat as minutes
        """
        if not raw:
            return 0
        if raw <= 24:
            return raw * 60
        return raw

    async def fetch(self, client: httpx.AsyncClient, coin: str, symbol: str) -> UnifiedFundingData:
        try:
            funding_url = f"{self.base_url}/api/v1/contract/funding_rate/{symbol}"
            ticker_url = f"{self.base_url}/api/v1/contract/ticker"

            r1 = await client.get(funding_url, timeout=self.timeout)
            r1.raise_for_status()
            j1: Any = r1.json()

            payload = j1.get("data", j1)

            funding_rate = float(payload.get("fundingRate", 0))
            collect_cycle_raw = int(payload.get("collectCycle", 0))
            next_ms = int(payload.get("nextSettleTime", 0))

            interval_minutes = self._normalize_collect_cycle_to_minutes(collect_cycle_raw)

            r2 = await client.get(ticker_url, params={"symbol": symbol}, timeout=self.timeout)
            r2.raise_for_status()
            j2: Any = r2.json()

            payload2 = j2.get("data", j2)
            if isinstance(payload2, list) and payload2:
                payload2 = payload2[0]

            volume24 = float(payload2.get("volume24", 0)) if isinstance(payload2, dict) else None
            amount24 = float(payload2.get("amount24", 0)) if isinstance(payload2, dict) else None

            return UnifiedFundingData(
                exchange="mexc",
                coin=coin,
                symbol=symbol,
                funding_rate=funding_rate,
                next_settle_time=ms_to_datetime(next_ms),
                interval_minutes=interval_minutes,
                volume_base_24h=volume24,
                volume_quote_24h=amount24,
                fetched_at=now_utc(),
                error=None,
            )

        except Exception as e:
            return UnifiedFundingData(
                exchange="mexc",
                coin=coin,
                symbol=symbol,
                funding_rate=0.0,
                next_settle_time=now_utc(),
                interval_minutes=0,
                volume_base_24h=None,
                volume_quote_24h=None,
                fetched_at=now_utc(),
                error=str(e),
            )