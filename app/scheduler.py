from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional, Set

from app.symbols import resolve_symbol

from app.exchanges.binance_futures import BinanceFuturesClient, BinanceFuturesConfig
from app.exchanges.mexc_futures import MexcFuturesClient, MexcFuturesConfig
from app.services.marketcap import MarketCapConfig, MarketCapService


def _now_ms() -> int:
    return int(time.time() * 1000)


def compute_countdown_seconds(next_settle_ms: Optional[int]) -> Optional[int]:
    if not next_settle_ms:
        return None
    delta = int((next_settle_ms - _now_ms()) / 1000)
    return max(delta, 0)


def _to_float(x: Any) -> Optional[float]:
    if x is None:
        return None
    try:
        return float(x)
    except Exception:
        return None


@dataclass
class Row:
    exchange: str
    coin: str
    symbol: str
    funding_rate: float = 0.0  # decimal fraction (e.g. 0.000032 == 0.0032%)
    next_settle_ms: Optional[int] = None
    interval_minutes: int = 0
    volume24: Optional[float] = None
    quote_volume24: Optional[float] = None
    last_updated_ms: int = 0
    ok: bool = False
    error: str = ""


class InMemoryStore:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], Row] = {}
        self.market_caps: dict[str, float] = {}  # coin -> market cap (USD)


