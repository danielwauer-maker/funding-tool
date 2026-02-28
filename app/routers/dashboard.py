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


@router.get("/", response_class=HTMLResponse)
async def dashboard(
    request: Request,
    min_vol: str | None = Query(default=None, description="Override min 24h quote volume, e.g. 10M, 250K"),
    config: Config = Depends(get_config),
):
    # Hole Daten aus deinem Store (Beispiel: Liste von rows)
    rows = store.get_dashboard_rows()  # <- muss bei dir existieren

    vf = VolumeFilter(default_min_quote_volume=config.filters.min_quote_volume)
    min_required = vf.resolve_min_volume(min_vol)

    filtered = [
        r for r in rows
        if vf.passes(r.get("quote_volume_24h"), min_required)
    ]

    return templates.TemplateResponse(
        "dashboard.html",
        {
            "request": request,
            "rows": filtered,
            "min_required_quote_volume": min_required,
            "min_vol_query": min_vol,
        },
    )