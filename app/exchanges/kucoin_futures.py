from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Set

import httpx

from app.models import UnifiedFundingData, now_utc


def _ms_to_dt(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc)


def _parse_kucoin_time(value: Any) -> Optional[datetime]:
    # KuCoin futures often uses ms int (timePoint)
    try:
        if value is None:
            return None
        if isinstance(value, (int, float)):
            return _ms_to_dt(int(value))
        s = str(value).strip()
        if s.isdigit():
            return _ms_to_dt(int(s))
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        return datetime.fromisoformat(s).astimezone(timezone.utc)
    except Exception:
        return None


@dataclass(frozen=True)
class KuCoinFuturesConfig:
    base_url: str = "https://api-futures.kucoin.com"
    timeout_s: float = 15.0
    interval_minutes_default: int = 480


class KuCoinFuturesClient:
    """
    KuCoin Futures contracts. USDT-margined perpetuals are in /api/v1/contracts/active
    Symbols often like: XBTUSDTM, ETHUSDTM, TONUSDTM etc.
    """

    def __init__(self, cfg: KuCoinFuturesConfig) -> None:
        self._cfg = cfg
        self._client = httpx.AsyncClient(
            base_url=self._cfg.base_url.rstrip("/"),
            timeout=httpx.Timeout(self._cfg.timeout_s),
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def fetch_usdt_perp_symbols(self) -> Set[str]:
        r = await self._client.get("/api/v1/contracts/active")
        r.raise_for_status()
        j = r.json()

        out: Set[str] = set()
        for it in (j.get("data") or []):
            try:
                if it.get("quoteCurrency") != "USDT":
                    continue
                if it.get("status") not in (None, "Open"):
                    continue
                sym = it.get("symbol")
                if isinstance(sym, str) and sym:
                    out.add(sym)
            except Exception:
                continue
        return out

    async def get_current_funding(self, symbol: str) -> Optional[Dict[str, Any]]:
        try:
            r = await self._client.get(f"/api/v1/funding-rate/{symbol}/current")
            r.raise_for_status()
            j = r.json()
            return j.get("data")
        except httpx.HTTPStatusError as e:
            if e.response is not None and e.response.status_code in (400, 404):
                return None
            raise

    async def get_ticker(self, symbol: str) -> Optional[Dict[str, Any]]:
        # KuCoin futures ticker endpoint varies; try mark price endpoint first
        try:
            r = await self._client.get("/api/v1/ticker", params={"symbol": symbol})
            r.raise_for_status()
            j = r.json()
            return j.get("data")
        except httpx.HTTPStatusError as e:
            if e.response is not None and e.response.status_code in (400, 404):
                return None
            raise

    async def fetch_unified(self, coin: str, symbol: str) -> UnifiedFundingData:
        try:
            fr = await self.get_current_funding(symbol)
            tk = await self.get_ticker(symbol)

            if not fr:
                raise ValueError(f"KuCoin funding empty for symbol={symbol}")

            funding_rate = float(fr.get("value"))
            # Some payloads include timePoint; next settle might not be directly available
            next_dt = _parse_kucoin_time(fr.get("timePoint")) or now_utc()

            quote_vol = None
            base_vol = None
            if tk:
                # Some responses include volValue (quote) / vol (base)
                if tk.get("volValue") is not None:
                    quote_vol = float(tk.get("volValue"))
                if tk.get("vol") is not None:
                    base_vol = float(tk.get("vol"))

            return UnifiedFundingData(
                exchange="kucoin",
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
                exchange="kucoin",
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