"""Bekannte künftige Termine und auffällige Ereignisse (nur Standardbibliothek).

- Quartalszahlen-Termine: Nasdaq-Kalender (auch rückwirkend, mit Überraschung in %).
- Großinvestoren: SEC-Meldungen "Schedule 13D". Wer mehr als 5 % einer US-Firma kauft und Einfluss
  nehmen will, muss das binnen 10 Tagen melden (bekannte Beispiele: aktivistische Fonds, Firmenübernahmen).
"""
from __future__ import annotations

import json
import re
import time
from datetime import date, timedelta
from urllib.parse import urlencode

from cockpit.http import get_text

NASDAQ = "https://api.nasdaq.com/api/calendar/earnings?date={d}"
SEC = "https://efts.sec.gov/LATEST/search-index?"
SEC_FORMS = "SC 13D,SCHEDULE 13D"  # bis Ende 2024 "SC 13D", danach "SCHEDULE 13D"
# Die SEC verlangt eine Kennung; bewusst ohne persönliche Angaben
SEC_HEADERS = {"User-Agent": "insider-cockpit research-bot", "Accept": "application/json"}
NASDAQ_HEADERS = {"Accept": "application/json", "Origin": "https://www.nasdaq.com", "Referer": "https://www.nasdaq.com/"}


def _num(s):
    try:
        return float(str(s).replace("$", "").replace(",", "").replace("(", "-").replace(")", ""))
    except (TypeError, ValueError):
        return None


def parse_earnings_day(js: dict) -> list[dict]:
    rows = ((js or {}).get("data") or {}).get("rows") or []
    out = []
    for r in rows:
        sym = str(r.get("symbol") or "").strip().upper()
        if sym:
            out.append({"ticker": sym, "surprise": _num(r.get("surprise")), "zeit": r.get("time") or ""})
    return out


def fetch_earnings_day(d: date) -> list[dict]:
    txt = get_text(NASDAQ.format(d=d.isoformat()), timeout=30, headers=NASDAQ_HEADERS)
    return parse_earnings_day(json.loads(txt))


def upcoming_earnings(today: date, days: int = 60, fetch=fetch_earnings_day) -> dict[str, str]:
    """{Ticker: nächster Termin (ISO)} für die kommenden Tage (nur Werktage)."""
    out: dict[str, str] = {}
    for k in range(days + 1):
        d = today + timedelta(days=k)
        if d.weekday() >= 5:
            continue
        try:
            for r in fetch(d):
                out.setdefault(r["ticker"], d.isoformat())
        except Exception:  # noqa: BLE001
            continue
    return out


TICKER_RE = re.compile(r"^(.*?)\s+\(([A-Z0-9.\-, ]+)\)\s+\(CIK")


def parse_stake_hit(src: dict) -> dict | None:
    """Eine SEC-Suchtreffer-Zeile -> {ticker, firma, investor, datum, form} (nur Erstmeldungen)."""
    form = src.get("form") or ""
    if form.endswith("/A"):  # Nachträge zu bekannten Beteiligungen
        return None
    names = src.get("display_names") or []
    subject, investor = None, []
    for n in names:
        m = TICKER_RE.match(n)
        if m and subject is None:
            subject = (m.group(1).strip(), m.group(2).split(",")[0].strip())
        else:
            investor.append(re.sub(r"\s+\(CIK.*$", "", n).strip())
    if not subject or not src.get("file_date"):
        return None
    return {"ticker": subject[1], "firma": subject[0], "investor": ", ".join(investor[:2]) or "unbekannt",
            "datum": src["file_date"], "form": form, "id": src.get("adsh") or "",
            "sic": (src.get("sics") or [""])[0]}


def fetch_stakes(start: date, end: date, pause: float = 0.3, max_pages: int = 30) -> list[dict]:
    out, seen = [], set()
    for page in range(max_pages):
        q = urlencode({"forms": SEC_FORMS, "dateRange": "custom", "startdt": start.isoformat(),
                       "enddt": end.isoformat(), "from": page * 100})
        js = json.loads(get_text(SEC + q, timeout=30, headers=SEC_HEADERS))
        hits = (js.get("hits") or {}).get("hits") or []
        for h in hits:
            s = parse_stake_hit(h.get("_source") or {})
            if s and (s["ticker"], s["datum"]) not in seen:
                seen.add((s["ticker"], s["datum"]))
                out.append(s)
        if len(hits) < 100:
            break
        time.sleep(pause)
    return sorted(out, key=lambda s: s["datum"], reverse=True)
