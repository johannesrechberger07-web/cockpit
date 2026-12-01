# Insider-Cockpit Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Private Website mit Insider-Kaufsignalen, Depot-Verkaufssignalen, Nachrichten und Handy-Push.

**Architecture:** Ein Python-Paket `cockpit` (nur Standardbibliothek) holt Daten, berechnet Signale und schreibt `site/data.json`; eine statische `site/index.html` stellt sie dar. GitHub Actions führt es stündlich aus, veröffentlicht `site/` auf GitHub Pages und committet `data/state.json`.

**Tech Stack:** Python 3.12 stdlib, pytest (nur lokal), GitHub Actions, GitHub Pages, ntfy.sh, Anthropic Messages API.

**Spec:** `docs/design.md`

## Global Constraints
- Keine Fremdpakete zur Laufzeit (nur Standardbibliothek)
- Alle Texte auf der Seite und in Push-Nachrichten auf Deutsch
- Ohne `ANTHROPIC_API_KEY` oder `NTFY_TOPIC` läuft alles andere weiter
- Ein Fehler bei einer Quelle oder einem Ticker darf den Lauf nicht abbrechen

## Review Focus
1. Kursquelle liefert für einen Ticker nichts → Ticker überspringen, kein Absturz
2. openinsider ändert Spaltenreihenfolge → Parser liest nach Spaltennamen, nicht Position
3. Dasselbe Signal stündlich → Push nur einmal (Dedup über `state.json`)
4. `positions.json` leer oder fehlerhaft → Depot leer, Hinweis auf Seite
5. Preis 0/None in Kursreihe → wird herausgefiltert

---

### Task 1: Insider-Daten parsen und Cluster bilden
**Files:** `cockpit/insiders.py`, `tests/test_insiders.py`, `tests/fixtures/openinsider.html`
**Produces:** `parse_table(html: str) -> list[dict]` (Schlüssel: filing_date, trade_date, ticker, company, insider, title, trade_type, price, qty, value); `build_clusters(trades: list[dict], days: int = 14, today: date) -> list[dict]` (ticker, company, insiders, n_insiders, has_exec, total_value, last_trade_date, last_trade_price).
- [ ] Tests: Spalten nach Namen, `$1,234` → 1234.0, nur `P - Purchase`, 2 Insider gleiche Firma → n_insiders 2, CEO erkannt
- [ ] Implementieren, Tests grün, Commit

### Task 2: Kurse
**Files:** `cockpit/prices.py`, `tests/test_prices.py`
**Produces:** `parse_yahoo(js: dict) -> list[tuple[date, float]]`, `parse_stooq(csv: str) -> list[tuple[date, float]]`, `get_history(ticker) -> list[tuple[date,float]]` (Yahoo, sonst Stooq, sonst [])
- [ ] Tests: None-Werte gefiltert, Stooq-CSV, „No data“ → []
- [ ] Implementieren, Commit

### Task 3: Signale
**Files:** `cockpit/signals.py`, `tests/test_signals.py`
**Produces:** `buy_signal(cluster, history, news_sentiment) -> dict` (eligible, score, reasons, change_since, price); `sell_signals(position, history, news_sentiment, insider_sells, today) -> list[dict]` (kind, text); `position_size(capital, positions) -> float`
Werte aus Spec: ≥3 Insider oder ≥2 mit Chef, ≥100.000 $, Anstieg ≤ +10 %, Kurs ≥ 1 $, Push ab Score 60; Stop −12 %, Teilverkauf +25 %, Nachlauf −15 % ab Hoch nach +25 %, Zeit-Stop 84 Tage < +5 %, max 3 Positionen, 35 %.
- [ ] Tests je Regel (Grenzwerte), Implementieren, Commit

### Task 4: Nachrichten
**Files:** `cockpit/news.py`, `tests/test_news.py`
**Produces:** `parse_rss(xml) -> list[dict]` (title, link, published); `analyze(headlines, api_key) -> dict` (Claude, JSON; ohne Key `{}`)
- [ ] RSS-Test, Implementieren, Commit

### Task 5: Push + Zustand + Hauptlauf
**Files:** `cockpit/notify.py`, `cockpit/main.py`, `tests/test_main.py`
**Produces:** `new_alerts(alerts, state) -> list`, `send(topic, title, body)`; `run(fetch=…)` mit injizierbaren Abrufern für Tests
- [ ] Test: Dedup, Lauf mit Fake-Daten erzeugt `data.json`
- [ ] Implementieren, Commit

### Task 6: Seite + Workflow + Anleitung
**Files:** `site/index.html`, `.github/workflows/update.yml`, `positions.json`, `data/state.json`, `README.md`
- [ ] Seite mit Beispieldaten rendern und ansehen (Screenshot)
- [ ] Workflow: cron `0 13-21 * * 1-5`, Pages-Deploy, State-Commit
- [ ] README auf Deutsch: Einrichtung Schritt für Schritt
