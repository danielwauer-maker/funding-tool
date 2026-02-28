from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Set

import httpx

from app.models import UnifiedFundingData, now_utc


def _ms_to_dt(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc)


def _parse_okx_time(value: Any) -> Optional[datetime]:
    # OKX usually returns ms timestamps as strings
    try:
        if value is None:
            return None
        if isinstance(value, (int, float)):
            return _ms_to_dt(int(value))
        s = str(value).strip()
        if s.isdigit():
            return _ms_to_dt(int(s))
        # Sometimes ISO8601
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        return datetime.fromisoformat(s).astimezone(timezone.utc)
    except Exception:
        return None


@dataclass(frozen=True)
class OKXFuturesConfig:
    base_url: str = "https://www.okx.com"
    timeout_s: float = 15.0
    # OKX swaps are typically 8h funding
    interval_minutes_default: int = 480


class OKXFuturesClient:
    """
    OKX USDT-margined perpetual swaps (instType=SWAP, quoteCcy=USDT)
    Instrument IDs look like: BTC-USDT-SWAP
    """

    def __init__(self, cfg: OKXFuturesConfig) -> None:
        self._cfg = cfg
        self._client = httpx.AsyncClient(
            base_url=self._cfg.base_url.rstrip("/"),
            timeout=httpx.Timeout(self._cfg.timeout_s),
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def fetch_usdt_perp_symbols(self) -> Set[str]:
        r = await self._client.get("/api/v5/public/instruments", params={"instType": "SWAP"})
        r.raise_for_status()
        j = r.json()

        out: Set[str] = set()
        for it in (j.get("data") or []):
            try:
                if it.get("quoteCcy") != "USDT":
                    continue
                # "state": "live" is tradable
                if it.get("state") not in (None, "live"):
                    continue
                inst_id = it.get("instId")
                if isinstance(inst_id, str) and inst_id:
                    out.add(inst_id)
            except Exception:
                continue
        return out

    async def get_funding_rate(self, inst_id: str) -> Optional[Dict[str, Any]]:
        try:
            r = await self._client.get("/api/v5/public/funding-rate", params={"instId": inst_id})
            r.raise_for_status()
            j = r.json()
            data = j.get("data") or []
            return data[0] if data else None
        except httpx.HTTPStatusError as e:
            # invalid instId, return None
            if e.response is not None and e.response.status_code in (400, 404):
                return None
            raise

    async def get_ticker(self, inst_id: str) -> Optional[Dict[str, Any]]:
        try:
            r = await self._client.get("/api/v5/market/ticker", params={"instId": inst_id})
            r.raise_for_status()
            j = r.json()
            data = j.get("data") or []
            return data[0] if data else None
        except httpx.HTTPStatusError as e:
            if e.response is not None and e.response.status_code in (400, 404):
                return None
            raise

    async def fetch_unified(self, coin: str, symbol: str) -> UnifiedFundingData:
        """
        symbol = OKX instId, e.g. BTC-USDT-SWAP
        """
        try:
            fr = await self.get_funding_rate(symbol)
            tk = await self.get_ticker(symbol)

            if not fr:
                raise ValueError(f"OKX funding-rate empty for symbol={symbol}")

            funding_rate = float(fr.get("fundingRate"))
            next_dt = _parse_okx_time(fr.get("nextFundingTime")) or now_utc()

            # volCcy24h is quote volume; might be string
            quote_vol = None
            if tk and tk.get("volCcy24h") is not None:
                quote_vol = float(tk.get("volCcy24h"))

            return UnifiedFundingData(
                exchange="okx",
                coin=coin,
                symbol=symbol,
                funding_rate=funding_rate,
                next_settle_time=next_dt,
                interval_minutes=int(self._cfg.interval_minutes_default),
                volume_base_24h=None,
                volume_quote_24h=quote_vol,
                fetched_at=now_utc(),
                error=None,
            )
        except Exception as e:
            return UnifiedFundingData(
                exchange="okx",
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