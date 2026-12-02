"""Live-Einschätzung: Merkmale eines aktuellen Signals wie im Rückblick berechnen und
mit dem dort gelernten Modell (data/model.json) die historische Gewinnquote ablesen."""
from __future__ import annotations

import json
import math
import statistics
from datetime import date, timedelta
from pathlib import Path

from cockpit.backtest import FEATURES, _x, predict
from cockpit.http import get_text
from cockpit.insiders import parse_table

PRIOR_URL = "http://openinsider.com/screener?s={t}&fd=730&xp=1&cnt=500"


def load(root: Path | str = ".") -> dict | None:
    try:
        m = json.loads((Path(root) / "data" / "model.json").read_text(encoding="utf-8"))
        return m if m.get("features") and m.get("stufen") else None
    except Exception:
        return None


def _on_or_before(hist, d):
    best = None
    for i, (dd, _) in enumerate(hist):
        if dd <= d:
            best = i
        else:
            break
    return best


def prior_buys(ticker: str, first_trade: date) -> int | None:
    """Anzahl Meldetage mit Insider-Käufen 15–365 Tage vor diesem Cluster (wie im Rückblick)."""
    try:
        rows = parse_table(get_text(PRIOR_URL.format(t=ticker)))
    except Exception:
        return None
    lo, hi = first_trade - timedelta(days=365), first_trade - timedelta(days=14)
    return len({r["filing_date"] for r in rows if str(r.get("trade_type", "")).startswith("P")
                and r.get("filing_date") and lo <= r["trade_date"] < hi})


def live_row(c: dict, hist: list, spy: list, dollar_vol, n_prior=None) -> dict:
    """Eine Zeile im Format von data/backtest/signals.csv (Texte wie csv), damit FEATURES passen."""
    closes = [p for _, p in hist]
    row = {"n_insiders": c["n_insiders"], "total_value": c["total_value"], "has_exec": str(bool(c.get("has_exec"))),
           "ceo": str(bool(c.get("ceo"))), "ten_pct": str(bool(c.get("ten_pct"))), "raw_price": c.get("last_trade_price"),
           "delta_own": c.get("delta_own"), "days_to_file": c.get("days_to_file"), "dollar_vol": dollar_vol,
           "n_prior_year": n_prior}
    if len(closes) >= 61:
        px = closes[-1]
        j = _on_or_before(hist, c["last_trade_date"])
        w = closes[-252:]
        rets = [closes[k] / closes[k - 1] - 1 for k in range(len(closes) - 20, len(closes))]
        row.update(change_since=(px / closes[j] - 1) * 100 if j is not None else None,
                   pos52=(px - min(w)) / (max(w) - min(w)) if max(w) > min(w) else None,
                   trend20=(px / closes[-21] - 1) * 100, trend60=(px / closes[-61] - 1) * 100,
                   vol20=statistics.pstdev(rets) * math.sqrt(252) * 100)
    sc = [p for _, p in spy]
    if len(sc) >= 200:
        row["spy_above_200"] = int(sc[-1] > statistics.mean(sc[-200:]))
    if len(sc) >= 21:
        row["spy_ret20"] = (sc[-1] / sc[-21] - 1) * 100
    return {k: v for k, v in row.items() if v is not None}


def assess(model: dict, row: dict) -> dict | None:
    x = _x(row, model["features"])
    if x is None:
        return None
    p = predict(model, x)
    stufe = next((s for s in model["stufen"] if p <= s["bis"]), model["stufen"][-1])
    return {"chance": round(100 * p), "stufe": stufe, "n_modell": model.get("n")}


def needs_prior(model: dict | None) -> bool:
    return bool(model) and "prior_buys" in model["features"]


__all__ = ["load", "live_row", "assess", "prior_buys", "needs_prior", "FEATURES"]
