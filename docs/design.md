# Insider-Cockpit – Design

Stand: 2026-12-01

## Zweck
Private Website nur für den Nutzer. Sie sammelt US-Insider-Käufe, Kurse und Nachrichten,
berechnet daraus Kauf- und Verkaufssignale nach festen Regeln und schickt Push-Nachrichten
aufs Handy. Der Nutzer entscheidet und handelt selbst bei seinem Broker. Startkapital 500–1.000 €,
Haltedauer Tage bis Monate. Profil: offensiv (höheres Risiko für größere Gewinne).

## Nicht-Ziele
- Keine automatische Ausführung von Trades, keine Brokeranbindung
- Kein Angebot für andere Nutzer
- Kein Echtzeit-Daytrading

## Aufbau
- Python 3, nur Standardbibliothek (keine Pakete nötig)
- GitHub Actions: werktags stündlich 14:00–22:00 MEZ (US-Handelszeit + Vorlauf)
- Ausgabe: statische Seite (`site/index.html` + `site/data.json`) auf GitHub Pages
- Push: ntfy.sh (Thema im Secret `NTFY_TOPIC`)
- Nachrichtenanalyse (Stufe 1b): Anthropic API, Schlüssel im Secret `ANTHROPIC_API_KEY`;
  ohne Schlüssel läuft alles andere weiter
- Zustand: `data/state.json` (bereits gemeldete Signale, Höchststände), vom Workflow committet
- Depot: `positions.json`, vom Nutzer gepflegt

## Datenquellen
- Insider-Cluster-Käufe: openinsider.com (aus SEC Form 4)
- Kurse: Yahoo Finance Chart-API, Ausweichquelle Stooq
- Nachrichten: Yahoo Finance RSS je Ticker + allgemeiner Markt-Feed
- Politiker-Trades: Stufe 2

## Signalregeln (offensiv)
KAUFEN, wenn alle zutreffen:
- ≥ 2 Insider in 14 Tagen, davon mindestens ein CEO/CFO/Präsident, **oder** ≥ 3 Insider
- Gesamtvolumen ≥ 100.000 $
- Kurs seit letztem Insider-Kauf ≤ +10 %
- Kurs ≥ 1 $
- Nachrichtenlage nicht klar negativ
Score (0–100) aus: Anzahl Insider, Volumen, Chef dabei, Abstand zum 52-Wochen-Tief, Kurs seit Kauf.
Push nur ab Score ≥ 60. „Radar“ = Kaufsignale mit Kurs < 20 $ und Handelsumsatz < 3 Mio. $ pro Tag (wenig beachtet).

VERKAUFEN (eigene Positionen):
- Stop: −12 % vom Einstieg
- Gewinne laufen lassen: ab +25 % Teilverkauf der Hälfte empfohlen, Rest mit
  Nachlauf-Stop −15 % vom Höchststand
- Zeit-Stop: 12 Wochen ohne +5 %
- Stark negative Nachricht oder Insider-Verkäufe (≥ 2 Insider) → Hinweis

Geldregel: höchstens 3 Positionen, maximal 35 % des Kapitals pro Aktie.

## Offene Punkte für später
- Politiker-Trades (Stufe 2)
- Passwortschutz (bräuchte anderes Hosting)
