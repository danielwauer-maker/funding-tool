from __future__ import annotations

import csv
import io
import os
import re
import time
from typing import Any, Dict, Iterable, List, Optional
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import yaml
from dotenv import load_dotenv
from fastapi import APIRouter, FastAPI, Query, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.templating import Jinja2Templates

from app.scheduler import Scheduler, InMemoryStore, compute_countdown_seconds
from app.scoring import build_opportunity, Opportunity
from app.services.topcoins import TopCoinsConfig, fetch_top_coin_symbols


def now_ms() -> int:
    return int(time.time() * 1000)


def _config_path() -> str:
    load_dotenv()
    return os.getenv("CONFIG_PATH", "./config.yaml")


def load_config() -> Dict[str, Any]:
    path = _config_path()
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def write_config(cfg_obj: Dict[str, Any]) -> None:
    """
    Atomic-ish write: write temp file then replace.
    """
    path = _config_path()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg_obj, f, sort_keys=False, allow_unicode=True)
    os.replace(tmp, path)


cfg = load_config()
store = InMemoryStore()

APP_TZ = ZoneInfo(cfg.get("app", {}).get("timezone", "Europe/Berlin"))

app = FastAPI(title=cfg.get("app", {}).get("title", "Funding Tool"))
templates = Jinja2Templates(directory="app/templates")

# IMPORTANT: scheduler is created on startup (after optional config update)
scheduler: Scheduler | None = None


def _norm_coin(coin: str) -> str:
    return (coin or "").strip().upper()


def fmt_ts(ms: int) -> str:
    if not ms:
        return "-"
    dt = datetime.fromtimestamp(ms / 1000.0, tz=APP_TZ)
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def fmt_interval(interval_minutes: int) -> str:
    if not interval_minutes:
        return "-"
    if interval_minutes % 60 == 0:
        return f"{interval_minutes // 60}h"
    return f"{interval_minutes}m"


def fmt_num(x: Optional[float], digits: int = 4) -> str:
    if x is None:
        return "-"
    try:
        return f"{x:.{digits}f}"
    except Exception:
        return "-"


def fmt_countdown_mmss(seconds: Optional[int]) -> str:
    if seconds is None or seconds <= 0:
        return "00:00"
    m = seconds // 60
    s = seconds % 60
    return f"{m:02d}:{s:02d}"


def countdown_class(seconds: Optional[int]) -> str:
    if seconds is None:
        return ""
    if seconds < 5 * 60:
        return "countdown-urgent"
    if seconds < 10 * 60:
        return "countdown-soon"
    return ""


def human_vol(x: Any, digits: int = 2) -> str:
    if x is None:
        return "-"
    try:
        v = float(x)
    except Exception:
        return "-"

    neg = v < 0
    v = abs(v)

    if v < 1000:
        s = f"{v:.0f}"
    elif v < 1_000_000:
        s = f"{v/1_000:.{digits}f}K"
    elif v < 1_000_000_000:
        s = f"{v/1_000_000:.{digits}f}M"
    else:
        s = f"{v/1_000_000_000:.{digits}f}B"

    return f"-{s}" if neg else s


templates.env.filters["human_vol"] = human_vol
templates.env.filters["fmt_num"] = fmt_num
templates.env.filters["countdown_class"] = countdown_class


# ----------------------------
# Phase 1: Volume filter utils
# ----------------------------
_SUFFIX = {"K": 1_000, "M": 1_000_000, "B": 1_000_000_000}


def parse_human_number(value: str) -> float:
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


def resolve_min_quote_volume(min_vol_query: Optional[str]) -> float:
    default_min = float(cfg.get("filters", {}).get("min_quote_volume", 0.0))
    if not min_vol_query:
        return default_min
    try:
        return float(parse_human_number(min_vol_query))
    except Exception:
        return default_min


def passes_volume(quote_volume_24h: Optional[float], min_required: float) -> bool:
    v = float(quote_volume_24h or 0.0)
    return v > float(min_required)


def with_query(path: str, **params: Any) -> str:
    qp = []
    for k, v in params.items():
        if v is None:
            continue
        sv = str(v).strip()
        if sv == "":
            continue
        qp.append(f"{k}={sv}")
    if not qp:
        return path
    return path + "?" + "&".join(qp)


# ----------------------------
# CSV streaming helpers
# ----------------------------
def _ts_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")


