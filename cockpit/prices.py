"""Tageskurse (1 Jahr) holen: Yahoo Finance, Ausweichquelle Stooq."""
from __future__ import annotations

import csv
import io
from datetime import date, datetime, timezone

from cockpit.http import get_json, get_text

YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/{t}?range=1y&interval=1d"
STOOQ = "https://stooq.com/q/d/l/?s={t}.us&i=d"


def parse_yahoo(js: dict) -> list[tuple[date, float]]:
    try:
        res = js["chart"]["result"][0]
        ts = res["timestamp"]
        closes = res["indicators"]["quote"][0]["close"]
    except (KeyError, IndexError, TypeError):
        return []
    out = []
    for t, c in zip(ts, closes):
        if c:
            out.append((datetime.fromtimestamp(t, tz=timezone.utc).date(), round(float(c), 4)))
    return out


def parse_stooq(text: str) -> list[tuple[date, float]]:
    out = []
    for row in csv.DictReader(io.StringIO(text)):
        try:
            c = float(row.get("Close") or 0)
            d = datetime.strptime(row["Date"], "%Y-%m-%d").date()
        except (ValueError, KeyError, TypeError):
            continue
        if c > 0:
            out.append((d, c))
    return out


def get_history(ticker: str) -> list[tuple[date, float]]:
    try:
        h = parse_yahoo(get_json(YAHOO.format(t=ticker.upper())))
        if h:
            return h
    except Exception:
        pass
    try:
        return parse_stooq(get_text(STOOQ.format(t=ticker.lower())))
    except Exception:
        return []