class Scheduler:
    def __init__(self, cfg: Dict[str, Any], store: InMemoryStore) -> None:
        self.cfg = cfg
        self.store = store

        self._task: Optional[asyncio.Task] = None
        self._stop = asyncio.Event()

        self._poll_sleep_seconds = float(self.cfg.get("scheduler", {}).get("sleep_seconds", 2.0))

        # Binance
        self._binance_enabled = bool(self.cfg.get("exchanges", {}).get("binance", {}).get("enabled", True))
        self._binance = BinanceFuturesClient(
            BinanceFuturesConfig(
                base_url=str(self.cfg.get("exchanges", {}).get("binance", {}).get("base_url", "https://fapi.binance.com")),
                timeout_s=float(self.cfg.get("exchanges", {}).get("binance", {}).get("timeout_s", 15.0)),
            )
        )
        self._binance_usdt_perp_symbols: Set[str] = set()
        self._last_binance_symbol_refresh_ms: int = 0
        self._binance_symbols_refresh_seconds = int(
            self.cfg.get("exchanges", {}).get("binance", {}).get("symbols_refresh_seconds", 6 * 60 * 60)
        )

        # MEXC
        self._mexc_enabled = bool(self.cfg.get("exchanges", {}).get("mexc", {}).get("enabled", True))
        self._mexc = MexcFuturesClient(
            MexcFuturesConfig(
                base_url=str(self.cfg.get("exchanges", {}).get("mexc", {}).get("base_url", "https://api.mexc.com")),
                timeout_s=float(self.cfg.get("exchanges", {}).get("mexc", {}).get("timeout_s", 15.0)),
            )
        )
        self._mexc_meta: dict[str, dict[str, Any]] = {}
        self._mexc_meta_refresh_cursor: int = 0
        self._mexc_meta_batch_size = int(self.cfg.get("exchanges", {}).get("mexc", {}).get("meta_batch_size", 20))
        self._mexc_meta_max_age_s = int(self.cfg.get("exchanges", {}).get("mexc", {}).get("meta_max_age_s", 120))

        # MarketCap (CoinGecko)
        mc_cfg = self.cfg.get("marketcap", {}) or {}
        self._marketcap = MarketCapService(
            MarketCapConfig(
                base_url=str(mc_cfg.get("base_url", "https://api.coingecko.com/api/v3")),
                timeout_s=float(mc_cfg.get("timeout_s", 15.0)),
                refresh_seconds=int(mc_cfg.get("refresh_seconds", 3600)),
            )
        )

    async def close(self) -> None:
        self._stop.set()
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except Exception:
                pass
        await self._binance.aclose()
        await self._mexc.aclose()
        await self._marketcap.aclose()

    def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._task = asyncio.create_task(self._run())

    async def _run(self) -> None:
        while not self._stop.is_set():
            try:
                await self.tick_once()
            except Exception:
                pass
            await asyncio.sleep(self._poll_sleep_seconds)

    # ---------------------------
    # Helpers
    # ---------------------------
    def _norm_coin(self, coin: str) -> str:
        return (coin or "").strip().upper()

    def _resolve_symbol(
        self,
        exchange: str,
        coin: str,
        available_symbols: Set[str],
    ) -> Optional[str]:
        """
        Resolve CoinGecko coin symbol -> exchange trading symbol using:
        - config aliases
        - heuristic matching (1000PEPE, USDTM, -USDT-SWAP, separators)
        """
        if not available_symbols:
            return None
        m = resolve_symbol(
            cfg=self.cfg,
            exchange=exchange,
            coin=coin,
            available_symbols=available_symbols,
        )
        return m.symbol if m else None

    async def _refresh_binance_symbols_if_needed(self) -> None:
        if not self._binance_enabled:
            return
        now = _now_ms()
        age_s = (now - self._last_binance_symbol_refresh_ms) / 1000.0
        if self._binance_usdt_perp_symbols and age_s < self._binance_symbols_refresh_seconds:
            return
        try:
            self._binance_usdt_perp_symbols = await self._binance.fetch_usdt_perp_symbols()
            self._last_binance_symbol_refresh_ms = now
        except Exception:
            if not self._binance_usdt_perp_symbols:
                self._binance_usdt_perp_symbols = set()

    async def _refresh_market_caps(self, coins: list[str]) -> None:
        try:
            await self._marketcap.refresh_if_needed()
        except Exception:
            return
        for c in coins:
            mc = self._marketcap.get_market_cap(c)
            if mc is not None:
                self.store.market_caps[c] = mc

    # ---------------------------
    # Tick
    # ---------------------------
    async def tick_once(self) -> None:
        coins = [self._norm_coin(c) for c in list(self.cfg.get("symbols", {}).get("coins", []))]
        coins = [c for c in coins if c]
        if not coins:
            return

        await self._refresh_binance_symbols_if_needed()
        await self._refresh_market_caps(coins)

        if self._binance_enabled:
            await self._tick_binance(coins)

        if self._mexc_enabled:
            await self._tick_mexc(coins)

    async def _tick_binance(self, coins: list[str]) -> None:
        tickers_by_symbol: dict[str, dict[str, Any]] = {}
        try:
            tickers = await self._binance.get_all_24h_tickers()
            for t in tickers:
                s = t.get("symbol")
                if isinstance(s, str) and s:
                    tickers_by_symbol[s] = t
        except Exception:
            tickers_by_symbol = {}

        now = _now_ms()
        for coin in coins:
            sym = self._resolve_symbol(
                "binance",
                coin,
                available_symbols=self._binance_usdt_perp_symbols,
            )

            if not sym:
                self.store.rows[("binance", coin)] = Row(
                    exchange="binance",
                    coin=coin,
                    symbol="",
                    ok=False,
                    error="not listed (USDT perpetual)",
                    last_updated_ms=now,
                )
                continue

            try:
                data = await self._binance.get_premium_index(sym)
                if data is None:
                    self.store.rows[("binance", coin)] = Row(
                        exchange="binance",
                        coin=coin,
                        symbol=sym,
                        ok=False,
                        error="not listed (premiumIndex 400)",
                        last_updated_ms=now,
                    )
                    continue

                fr = float(data.get("lastFundingRate") or 0.0)
                next_ms = int(data.get("nextFundingTime") or 0) or None

                t24 = tickers_by_symbol.get(sym, {})
                vol24 = _to_float(t24.get("volume"))
                qv24 = _to_float(t24.get("quoteVolume"))

                self.store.rows[("binance", coin)] = Row(
                    exchange="binance",
                    coin=coin,
                    symbol=sym,
                    funding_rate=fr,
                    next_settle_ms=next_ms,
                    interval_minutes=8 * 60,
                    volume24=vol24,
                    quote_volume24=qv24,
                    last_updated_ms=now,
                    ok=True,
                    error="",
                )
            except Exception as e:
                self.store.rows[("binance", coin)] = Row(
                    exchange="binance",
                    coin=coin,
                    symbol=sym,
                    ok=False,
                    error=str(e),
                    last_updated_ms=now,
                )

    async def _tick_mexc(self, coins: list[str]) -> None:
        now = _now_ms()

        try:
            tickers = await self._mexc.get_all_tickers()
        except Exception as e:
            # If tickers fail, mark all as failed without blocking the system
            for coin in coins:
                self.store.rows[("mexc", coin)] = Row(
                    exchange="mexc",
                    coin=coin,
                    symbol="",
                    ok=False,
                    error=f"mexc ticker failed: {e}",
                    last_updated_ms=now,
                )
            return

        by_symbol: dict[str, dict[str, Any]] = {}
        for t in tickers:
            s = t.get("symbol")
            if isinstance(s, str) and s:
                by_symbol[s] = t

        available_symbols: Set[str] = set(by_symbol.keys())

        # Build list of listed symbols for meta refresh
        listed_symbols: list[str] = []
        for coin in coins:
            sym = self._resolve_symbol("mexc", coin, available_symbols=available_symbols)
            if sym and sym in by_symbol:
                listed_symbols.append(sym)

        await self._refresh_mexc_meta_batch(listed_symbols)

        for coin in coins:
            sym = self._resolve_symbol("mexc", coin, available_symbols=available_symbols)
            if not sym:
                self.store.rows[("mexc", coin)] = Row(
                    exchange="mexc",
                    coin=coin,
                    symbol="",
                    ok=False,
                    error="not listed",
                    last_updated_ms=now,
                )
                continue

            t = by_symbol.get(sym)
            if not t:
                self.store.rows[("mexc", coin)] = Row(
                    exchange="mexc",
                    coin=coin,
                    symbol=sym,
                    ok=False,
                    error="not listed",
                    last_updated_ms=now,
                )
                continue

            try:
                fr = float(t.get("fundingRate") or 0.0)
            except Exception:
                fr = 0.0

            vol24_f = _to_float(t.get("volume24"))
            qv24_f = _to_float(t.get("amount24"))

            meta = self._mexc_meta.get(sym, {})
            next_ms = meta.get("nextSettleTime")
            cycle_h = meta.get("collectCycle")

            self.store.rows[("mexc", coin)] = Row(
                exchange="mexc",
                coin=coin,
                symbol=sym,
                funding_rate=fr,
                next_settle_ms=int(next_ms) if isinstance(next_ms, (int, float)) else None,
                interval_minutes=int(cycle_h) * 60 if isinstance(cycle_h, (int, float)) else 8 * 60,
                volume24=vol24_f,
                quote_volume24=qv24_f,
                last_updated_ms=now,
                ok=True,
                error="",
            )

    async def _refresh_mexc_meta_batch(self, symbols: list[str]) -> None:
        if not symbols:
            return

        batch_size = max(1, min(self._mexc_meta_batch_size, 200))
        now_s = time.time()

        start = self._mexc_meta_refresh_cursor % len(symbols)
        window: list[str] = []
        for i in range(len(symbols)):
            sym = symbols[(start + i) % len(symbols)]
            meta = self._mexc_meta.get(sym)
            if not meta:
                window.append(sym)
            else:
                age = now_s - float(meta.get("_ts_s", 0.0))
                if age > self._mexc_meta_max_age_s:
                    window.append(sym)
            if len(window) >= batch_size:
                break

        self._mexc_meta_refresh_cursor = start + len(window)

        for sym in window:
            try:
                data = await self._mexc.get_funding_rate(sym)
                if not data:
                    continue
                data["_ts_s"] = now_s
                self._mexc_meta[sym] = data
            except Exception:
                continue