def stream_csv(rows: Iterable[Dict[str, Any]], headers: List[str]) -> Iterable[bytes]:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=headers, extrasaction="ignore", quoting=csv.QUOTE_MINIMAL)

    writer.writeheader()
    yield buf.getvalue().encode("utf-8-sig")
    buf.seek(0)
    buf.truncate(0)

    for r in rows:
        writer.writerow({h: r.get(h, "") for h in headers})
        yield buf.getvalue().encode("utf-8")
        buf.seek(0)
        buf.truncate(0)


# ----------------------------
# Top coins auto-update (CoinGecko -> config.yaml)
# ----------------------------
async def maybe_update_top_coins_config() -> None:
    """
    If enabled, fetch Top-N symbols from CoinGecko and write them into cfg['symbols']['coins'].
    Controlled entirely via config.yaml.
    """
    top_cfg = cfg.get("topcoins", {}) or {}
    if not bool(top_cfg.get("enabled", False)):
        return

    n = int(top_cfg.get("n", 500))
    target_path = str(top_cfg.get("write_to", "symbols.coins"))
    # only supports "symbols.coins" for now (no overengineering)
    if target_path != "symbols.coins":
        return

    # Optional: skip update if already present and large enough
    existing = cfg.get("symbols", {}).get("coins", [])
    if isinstance(existing, list) and len(existing) >= n and not bool(top_cfg.get("force", False)):
        return

    api_cfg = top_cfg.get("coingecko", {}) or {}
    tc = TopCoinsConfig(
        base_url=str(api_cfg.get("base_url", "https://api.coingecko.com/api/v3")),
        vs_currency=str(api_cfg.get("vs_currency", "usd")),
        order=str(api_cfg.get("order", "market_cap_desc")),
        per_page=int(api_cfg.get("per_page", 250)),
        timeout_s=float(api_cfg.get("timeout_s", 20.0)),
        polite_sleep_s=float(api_cfg.get("polite_sleep_s", 0.35)),
    )

    syms = await fetch_top_coin_symbols(tc, n=n)
    if not syms:
        return

    # write into in-memory cfg
    cfg.setdefault("symbols", {})
    cfg["symbols"]["coins"] = syms
    cfg.setdefault("topcoins", {})
    cfg["topcoins"]["last_updated_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # persist to YAML
    try:
        write_config(cfg)
    except Exception:
        # If write fails, keep running with in-memory updated cfg anyway.
        pass


# ----------------------------
# Lifecycle
# ----------------------------
@app.on_event("startup")
async def on_startup() -> None:
    global scheduler, cfg, APP_TZ

    # 1) maybe update YAML + in-memory cfg
    await maybe_update_top_coins_config()

    # 2) refresh timezone if changed (rare)
    APP_TZ = ZoneInfo(cfg.get("app", {}).get("timezone", "Europe/Berlin"))

    # 3) create scheduler with final cfg
    scheduler = Scheduler(cfg=cfg, store=store)

    try:
        await scheduler.tick_once()
    except Exception:
        pass
    scheduler.start()


@app.on_event("shutdown")
async def on_shutdown() -> None:
    global scheduler
    if scheduler is not None:
        await scheduler.close()


# ----------------------------
# Pages
# ----------------------------
@app.get("/", response_class=HTMLResponse)
async def index(
    request: Request,
    min_vol: str | None = Query(default=None, description="Override min 24h quote volume, e.g. 10M, 250K"),
) -> HTMLResponse:
    coins: List[str] = [_norm_coin(c) for c in list(cfg.get("symbols", {}).get("coins", []))]
    coins = [c for c in coins if c]
    exchanges: List[str] = [ex for ex in ("binance", "mexc") if cfg["exchanges"][ex].get("enabled", True)]

    min_required = resolve_min_quote_volume(min_vol)

    grid: List[Dict[str, Any]] = []
    for coin in coins:
        mc = store.market_caps.get(coin)  # may be None
        row_obj: Dict[str, Any] = {"coin": coin, "cells": {}, "_any_pass": False, "market_cap": mc}

        for ex in exchanges:
            r = store.rows.get((ex, coin))
            if not r:
                row_obj["cells"][ex] = {
                    "symbol": "-",
                    "funding_rate": 0.0,
                    "countdown_s": None,
                    "countdown": "00:00",
                    "countdown_class": "",
                    "interval": "-",
                    "quote_volume24_raw": 0.0,
                    "ok": False,
                    "error": "no data",
                    "market_cap": mc,
                }
                continue

            countdown_s = compute_countdown_seconds(r.next_settle_ms) if r.next_settle_ms else None
            qv_raw = float(r.quote_volume24 or 0.0)

            cell = {
                "symbol": r.symbol,
                "funding_rate": r.funding_rate,
                "countdown_s": countdown_s,
                "countdown": fmt_countdown_mmss(countdown_s),
                "countdown_class": countdown_class(countdown_s),
                "interval": fmt_interval(r.interval_minutes),
                "quote_volume24_raw": qv_raw,
                "ok": r.ok,
                "error": r.error or "",
                "market_cap": mc,
            }
            row_obj["cells"][ex] = cell

            if r.ok and passes_volume(qv_raw, min_required):
                row_obj["_any_pass"] = True

        if row_obj["_any_pass"] or min_required <= 0:
            grid.append(row_obj)

    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "title": cfg["app"]["title"],
            "timezone": str(APP_TZ),
            "exchanges": exchanges,
            "grid": grid,
            "generated_at": fmt_ts(now_ms()),
            "min_vol": min_vol or "",
            "min_required_quote_volume": min_required,
            "links": {
                "opportunities": with_query("/opportunities", min_vol=min_vol),
                "export_dashboard": with_query("/export/dashboard.csv", min_vol=min_vol),
            },
        },
    )


