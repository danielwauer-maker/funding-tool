from __future__ import annotations

import csv
import io
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse

from app.core.config import Config, load_config
from app.core.filtering import VolumeFilter
from app.services.store import store  # <- deine existierende Store-Instanz

router = APIRouter(prefix="/export", tags=["export"])


def get_config() -> Config:
    return load_config("config.yaml")


def _ts_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")


def _stream_csv(rows: Iterable[Dict[str, Any]], headers: List[str]) -> Iterable[bytes]:
    """
    Streams CSV bytes without building the whole file in memory.
    """
    buffer = io.StringIO()
    writer = csv.DictWriter(
        buffer,
        fieldnames=headers,
        extrasaction="ignore",
        quoting=csv.QUOTE_MINIMAL,
    )

    writer.writeheader()
    yield buffer.getvalue().encode("utf-8-sig")
    buffer.seek(0)
    buffer.truncate(0)

    for r in rows:
        writer.writerow({h: r.get(h, "") for h in headers})
        yield buffer.getvalue().encode("utf-8")
        buffer.seek(0)
        buffer.truncate(0)


def _apply_volume_filter(
    data: List[Dict[str, Any]],
    config: Config,
    min_vol_query: Optional[str],
) -> List[Dict[str, Any]]:
    vf = VolumeFilter(default_min_quote_volume=config.filters.min_quote_volume)
    min_required = vf.resolve_min_volume(min_vol_query)
    return [d for d in data if vf.passes(d.get("quote_volume_24h"), min_required)]


@router.get("/dashboard.csv")
async def export_dashboard_csv(
    min_vol: str | None = Query(default=None, description="Override min 24h quote volume, e.g. 10M, 250K"),
    config: Config = Depends(get_config),
):
    rows = store.get_dashboard_rows()  # List[dict]
    rows = _apply_volume_filter(rows, config, min_vol)

    # Header-Reihenfolge stabil halten:
    # Wenn dein Store feste Keys hat, gerne hier explizit definieren.
    if rows:
        headers = list(rows[0].keys())
    else:
        # Fallback-Headers (damit leere CSV trotzdem valide ist)
        headers = ["symbol", "quote_volume_24h"]

    filename = f"dashboard_{_ts_utc()}Z.csv"
    return StreamingResponse(
        _stream_csv(rows, headers),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/opportunities.csv")
async def export_opportunities_csv(
    min_vol: str | None = Query(default=None, description="Override min 24h quote volume, e.g. 10M, 250K"),
    config: Config = Depends(get_config),
):
    opps = store.get_opportunities()  # List[dict]
    opps = _apply_volume_filter(opps, config, min_vol)

    if opps:
        headers = list(opps[0].keys())
    else:
        headers = ["symbol", "quote_volume_24h", "expected_net_pct"]

    filename = f"opportunities_{_ts_utc()}Z.csv"
    return StreamingResponse(
        _stream_csv(opps, headers),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )