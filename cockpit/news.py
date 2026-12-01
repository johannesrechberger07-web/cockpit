"""Nachrichten holen (RSS) und auf Aktien-Auswirkungen analysieren.

Ohne ANTHROPIC_API_KEY läuft eine kostenlose Stichwort-Analyse, mit Schlüssel analysiert Claude.
"""
from __future__ import annotations

import json
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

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


# --- Kostenlose Stichwort-Analyse (ohne KI) -------------------------------------------
# (Muster, Gewicht, deutsche Beschreibung). Gewicht 3 = Ereignis mit klarer Tragweite,
# 2 = deutliches Signal, 1 = schwaches Signal. Nur Gewicht-3-Ereignisse auf der Minus-Seite
# markieren eine Aktie als "negativ" (das blockiert Kaufsignale), Kursbewegungen allein nicht.
NEGATIVE = [
    (r"bankrupt\w*|chapter 11|insolven\w*", 3, "Insolvenz"),
    (r"going concern", 3, "Zweifel am Fortbestand"),
    (r"fraud\w*|accounting irregularit\w*|\brestat(e|es|ed|ement)\b", 3, "Betrug oder Bilanzprobleme"),
    (r"\b(sec|doj|ftc|federal) (probe|investigation|charges?)|subpoena\w*|under investigation", 3, "Ermittlungen"),
    (r"class action|securities (lawsuit|suit)", 3, "Sammelklage"),
    (r"\b(cuts?|lowers?|slashes?|withdraws?|suspends?) (its |full-year |annual )?(guidance|outlook|forecast)|(guidance|outlook|forecast) cut|profit warning", 3, "Prognose gesenkt"),
    (r"\brecall(s|ed)?\b", 3, "Rückruf"),
    (r"delist\w*|nasdaq (deficiency|notice)", 3, "Börsenrückzug droht"),
    # nur eindeutige Formulierungen: "Default Chance" in einer Meldung über eine andere Firma darf nicht blockieren
    (r"\bdefaults on\b|\bdefaulted\b|\bin default\b|missed (a |its )?(debt|interest|loan) payment", 3, "Zahlungsausfall"),
    (r"\b(fda|regulators?) (rejects?|declines?)|complete response letter|clinical hold|trial (fails?|failed)", 3, "Rückschlag bei Zulassung"),
    (r"\bdowngrade\w*|\bcut to (sell|underperform|neutral|hold)", 2, "Herabstufung"),
    (r"\bmiss(es|ed)? (estimates|expectations|forecasts?)|falls? short", 2, "Erwartungen verfehlt"),
    (r"lawsuits?\b|\bsue[sd]?\b", 2, "Klage"),
    (r"\blayoffs?\b|job cuts|cuts? [\d,]+ jobs", 2, "Stellenabbau"),
    (r"\b(public|stock|share|secondary|equity) offering|(common )?stock financing|private placement|registered direct|\bdilut\w*", 2, "Neue Aktien (Verwässerung)"),
    (r"\b(ceo|cfo|chief executive|chief financial officer)\b.*\b(resigns?|steps down|ousted|departs?)\b", 2, "Chef geht"),
    (r"short.seller|short report", 2, "Leerverkäufer-Bericht"),
    (r"\b(plunge|plummet|tumble|collapse|sink|slump|tank)s?\b|\bcrash(es|ed)?\b", 2, "starker Rückgang"),
    (r"\b(falls?|drops?|declines?|slides?|dips?)\b", 1, "Rückgang"),
    (r"\bwarns?\b|weak (demand|guidance|outlook)|\bdelay(s|ed)?\b", 1, "Warnung oder Verzögerung"),
]
POSITIVE = [
    (r"to be acquired|agrees? to (be )?(bought|acquired|buy|acquire)|\bbuyout\b|takeover (bid|offer)|merger agreement", 3, "Übernahme"),
    (r"\b(fda|ema) (approv\w*|clear\w*)|receives? (fda )?approval|wins? (fda )?approval", 3, "Zulassung"),
    (r"\b(raises?|lifts?|boosts?|increases?|hikes?) (its |full-year |annual )?(guidance|outlook|forecast)", 3, "Prognose erhöht"),
    (r"record (revenue|sales|profit|quarter)", 2, "Rekordzahlen"),
    (r"\bbeats?\b|\btops? (estimates|expectations)|exceeds? (estimates|expectations)", 2, "Erwartungen übertroffen"),
    (r"\bupgrade\w*|raised to (buy|outperform|overweight)", 2, "Hochstufung"),
    (r"\b(raises?|lifts?|boosts?) (its |the )?price target|price target (raised|hiked|lifted)", 2, "Kursziel erhöht"),
    (r"\bbuyback|share repurchase|\b(raises?|increases?|hikes?) (its |the |quarterly )?dividend|special dividend", 2, "Aktienrückkauf oder höhere Dividende"),
    (r"\b(wins?|awarded|secures?|lands?)\b.*\b(contract|order)\b|partnership with", 2, "Neuer Auftrag oder Partner"),
    (r"\binsiders? (buy|buys|bought|purchase)", 1, "Insider kaufen"),
    (r"\b(surge|soar|skyrocket|jump|rocket|spike)s?\b|\b(surged|soared|jumped)\b", 2, "starker Anstieg"),
    (r"\b(rises?|gains?|climbs?|rall(y|ies))\b", 1, "Anstieg"),
]
_NEG = [(re.compile(p, re.I), w, d) for p, w, d in NEGATIVE]
_POS = [(re.compile(p, re.I), w, d) for p, w, d in POSITIVE]
MAX_AGE_DAYS = 14


