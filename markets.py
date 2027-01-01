"""Watchlist quotes and price changes for the morning digest."""

import calendar
import logging
import math
import re
from decimal import Decimal
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests
import yaml

LOG = logging.getLogger("curator.markets")
KST = ZoneInfo("Asia/Seoul")
CHART = "https://query1.finance.yahoo.com/v8/finance/chart/"
ERRORS = (requests.RequestException, ValueError, TypeError, KeyError, IndexError, OverflowError, OSError)


@dataclass(frozen=True)
class Asset:
    symbol: str
    name: str
    unit: str = ""
    is_yield: bool = False
    decimals: int = 2


def load_watchlist(path: Path) -> tuple[list[str], list[Asset]]:
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(config, dict) or not isinstance(config.get("assets"), list):
        raise ValueError("Expected an assets list")
    periods = config.get("periods", ["1D", "1W", "YTD"])
    if (not isinstance(periods, list) or not periods
            or any(p not in ("1D", "1W", "1M", "YTD", "1Y") for p in periods)
            or len(set(periods)) != len(periods)):
        raise ValueError("Invalid periods")
    assets = []
    for row in config["assets"]:
        if not isinstance(row, dict) or row.keys() - {"symbol", "name", "type", "unit", "decimals"}:
            raise ValueError("Invalid asset fields")
        symbol = row.get("symbol")
        if not isinstance(symbol, str) or not re.fullmatch(r"[A-Za-z0-9^][A-Za-z0-9.^=_&-]{0,39}", symbol):
            raise ValueError("Invalid symbol")
        name = row.get("name", symbol)
        unit = row.get("unit", "")
        kind = row.get("type", "price")
        digits = row.get("decimals", 3 if kind == "yield" else 2)
        if (kind not in ("price", "yield") or type(digits) is not int or not 0 <= digits <= 10
                or not isinstance(name, str) or not name.strip() or not isinstance(unit, str)
                or not (name + unit).isprintable()):
            raise ValueError("Invalid asset settings")
        assets.append(Asset(symbol, name, unit, kind == "yield", digits))
    return periods, assets


def chart(web, symbol: str, interval: str, span: str) -> tuple[dict, list[tuple[int, float]]]:
    data = web.get(CHART + quote(symbol, safe=""), params={"range": span, "interval": interval}).json()
    results = data["chart"]["result"]
    if not results:
        raise ValueError("Yahoo Finance returned no chart data")
    result = results[0]
    meta = result["meta"]
    if not isinstance(meta, dict) or str(meta["symbol"]).upper() != symbol.upper():
        raise ValueError("Unexpected quote symbol")
    closes = result["indicators"]["quote"][0]["close"]
    values = [(ts, close) for ts, close in zip(result["timestamp"], closes, strict=True)
              if type(ts) is int and type(close) in (int, float) and math.isfinite(close)]
    if not values:
        raise ValueError("No usable prices")
    return meta, sorted(values)


def anchor(day: date, period: str) -> date:
    if period == "1D":
        return day - timedelta(days=1)
    if period == "1W":
        return day - timedelta(days=7)
    if period == "YTD":
        return date(day.year - 1, 12, 31)
    if period == "1Y":
        year, month = day.year - 1, day.month
    else:  # previous calendar month, clamped to its last valid day
        year, month = (day.year, day.month - 1) if day.month > 1 else (day.year - 1, 12)
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def crypto_baseline(web, symbol: str, timestamp: int) -> float | None:
    # Bars are timestamped at the start. Use a completed bar at or just before the target.
    _, bars = chart(web, symbol, "5m", "5d")
    target = timestamp - 86400
    return next((price for ts, price in reversed(bars) if 0 <= target - (ts + 300) < 300), None)


def change(price: float, base: float | None, is_yield: bool) -> str:
    if base is None:
        return "—"
    if is_yield:
        return f"{(price - base) * 100:+.1f} bp"
    if base <= 0:
        return "—"
    return f"{(price / base - 1) * 100:+.2f}%"


def round_large_quote(quote: str) -> str:
    """Round the leading displayed value while preserving its unit."""
    match = re.match(r"-?\d[\d,]*(?:\.\d+)?", quote)
    if not match or "." not in match[0]:
        return quote
    value = Decimal(match[0].replace(",", ""))
    return f"{value:,.0f}{quote[match.end():]}" if abs(value) >= 100 else quote


def asset_line(web, asset: Asset, periods: list[str]) -> tuple[str, bool]:
    meta, bars = chart(web, asset.symbol, "1d", "2y")
    zone = ZoneInfo(meta["exchangeTimezoneName"])
    timestamp = meta["regularMarketTime"]
    price = meta["regularMarketPrice"]
    if type(timestamp) is not int or type(price) not in (int, float) or not math.isfinite(price):
        raise ValueError("Missing quote")
    as_of = datetime.fromtimestamp(timestamp, zone)
    daily = {datetime.fromtimestamp(ts, zone).date(): close for ts, close in bars}
    # Futures sessions may be labeled with the following trading date.
    session = max(as_of.date(), max(daily))
    crypto = meta.get("instrumentType") == "CRYPTOCURRENCY"
    unit = "%" if asset.is_yield else " " + (asset.unit or meta["currency"])
    digits = 0 if abs(price) >= 100 else asset.decimals
    header = f"{asset.name}  {price:,.{digits}f}{unit} · {as_of.astimezone(KST):%Y-%m-%d %H:%M} KST"
    changes = []
    partial = False
    for period in periods:
        label = period
        if crypto and period == "1D":
            label = "≈24h"
            try:
                base = crypto_baseline(web, asset.symbol, timestamp)
            except ERRORS:
                base = None
            if base is None:
                partial = True
        else:
            target = anchor(session, period)
            # Do not silently substitute months-old observations for a missing close.
            base = next((daily[target - timedelta(days=offset)] for offset in range(8)
                         if target - timedelta(days=offset) in daily), None)
        changes.append(f"{label} {change(price, base, asset.is_yield)}")
    return header + "\n" + "  ·  ".join(changes), partial


def market_briefing(web, path: Path, *, quote_errors=None) -> tuple[str, bool]:
    try:
        periods, assets = load_watchlist(path)
    except (OSError, ValueError, yaml.YAMLError):
        LOG.error("Check the watchlist in assets.yaml")
        return "Markets unavailable. Check assets.yaml.", True
    if not assets:
        return "", False
    lines = ["Markets · Yahoo Finance · quotes may be delayed"]
    failed = False
    for asset in assets:
        try:
            line, partial = asset_line(web, asset, periods)
            failed |= partial
            lines.append(line)
        except ERRORS as error:
            reason = type(error).__name__
            status = None
            if isinstance(error, requests.HTTPError) and error.response is not None:
                status = error.response.status_code
                reason = f"HTTP {status}"
            elif isinstance(error, ValueError) and str(error) in (
                    "Yahoo Finance returned no chart data", "Unexpected quote symbol",
                    "No usable prices", "Missing quote"):
                reason = str(error)
            LOG.warning("Quote unavailable for %s (%s)", asset.symbol, reason)
            if quote_errors is not None:
                quote_errors.append({"symbol": asset.symbol, "reason": reason, "http_status": status})
            lines.append(f"{asset.name} · quote unavailable")
            failed = True
    if failed:
        lines.append("Some market data could not be fetched.")
    return "\n\n".join(lines), failed
