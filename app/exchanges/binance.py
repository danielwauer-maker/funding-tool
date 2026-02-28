from __future__ import annotations

import httpx
from typing import Any

from app.models import UnifiedFundingData, ms_to_datetime, now_utc


class BinanceFuturesClient:
    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")
        self.timeout = httpx.Timeout(8.0)

    async def fetch(self, client: httpx.AsyncClient, coin: str, symbol: str) -> UnifiedFundingData:
        try:
            premium_url = f"{self.base_url}/fapi/v1/premiumIndex"
            ticker_url = f"{self.base_url}/fapi/v1/ticker/24hr"

            r1 = await client.get(premium_url, params={"symbol": symbol}, timeout=self.timeout)
            r1.raise_for_status()
            j1: Any = r1.json()

            funding_rate = float(j1["lastFundingRate"])
            next_ms = int(j1["nextFundingTime"])

            r2 = await client.get(ticker_url, params={"symbol": symbol}, timeout=self.timeout)
            r2.raise_for_status()
            j2: Any = r2.json()

            volume = float(j2.get("volume", 0))
            quote_volume = float(j2.get("quoteVolume", 0))

            # Binance USDT-M: 8h funding (standard)
            interval_minutes = 480

            return UnifiedFundingData(
                exchange="binance",
                coin=coin,
                symbol=symbol,
                funding_rate=funding_rate,
                next_settle_time=ms_to_datetime(next_ms),
                interval_minutes=interval_minutes,
                volume_base_24h=volume,
                volume_quote_24h=quote_volume,
                fetched_at=now_utc(),
                error=None,
            )

        except Exception as e:
            return UnifiedFundingData(
                exchange="binance",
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