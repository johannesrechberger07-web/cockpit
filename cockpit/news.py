"""Nachrichten holen (RSS) und mit Claude auf Aktien-Auswirkungen analysieren."""
from __future__ import annotations

import json
import os
import re
import xml.etree.ElementTree as ET

from cockpit.http import get_text, post_json

TICKER_RSS = "https://feeds.finance.yahoo.com/rss/2.0/headline?s={t}&region=US&lang=en-US"
MARKET_RSS = [
    "https://feeds.finance.yahoo.com/rss/2.0/headline?s=%5EGSPC&region=US&lang=en-US",
    "https://www.cnbc.com/id/100003114/device/rss/rss.html",
    "https://feeds.content.dowjones.io/public/rss/mw_topstories",
]
API = "https://api.anthropic.com/v1/messages"
MODEL = os.environ.get("CLAUDE_MODEL", "claude-haiku-5-5")


def parse_rss(xml: str) -> list[dict]:
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return []
    out = []
    for it in root.iter("item"):
        title = " ".join((it.findtext("title") or "").split())
        if title:
            out.append({"title": title, "link": (it.findtext("link") or "").strip(),
                        "published": (it.findtext("pubDate") or "").strip()})
    return out


def _safe(url: str) -> list[dict]:
    try:
        return parse_rss(get_text(url))
    except Exception:
        return []


def fetch_ticker_news(ticker: str, limit: int = 6) -> list[dict]:
    return _safe(TICKER_RSS.format(t=ticker.upper()))[:limit]


def fetch_market_news(limit: int = 25) -> list[dict]:
    seen, out = set(), []
    for url in MARKET_RSS:
        for i in _safe(url):
            if i["title"] not in seen:
                seen.add(i["title"])
                out.append(i)
    return out[:limit]


def extract_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return {}
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return {}


PROMPT = """Du analysierst Finanznachrichten für einen privaten Anleger in Österreich (Haltedauer Tage bis Wochen).
Antworte NUR mit JSON in genau diesem Format, Texte auf Deutsch, kurz und sachlich:
{{"markt": [{{"titel": "deutsche Überschrift", "zusammenfassung": "1-2 Sätze: was passiert ist und warum es für Aktien wichtig ist",
  "link": "Link der Originalmeldung", "aktien": [{{"ticker": "US-Ticker", "richtung": "positiv|negativ", "staerke": 1-3, "grund": "ein Satz"}}]}}],
 "ticker": {{"TICKER": {{"stimmung": "positiv|neutral|negativ", "grund": "ein Satz"}}}}}}
Regeln: Nimm nur die bis zu 8 Marktmeldungen mit dem größten Einfluss auf einzelne Aktien oder Branchen.
Nenne nur Ticker, die du sicher zuordnen kannst. "negativ" bei "ticker" nur bei klar schlechten Nachrichten
(Betrug, Klagen mit großem Risiko, Gewinnwarnung, Rückruf, Pleitegefahr). Keine Kaufempfehlungen, nur Einordnung.

MARKTMELDUNGEN:
{market}

MELDUNGEN JE TICKER:
{tickers}"""


def analyze(market: list[dict], per_ticker: dict[str, list[dict]], api_key: str) -> dict:
    if not api_key:
        return {}
    m = "\n".join(f"- {i['title']} ({i['link']})" for i in market) or "(keine)"
    t = "\n".join(f"{k}:\n" + "\n".join(f"  - {i['title']}" for i in v) for k, v in per_ticker.items() if v) or "(keine)"
    payload = {"model": MODEL, "max_tokens": 4000,
               "messages": [{"role": "user", "content": PROMPT.format(market=m, tickers=t)}]}
    try:
        res = post_json(API, payload, {"x-api-key": api_key, "anthropic-version": "2023-06-01"})
        text = "".join(b.get("text", "") for b in res.get("content", []) if b.get("type") == "text")
        return extract_json(text)
    except Exception as e:
        return {"fehler": f"Analyse fehlgeschlagen: {e}"}
