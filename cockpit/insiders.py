"""Insider-Käufe von openinsider.com lesen und zu Clustern zusammenfassen."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from html.parser import HTMLParser

from cockpit.http import get_text

# Käufe (xp=1), gemeldet in den letzten 14 Tagen, ab 25.000 $
PURCHASES_URL = (
    "http://openinsider.com/screener?s=&o=&pl=&ph=&ll=&lh=&fd=14&fdr=&td=0&tdr=&fdlyl=&fdlyh="
    "&daysago=&xp=1&vl=25&vh=&ocl=&och=&sic1=-1&sicl=100&sich=9999&grp=0&nfl=&nfh=&nil=&nih="
    "&nol=&noh=&v2l=&v2h=&oc2l=&oc2h=&sortcol=0&cnt=1000&page=1"
)
# Verkäufe (xs=1) für einen Ticker, letzte 14 Tage
SALES_URL = "http://openinsider.com/screener?s={ticker}&fd=14&xs=1&cnt=100"

COLUMNS = {
    "filing date": "filing_date",
    "trade date": "trade_date",
    "ticker": "ticker",
    "company name": "company",
    "insider name": "insider",
    "title": "title",
    "trade type": "trade_type",
    "price": "price",
    "qty": "qty",
    "value": "value",
    "δown": "delta_own",   # Zuwachs des Bestands in % ("New" = neue Position)
}
EXEC_RE = re.compile(r"\b(CEO|CFO|COO|Pres|President|Chairman|COB|Chief)\b", re.I)


class _TableParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.in_table = 0
        self.headers: list[str] = []
        self.rows: list[list[str]] = []
        self._cell: list[str] | None = None
        self._row: list[str] | None = None
        self._is_header = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "table" and "tinytable" in (a.get("class") or ""):
            self.in_table += 1
        elif not self.in_table:
            return
        elif tag == "tr":
            self._row = []
        elif tag in ("td", "th"):
            self._cell = []
            self._is_header = tag == "th"

    def handle_endtag(self, tag):
        if not self.in_table:
            return
        if tag == "table":
            self.in_table -= 1
        elif tag in ("td", "th") and self._cell is not None and self._row is not None:
            text = " ".join("".join(self._cell).replace("\xa0", " ").split())
            self._row.append(text)
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._is_header and not self.headers:
                self.headers = [h.lower() for h in self._row]
            elif self._row:
                self.rows.append(self._row)
            self._row = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)


def _num(s: str) -> float | None:
    s = re.sub(r"[^0-9.\-]", "", s or "")
    try:
        return float(s) if s not in ("", "-", ".") else None
    except ValueError:
        return None


def _date(s: str) -> date | None:
    try:
        return datetime.strptime((s or "")[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def parse_table(html: str) -> list[dict]:
    p = _TableParser()
    p.feed(html)
    if not p.headers:
        return []
    idx = {COLUMNS[h]: i for i, h in enumerate(p.headers) if h in COLUMNS}
    out = []
    for row in p.rows:
        if len(row) < len(p.headers):
            continue
        r = {k: row[i] for k, i in idx.items()}
        for k in ("price", "qty", "value"):
            if k in r:
                r[k] = _num(r[k])
        if "value" in r and r["value"] is not None:
            r["value"] = abs(r["value"])
        for k in ("trade_date", "filing_date"):
            if k in r:
                r[k] = _date(r[k])
        if r.get("ticker") and r.get("trade_date"):
            out.append(r)
    return out


def delta_own(s) -> float | None:
    """Bestandszuwachs in % aus OpenInsider ("+15%", "New" = neue Position -> 100)."""
    s = str(s or "").strip()
    if s.lower().startswith("new"):
        return 100.0
    try:
        return max(0.0, min(100.0, float(s.replace("%", "").replace("+", "").replace(",", ""))))
    except ValueError:
        return None


def build_clusters(trades: list[dict], days: int = 14, today: date | None = None) -> list[dict]:
    today = today or date.today()
    since = today - timedelta(days=days)
    groups: dict[str, list[dict]] = {}
    for t in trades:
        if not str(t.get("trade_type", "")).startswith("P"):
            continue
        if t["trade_date"] < since:
            continue
        groups.setdefault(t["ticker"], []).append(t)
    out = []
    for ticker, ts in groups.items():
        ts.sort(key=lambda t: (t["trade_date"], t.get("filing_date") or t["trade_date"]))
        last = ts[-1]
        insiders = sorted({t["insider"] for t in ts})
        titles = " ".join(t.get("title") or "" for t in ts)
        down = [x for x in (delta_own(t.get("delta_own")) for t in ts) if x is not None]
        out.append({
            "ticker": ticker,
            "company": last.get("company", ticker),
            "insiders": [{"name": n, "title": next(t.get("title", "") for t in ts if t["insider"] == n)} for n in insiders],
            "n_insiders": len(insiders),
            "has_exec": any(EXEC_RE.search(t.get("title") or "") for t in ts),
            "total_value": round(sum(t.get("value") or 0 for t in ts), 2),
            "last_trade_date": last["trade_date"],
            "last_trade_price": last.get("price"),
            "last_filing_date": max((t.get("filing_date") or t["trade_date"]) for t in ts),
            # zusätzliche Merkmale für das Rückblick-Modell (gleich berechnet wie in backtest.py)
            "first_trade_date": ts[0]["trade_date"],
            "ceo": "CEO" in titles.upper(),
            "ten_pct": "10%" in titles,
            "delta_own": max(down) if down else None,
            "days_to_file": round(sum(((t.get("filing_date") or t["trade_date"]) - t["trade_date"]).days for t in ts) / len(ts), 2),
        })
    out.sort(key=lambda c: (-c["n_insiders"], -c["total_value"]))
    return out


def fetch_purchases() -> list[dict]:
    return parse_table(get_text(PURCHASES_URL))


def fetch_sales(ticker: str) -> list[dict]:
    rows = parse_table(get_text(SALES_URL.format(ticker=ticker)))
    return [r for r in rows if str(r.get("trade_type", "")).startswith("S")]