@app.get("/opportunities", response_class=HTMLResponse)
async def opportunities(
    request: Request,
    balance: float = 1000.0,
    min_vol: str | None = Query(default=None, description="Override min 24h quote volume, e.g. 10M, 250K"),
) -> HTMLResponse:
    # keep your current logic here (unchanged for this step)
    # (you already have the adjusted version in your file)
    exchanges: List[str] = [ex for ex in ("binance", "mexc") if cfg["exchanges"][ex].get("enabled", True)]
    min_required = resolve_min_quote_volume(min_vol)

    by_coin: Dict[str, Dict[str, Any]] = {}

    for r in list(store.rows.values()):
        if not r.ok or not r.next_settle_ms:
            continue

        qv_raw = float(r.quote_volume24 or 0.0)
        if min_required > 0 and not passes_volume(qv_raw, min_required):
            continue

        opp = build_opportunity(
            exchange=r.exchange,
            coin=r.coin,
            symbol=r.symbol,
            funding_rate=float(r.funding_rate),
            countdown_seconds=compute_countdown_seconds(r.next_settle_ms),
            cfg=cfg,
            balance=float(balance),
        )
        if not opp:
            continue

        d = dict(opp.__dict__)
        coin = _norm_coin(d.get("coin") or r.coin)
        ex = str(d.get("exchange") or r.exchange).strip().lower()

        side = "Short" if float(d.get("funding_rate", 0.0)) > 0 else "Long"

        if coin not in by_coin:
            by_coin[coin] = {"coin": coin, "ex": {}, "side": side, "_next_s": None}

        cd_s = d.get("countdown_seconds")
        cd_s = int(cd_s) if isinstance(cd_s, (int, float)) else None
        if cd_s is not None:
            cur_min = by_coin[coin]["_next_s"]
            by_coin[coin]["_next_s"] = cd_s if cur_min is None else min(cur_min, cd_s)

        by_coin[coin]["ex"][ex] = {
            "ok": True,
            "exchange": ex,
            "coin": coin,
            "symbol": d.get("symbol", r.symbol),
            "funding_rate": float(d.get("funding_rate", 0.0)),
            "countdown_seconds": cd_s if cd_s is not None else "",
            "countdown": fmt_countdown_mmss(cd_s),
            "countdown_class": countdown_class(cd_s),
            "interval": fmt_interval(getattr(r, "interval_minutes", 0) or 0),
            "recommended_leverage": d.get("recommended_leverage", "-"),
            "fees_display": d.get("fees_display", "-"),
            "balance_display": d.get("balance_display", "-"),
            "profit_display": d.get("profit_display", "-"),
        }

    opp_grid: List[Dict[str, Any]] = []
    for coin, payload in by_coin.items():
        row = {"coin": coin, "side": payload["side"], "ex": {}}
        for ex in exchanges:
            row["ex"][ex] = payload["ex"].get(ex)
        row["_next_s"] = payload.get("_next_s")
        opp_grid.append(row)

    def sort_key(x: Dict[str, Any]):
        v = x.get("_next_s")
        return (v is None, v if v is not None else 10**12, x["coin"])

    opp_grid.sort(key=sort_key)

    return templates.TemplateResponse(
        "opportunities.html",
        {
            "request": request,
            "title": cfg["app"]["title"],
            "timezone": str(APP_TZ),
            "balance": balance,
            "opps": [],
            "opp_grid": opp_grid,
            "generated_at": fmt_ts(now_ms()),
            "min_vol": min_vol or "",
            "min_required_quote_volume": min_required,
            "exchanges": exchanges,
            "links": {
                "dashboard": with_query("/", min_vol=min_vol),
                "export_opportunities": with_query("/export/opportunities.csv", min_vol=min_vol, balance=balance),
            },
        },
    )


