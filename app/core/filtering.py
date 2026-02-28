from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional


_SUFFIX = {
    "K": 1_000,
    "M": 1_000_000,
    "B": 1_000_000_000,
}


def parse_human_number(value: str) -> float:
    """
    Parses numbers like:
      "1000000" -> 1000000
      "10M" -> 10000000
      "250k" -> 250000
      "1.5B" -> 1500000000
      "  2.25 m " -> 2250000
    Raises ValueError on invalid input.
    """
    s = (value or "").strip()
    if not s:
        raise ValueError("empty")

    m = re.fullmatch(r"(?i)\s*(\d+(?:\.\d+)?)\s*([kmb])?\s*", s)
    if not m:
        raise ValueError(f"invalid number: {value!r}")

    num = float(m.group(1))
    suf = m.group(2)
    if suf:
        num *= _SUFFIX[suf.upper()]
    return num


@dataclass(frozen=True)
class VolumeFilter:
    default_min_quote_volume: float

    def resolve_min_volume(self, min_vol_query: Optional[str]) -> float:
        """
        If min_vol_query is present, parse and use it; otherwise use config default.
        Invalid query -> fall back to default (robust).
        """
        if not min_vol_query:
            return float(self.default_min_quote_volume)

        try:
            return float(parse_human_number(min_vol_query))
        except ValueError:
            # robust fallback: ignore invalid query value
            return float(self.default_min_quote_volume)

    def passes(self, quote_volume_24h: Optional[float], min_required: float) -> bool:
        v = float(quote_volume_24h or 0.0)
        return v > float(min_required)