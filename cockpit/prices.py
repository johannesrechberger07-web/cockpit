"""Tageskurse (1 Jahr) holen: Yahoo Finance, Ausweichquelle Stooq."""
from __future__ import annotations

import csv
import io
from datetime import date, datetime, timezone

from cockpit.http import get_json, get_text

YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/{t}?range=1y&interval=1d"
STOOQ = "https://stooq.com/q/d/l/?s={t}.us&i=d"

# durchschnittlicher Handelsumsatz in $ pro Tag (letzte 20 Tage), wird von get_history befüllt
DOLLAR_VOLUME: dict[str, float] = {}


def avg_dollar_volume(rows: list[tuple[float, float]], days: int = 20) -> float | None:
    vals = [c * v for c, v in rows if c and v][-days:]
    return round(sum(vals) / len(vals), 0) if vals else None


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
        js = get_json(YAHOO.format(t=ticker.upper()))
        h = parse_yahoo(js)
        if h:
            try:
                q = js["chart"]["result"][0]["indicators"]["quote"][0]
                dv = avg_dollar_volume(list(zip(q["close"], q["volume"])))
                if dv is not None:
                    DOLLAR_VOLUME[ticker.upper()] = dv
            except (KeyError, IndexError, TypeError):
                pass
            return h
    except Exception:
        pass
    try:
        text = get_text(STOOQ.format(t=ticker.lower()))
        rows = [(float(r.get("Close") or 0), float(r.get("Volume") or 0)) for r in csv.DictReader(io.StringIO(text)) if r.get("Close")]
        dv = avg_dollar_volume(rows)
        if dv is not None:
            DOLLAR_VOLUME[ticker.upper()] = dv
        return parse_stooq(text)
    except Exception:
        return []
