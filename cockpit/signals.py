"""Kauf- und Verkaufsregeln (offensives Profil, siehe docs/design.md)."""
from __future__ import annotations

from datetime import date

MIN_VALUE = 100_000
MAX_RISE = 10.0
MAX_DROP = -25.0
MIN_PRICE = 1.0
PUSH_SCORE = 60
STOP = -12.0
PARTIAL = 25.0
TRAIL = 15.0
TIME_DAYS = 84
TIME_MIN_GAIN = 5.0
MAX_POSITIONS = 3
MAX_SHARE = 0.35


def _fmt(x: float) -> str:
    return f"{x:+.1f} %".replace(".", ",")


def buy_signal(cluster: dict, history: list, news_sentiment: str | None) -> dict:
    price = history[-1][1] if history else None
    ref = cluster.get("last_trade_price")
    change = round((price / ref - 1) * 100, 2) if price and ref else None
    closes = [p for _, p in history]
    lo, hi = (min(closes), max(closes)) if closes else (None, None)
    pos52 = (price - lo) / (hi - lo) if closes and hi > lo else None

    n, exe, val = cluster["n_insiders"], cluster["has_exec"], cluster["total_value"]
    fails = []
    if not (n >= 3 or (n >= 2 and exe)):
        fails.append("zu wenige Insider")
    if val < MIN_VALUE:
        fails.append("Kaufvolumen unter 100.000 $")
    if price is None:
        fails.append("kein Kurs verfügbar")
    else:
        if price < MIN_PRICE:
            fails.append("Kurs unter 1 $")
        if change is not None and change > MAX_RISE:
            fails.append(f"schon {_fmt(change)} seit Insider-Kauf")
        if change is not None and change < MAX_DROP:
            fails.append(f"Kurs seit Insider-Kauf {_fmt(change)} eingebrochen – Ursache prüfen")
    if news_sentiment == "negativ":
        fails.append("Nachrichten negativ")

    score = min(n, 5) * 7
    score += 20 if val >= 5e6 else 15 if val >= 1e6 else 10 if val >= 250e3 else 5 if val >= 100e3 else 0
    score += 15 if exe else 0
    if change is not None:
        score += 15 if change <= 0 else 10 if change <= 5 else 5 if change <= MAX_RISE else 0
    if pos52 is not None:
        score += 10 if pos52 < 0.25 else 5 if pos52 < 0.5 else 0
    score += 5 if news_sentiment == "positiv" else 0

    reasons = [f"{n} Insider kaufen", f"zusammen {val:,.0f} $".replace(",", ".")]
    if exe:
        reasons.append("Chef (CEO/CFO/Präsident) kauft mit")
    if change is not None:
        reasons.append(f"Kurs seit Insider-Kauf {_fmt(change)}")
    if pos52 is not None and pos52 < 0.25:
        reasons.append("nahe am 52-Wochen-Tief")
    return {
        "eligible": not fails, "score": score, "reasons": reasons, "fails": fails,
        "price": price, "change_since": change, "low52": lo, "high52": hi,
    }


def sell_signals(position: dict, history: list, news_sentiment: str | None,
                 insider_sells: int, today: date) -> list[dict]:
    if not history:
        return []
    entry = float(position["kaufkurs"])
    edate = date.fromisoformat(position["kaufdatum"])
    price = history[-1][1]
    gain = round((price / entry - 1) * 100, 2)
    high = max([entry] + [p for d, p in history if d >= edate])
    out = []
    if gain <= STOP:
        out.append({"kind": "STOP", "text": f"Stop-Loss erreicht ({_fmt(gain)}). Verkaufen, um den Verlust zu begrenzen."})
    if high >= entry * (1 + PARTIAL / 100) and price <= high * (1 - TRAIL / 100):
        out.append({"kind": "NACHLAUF", "text": f"Kurs {TRAIL:.0f} % unter dem Hoch ({high:.2f} $)".replace(".", ",") + f". Rest verkaufen, Gewinn sichern ({_fmt(gain)})."})
    if gain >= PARTIAL and not position.get("teilverkauft"):
        out.append({"kind": "TEILVERKAUF", "text": f"{_fmt(gain)} erreicht. Hälfte verkaufen, Rest laufen lassen."})
    if (today - edate).days >= TIME_DAYS and gain < TIME_MIN_GAIN:
        out.append({"kind": "ZEIT", "text": f"Seit {(today - edate).days} Tagen kaum Bewegung ({_fmt(gain)}). Geld besser neu einsetzen."})
    if news_sentiment == "negativ":
        out.append({"kind": "NEWS", "text": "Stark negative Nachrichten. Position prüfen."})
    if insider_sells >= 2:
        out.append({"kind": "INSIDER", "text": f"{insider_sells} Insider verkaufen. Position prüfen."})
    return out


def position_size(capital: float, positions: list[dict]) -> float:
    if len(positions) >= MAX_POSITIONS:
        return 0
    free = capital - sum(float(p.get("einsatz_eur") or 0) for p in positions)
    return round(max(0.0, min(capital * MAX_SHARE, free)), 2)
