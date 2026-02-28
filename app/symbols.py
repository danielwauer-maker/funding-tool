from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, Optional, Sequence


@dataclass(frozen=True)
class SymbolMatch:
    symbol: str
    reason: str


def _get_cfg(cfg: Dict[str, Any], path: str, default: Any = None) -> Any:
    node: Any = cfg
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def _norm(s: str) -> str:
    return s.strip().upper()


def _strip_separators(s: str) -> str:
    # normalize various exchange formats into a comparable token space
    # OKX: BTC-USDT-SWAP -> BTCUSDTSWAP
    # BingX sometimes: BTC-USDT -> BTCUSDT
    return s.replace("-", "").replace("_", "").replace("/", "").upper()


def _extract_base_candidates(exchange_symbol: str) -> Sequence[str]:
    """
    Return candidate base strings from an exchange symbol, for matching against coin.
    Examples:
      - 1000PEPEUSDT -> ["1000PEPE", "PEPE"]
      - PEPE-USDT-SWAP -> ["PEPE"]
      - TONUSDTM -> ["TON"]
      - BTCUSDT -> ["BTC"]
    """
    s = _norm(exchange_symbol)

    # common quote endings
    for q in ("USDT", "USD", "USDC"):
        if s.endswith(q):
            base = s[: -len(q)]
            # handle KuCoin USDTM suffix (contract marker)
            if base.endswith("M"):
                base2 = base[:-1]
                if base2:
                    return (base, base2)
            # handle numeric multipliers (Binance 1000PEPE / 1000SHIB etc.)
            if base.startswith("1000") and len(base) > 4:
                return (base, base[4:])
            if base.startswith("100") and len(base) > 3:
                return (base, base[3:])
            if base.startswith("10") and len(base) > 2:
                return (base, base[2:])
            return (base,)

    # OKX style: BTC-USDT-SWAP / BTC-USDT
    if "-USDT" in s:
        base = s.split("-USDT", 1)[0]
        if base:
            return (base,)

    # Fallback: strip separators and retry patterns
    ss = _strip_separators(s)
    for q in ("USDT", "USD", "USDC"):
        if ss.endswith(q):
            base = ss[: -len(q)]
            if base.startswith("1000") and len(base) > 4:
                return (base, base[4:])
            return (base,)

    return (s,)


def resolve_symbol(
    cfg: Dict[str, Any],
    exchange: str,
    coin: str,
    available_symbols: Iterable[str],
) -> Optional[SymbolMatch]:
    """
    Resolves CoinGecko coin symbol -> exchange trading symbol.
    Priority:
      1) config.yaml aliases.exchange.coin
      2) exact match by normalized forms
      3) heuristic match by base candidates (handles 1000PEPE, USDTM, -USDT-SWAP, separators)
    """
    ex = _norm(exchange).lower()
    c = _norm(coin)

    # 1) config aliases
    alias = _get_cfg(cfg, f"aliases.{ex}.{c}")
    if isinstance(alias, str) and alias.strip():
        return SymbolMatch(symbol=alias.strip(), reason="alias")

    # Build list once
    symbols = list(available_symbols)

    # 2) exact / normalized comparisons
    # Try direct equality (case-insensitive)
    for s in symbols:
        if _norm(s) == c:
            return SymbolMatch(symbol=s, reason="exact")
    # Try common concatenations (if your pipeline expects those)
    for suffix in ("USDT", "USD", "USDC"):
        target = f"{c}{suffix}"
        for s in symbols:
            if _norm(s) == target:
                return SymbolMatch(symbol=s, reason=f"concat_{suffix}")

    # 3) heuristic base matching
    # We match coin against base candidates extracted from each exchange symbol.
    best: Optional[SymbolMatch] = None
    for s in symbols:
        for base in _extract_base_candidates(s):
            if _norm(base) == c:
                # perfect base match
                return SymbolMatch(symbol=s, reason="base_match")
            # also allow coin as suffix of base (rare, but helps with some prefixed tokens)
            if _norm(base).endswith(c) and len(_norm(base)) > len(c):
                best = best or SymbolMatch(symbol=s, reason="base_suffix_match")

    return best