def score_headline(title: str) -> tuple[int, int, list[str]]:
    """(Summe, stärkstes Minus-Gewicht, gefundene Stichworte) einer Schlagzeile."""
    total, worst, found = 0, 0, []
    for rx, w, d in _POS:
        if rx.search(title):
            total += w
            found.append(d)
    for rx, w, d in _NEG:
        if rx.search(title):
            total -= w
            worst = max(worst, w)
            found.append(d)
    return total, worst, found


def _recent(item: dict, now: datetime) -> bool:
    try:
        when = parsedate_to_datetime(item.get("published") or "")
    except (TypeError, ValueError, IndexError):
        return True  # ohne Datum lieber mitnehmen
    if when is None:
        return True
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return now - when <= timedelta(days=MAX_AGE_DAYS)


def _mentions(title: str, ticker: str) -> bool:
    """Marktmeldung nennt den Ticker ausdrücklich, z. B. "(TMS)", "(NASDAQ: TMS)" oder "$TMS"."""
    t = re.escape(ticker)
    return bool(re.search(rf"(\(\s*((NYSE|NASDAQ|AMEX|NYSE American)\s*:\s*)?{t}\s*\)|\${t}\b)", title))


def keyword_analyze(market: list[dict], per_ticker: dict[str, list[dict]], now: datetime | None = None) -> dict:
    """Ordnet Schlagzeilen per Stichwort ein. Gleiches Format wie die Claude-Analyse."""
    now = now or datetime.now(timezone.utc)
    hits: dict[str, dict] = {}   # Titel -> Meldung
    mood: dict[str, dict] = {}   # Ticker -> Stimmung

    def add(item: dict, ticker: str):
        total, worst, found = score_headline(item["title"])
        if total == 0 or not _recent(item, now):
            return
        richtung = "positiv" if total > 0 else "negativ"
        # "stark negativ" (3) blockiert in main.py Kaufsignale: nur bei echtem Ereignis, nie durch Aufaddieren
        staerke = min(3, abs(total)) if total > 0 or worst >= 3 else min(2, abs(total))
        grund = ", ".join(dict.fromkeys(found))
        entry = hits.setdefault(item["title"], {
            "titel": item["title"], "link": item.get("link", ""), "aktien": [], "_score": 0,
            "zusammenfassung": f"Erkannt: {grund}."})
        if all(a["ticker"] != ticker for a in entry["aktien"]):
            entry["aktien"].append({"ticker": ticker, "richtung": richtung, "staerke": staerke, "grund": grund})
        entry["_score"] = max(entry["_score"], abs(total))
        m = mood.setdefault(ticker, {"sum": 0, "worst": 0, "best": 0, "grund": ""})
        m["sum"] += total
        if total < 0 and worst >= 3 and worst > m["worst"]:
            m["worst"], m["grund"] = worst, f"{grund}: „{item['title']}“"
        elif not m["worst"] and abs(total) > m["best"]:
            m["best"], m["grund"] = abs(total), f"{grund}: „{item['title']}“"

    for t, items in per_ticker.items():
        for item in items or []:
            add(item, t.upper())
    for item in market or []:  # Marktmeldungen nur, wenn ein beobachteter Ticker ausdrücklich darin steht
        for t in per_ticker:
            if _mentions(item["title"], t.upper()):
                add(item, t.upper())

    markt = sorted(hits.values(), key=lambda e: -e["_score"])[:8]
    for e in markt:
        del e["_score"]
    ticker = {}
    for t, m in mood.items():
        stimmung = "negativ" if m["worst"] >= 3 else "positiv" if m["sum"] >= 2 else "neutral"
        ticker[t] = {"stimmung": stimmung, "grund": m["grund"]}
    return {"markt": markt, "ticker": ticker, "quelle": "stichwort"}


def analyze(market: list[dict], per_ticker: dict[str, list[dict]], api_key: str) -> dict:
    if not api_key:
        return keyword_analyze(market, per_ticker)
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