# ----------------------------
# Export Router (filtered)
# ----------------------------
export_router = APIRouter(prefix="/export", tags=["export"])


@export_router.get("/dashboard.csv")
async def export_dashboard_csv(
    min_vol: str | None = Query(default=None, description="Override min 24h quote volume, e.g. 10M, 250K"),
) -> StreamingResponse:
    min_required = resolve_min_quote_volume(min_vol)

    out: List[Dict[str, Any]] = []
    for r in store.rows.values():
        qv = float(r.quote_volume24 or 0.0)
        if min_required > 0 and not passes_volume(qv, min_required):
            continue

        countdown_s = compute_countdown_seconds(r.next_settle_ms) if r.next_settle_ms else None
        out.append(
            {
                "exchange": r.exchange,
                "coin": r.coin,
                "symbol": r.symbol,
                "funding_rate": r.funding_rate,
                "next_settle": fmt_ts(r.next_settle_ms),
                "countdown_s": countdown_s if countdown_s is not None else "",
                "interval_minutes": r.interval_minutes,
                "volume_24h": r.volume24,
                "quote_volume_24h": r.quote_volume24,
                "last_updated": fmt_ts(r.last_updated_ms),
                "ok": r.ok,
                "error": r.error or "",
            }
        )

    out.sort(key=lambda x: (x["coin"], x["exchange"]))

    headers = [
        "exchange",
        "coin",
        "symbol",
        "funding_rate",
        "next_settle",
        "countdown_s",
        "interval_minutes",
        "volume_24h",
        "quote_volume_24h",
        "last_updated",
        "ok",
        "error",
    ]

    filename = f"dashboard_{_ts_utc()}Z.csv"
    return StreamingResponse(
        stream_csv(out, headers),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@export_router.get("/opportunities.csv")
async def export_opportunities_csv(
    balance: float = Query(default=1000.0),
    min_vol: str | None = Query(default=None, description="Override min 24h quote volume, e.g. 10M, 250K"),
) -> StreamingResponse:
    min_required = resolve_min_quote_volume(min_vol)

    rows = list(store.rows.values())
    opps: List[Opportunity] = []

    for r in rows:
        if not r.ok or not r.next_settle_ms:
            continue

        qv = float(r.quote_volume24 or 0.0)
        if min_required > 0 and not passes_volume(qv, min_required):
            continue

        opp = build_opportunity(
            exchange=r.exchange,
            coin=r.coin,
            symbol=r.symbol,
            funding_rate=float(r.funding_rate),
            countdown_seconds=compute_countdown_seconds(r.next_settle_ms),
            cfg=cfg,
            balance=float(balance),
        )
        if opp:
            opps.append(opp)

    opps.sort(key=lambda o: (-o.expected_net_pct, o.countdown_seconds))

    out: List[Dict[str, Any]] = [dict(o.__dict__) for o in opps]

    preferred = [
        "exchange",
        "coin",
        "symbol",
        "funding_rate",
        "countdown_seconds",
        "expected_net_pct",
        "fees_pct",
        "expected_net_usd",
    ]
    all_keys: List[str] = []
    seen = set()
    for k in preferred:
        for d in out:
            if k in d and k not in seen:
                all_keys.append(k)
                seen.add(k)
                break
    for d in out:
        for k in d.keys():
            if k not in seen:
                all_keys.append(k)
                seen.add(k)

    filename = f"opportunities_{_ts_utc()}Z.csv"
    return StreamingResponse(
        stream_csv(out, all_keys),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


app.include_router(export_router)