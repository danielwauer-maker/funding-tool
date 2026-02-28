from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional


def _safe_float(value: Any) -> Optional[float]:
    try:
        if value is None:
            return None
        if isinstance(value, bool):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _get_cfg(cfg: Dict[str, Any], path: str, default: Any = None) -> Any:
    node: Any = cfg
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def annualized_funding(funding_rate: float, interval_hours: float) -> Optional[float]:
    fr = _safe_float(funding_rate)
    ih = _safe_float(interval_hours)
    if fr is None or ih is None or ih <= 0:
        return None
    return fr * (365.0 * 24.0 / ih)


def expected_net_usd(
    balance_usd: float,
    leverage: float,
    funding_rate: float,
    round_trip_fee_rate: float,
) -> Optional[float]:
    bal = _safe_float(balance_usd)
    lev = _safe_float(leverage)
    fr = _safe_float(funding_rate)
    fee = _safe_float(round_trip_fee_rate)

    if bal is None or lev is None or fr is None or fee is None:
        return None
    if bal <= 0 or lev <= 0 or fee < 0:
        return None

    notional = bal * lev
    fees_usd = notional * fee
    gross_funding_usd = notional * fr
    return gross_funding_usd - fees_usd


def expected_net_pct(expected_net_usd_value: float, balance_usd: float) -> Optional[float]:
    net = _safe_float(expected_net_usd_value)
    bal = _safe_float(balance_usd)
    if net is None or bal is None or bal <= 0:
        return None
    return net / bal


# ----------------------------
# Backwards compatible API
# ----------------------------

@dataclass(frozen=True)
class Opportunity:
    coin: str
    next_funding_ts_ms: int
    # inputs
    funding_rate: float
    interval_minutes: int
    quote_volume_24h: Optional[float]
    market_cap: Optional[float]

    # Phase 2 additions
    annualized_funding: Optional[float]
    expected_net_usd: Optional[float]
    expected_net_pct: Optional[float]


def build_opportunity(
    *,
    cfg: Dict[str, Any],
    coin: str,
    funding_rate: float,
    next_funding_ts_ms: int,
    interval_minutes: int,
    quote_volume_24h: Optional[float] = None,
    market_cap: Optional[float] = None,
    # optional overrides
    balance_usd: Optional[float] = None,
    leverage: Optional[float] = None,
) -> Opportunity:
    """
    Creates an Opportunity object from raw numbers.

    This keeps the original public interface that app.main imports.
    """
    # Defaults from config
    cfg_balance = _get_cfg(cfg, "opportunity.balance_usd", 0.0)
    cfg_leverage = _get_cfg(cfg, "opportunity.default_leverage", 1.0)
    cfg_fee_round_trip = _get_cfg(cfg, "fees.round_trip_rate", 0.0)

    bal = _safe_float(balance_usd)
    if bal is None:
        bal = _safe_float(cfg_balance) or 0.0

    lev = _safe_float(leverage)
    if lev is None:
        lev = _safe_float(cfg_leverage) or 1.0

    fr = _safe_float(funding_rate) or 0.0
    im = int(interval_minutes or 0)
    interval_hours = (im / 60.0) if im > 0 else None

    ann = annualized_funding(fr, interval_hours) if interval_hours else None
    net_usd = expected_net_usd(bal, lev, fr, float(cfg_fee_round_trip)) if bal and lev else None
    net_pct = expected_net_pct(net_usd, bal) if net_usd is not None else None

    return Opportunity(
        coin=str(coin),
        next_funding_ts_ms=int(next_funding_ts_ms),
        funding_rate=float(fr),
        interval_minutes=im,
        quote_volume_24h=_safe_float(quote_volume_24h),
        market_cap=_safe_float(market_cap),
        annualized_funding=ann,
        expected_net_usd=net_usd,
        expected_net_pct=net_pct,
    )