from __future__ import annotations

from dataclasses import dataclass
from typing import Optional
from datetime import datetime, timezone


@dataclass
class UnifiedFundingData:
    exchange: str
    coin: str
    symbol: str

    funding_rate: float
    next_settle_time: datetime
    interval_minutes: int

    volume_base_24h: Optional[float]
    volume_quote_24h: Optional[float]

    fetched_at: datetime
    error: Optional[str] = None


def ms_to_datetime(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc)


def now_utc() -> datetime:
    return datetime.now(timezone.utc)