from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Set

import httpx

from app.models import UnifiedFundingData, now_utc


def _ms_to_dt(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc)


def _parse_ms(value: Any) -> Optional[datetime]:
    try:
        if value is None:
            return None
        if isinstance(value, (int, float)):
            return _ms_to_dt(int(value))
        s = str(value).strip()
        if s.isdigit():
            return _ms_to_dt(int(s))
        return None
    except Exception:
        return None


@dataclass(frozen=True)
class BingXFuturesConfig:
    base_url: str = "https://open-api.bingx.com"
    timeout_s: float = 15.0
    interval_minutes_default: int = 480


class BingXFuturesClient:
    """
    BingX swap contracts. Public endpoints.
    Symbols often like: BTC-USDT or BTCUSDT depending on endpoint.
    We'll store symbols exactly as returned by the contract list.
    """

    def __init__(self, cfg: BingXFuturesConfig) -> None:
        self._cfg = cfg
        self._client = httpx.AsyncClient(
            base_url=self._cfg.base_url.rstrip("/"),
            timeout=httpx.Timeout(self._cfg.timeout_s),
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def fetch_usdt_perp_symbols(self) -> Set[str]:
        r = await self._client.get("/openApi/swap/v2/quote/contracts")
        r.raise_for_status()
        j = r.json()

        out: Set[str] = set()
        for it in (j.get("data") or []):
            try:
                sym = it.get("symbol")
                if isinstance(sym, str) and sym:
                    # best-effort filter for USDT quotes
                    if "USDT" in sym.upper():
                        out.add(sym)
            except Exception:
                continue
        return out

    async def get_funding_rate(self, symbol: str) -> Optional[Dict[str, Any]]:
        try:
            r = await self._client.get(
                "/openApi/swap/v2/quote/fundingRate",
                params={"symbol": symbol},
            )
            r.raise_for_status()
            j = r.json()
            return j.get("data")
        except httpx.HTTPStatusError as e:
            if e.response is not None and e.response.status_code in (400, 404):
                return None
            raise

    async def get_ticker(self, symbol: str) -> Optional[Dict[str, Any]]:
        # Some setups expose 24h data via ticker endpoint; if absent we skip volumes.
        try:
            r = await self._client.get(
                "/openApi/swap/v2/quote/ticker",
                params={"symbol": symbol},
            )
            r.raise_for_status()
            j = r.json()
            return j.get("data")
        except Exception:
            return None

    async def fetch_unified(self, coin: str, symbol: str) -> UnifiedFundingData:
        try:
            fr = await self.get_funding_rate(symbol)
            tk = await self.get_ticker(symbol)

            if not fr:
                raise ValueError(f"BingX funding empty for symbol={symbol}")

            funding_rate = float(fr.get("fundingRate"))
            next_dt = _parse_ms(fr.get("nextFundingTime")) or now_utc()

            quote_vol = None
            base_vol = None
            if tk:
                if tk.get("quoteVolume") is not None:
                    quote_vol = float(tk.get("quoteVolume"))
                if tk.get("volume") is not None:
                    base_vol = float(tk.get("volume"))

            return UnifiedFundingData(
                exchange="bingx",
                coin=coin,
                symbol=symbol,
                funding_rate=funding_rate,
                next_settle_time=next_dt,
                interval_minutes=int(self._cfg.interval_minutes_default),
                volume_base_24h=base_vol,
                volume_quote_24h=quote_vol,
                fetched_at=now_utc(),
                error=None,
            )

        except Exception as e:
            return UnifiedFundingData(
                exchange="bingx",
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