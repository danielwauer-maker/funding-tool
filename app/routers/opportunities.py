from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app.core.config import Config, load_config
from app.core.filtering import VolumeFilter
from app.services.store import store  # <- deine existierende Store-Instanz

router = APIRouter()
templates = Jinja2Templates(directory="app/templates")


def get_config() -> Config:
    return load_config("config.yaml")


@router.get("/opportunities", response_class=HTMLResponse)
async def opportunities(
    request: Request,
    min_vol: str | None = Query(default=None, description="Override min 24h quote volume, e.g. 10M, 250K"),
    config: Config = Depends(get_config),
):
    opps = store.get_opportunities()  # <- muss bei dir existieren

    vf = VolumeFilter(default_min_quote_volume=config.filters.min_quote_volume)
    min_required = vf.resolve_min_volume(min_vol)

    filtered = [
        o for o in opps
        if vf.passes(o.get("quote_volume_24h"), min_required)
    ]

    return templates.TemplateResponse(
        "opportunities.html",
        {
            "request": request,
            "opportunities": filtered,
            "min_required_quote_volume": min_required,
            "min_vol_query": min_vol,
        },
    )