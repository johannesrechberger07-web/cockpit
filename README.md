# Cockpit

Private Seite mit Insider-Kaufsignalen, Verkaufshinweisen für dein Depot, Nachrichtenanalyse und Push aufs Handy.
Werktags läuft sie stündlich von 14 bis 22 Uhr (Winterzeit) von selbst.

Keine Anlageberatung: Die Signale folgen festen Regeln (siehe `docs/design.md`). Entscheiden und kaufen tust du selbst.

## Einrichten (einmalig, ca. 15 Minuten)

1. **Repository anlegen.** Auf github.com rechts oben „+“ → „New repository“, Name z. B. `cockpit`.
   Öffentlich oder privat: GitHub Pages ist mit einem Gratis-Konto nur bei **öffentlichen** Repositories möglich.
   Dann kann jeder, der die Adresse kennt, Code, Signale und `positions.json` sehen.
   Privat geht mit GitHub Pro (ca. 4 $/Monat).
2. **Dateien hochladen.** Diesen Ordner ins Repository laden (oder Claude macht das über die GitHub-Verbindung).
3. **ntfy einrichten.** App „ntfy“ am Handy installieren → „+“ → Thema eingeben, z. B. `cockpit-cef7e00ace7d0eb3`.
   Nimm einen langen, zufälligen Namen: Wer das Thema kennt, kann mitlesen.
4. **Geheimnisse eintragen.** Im Repository: Settings → Secrets and variables → Actions → „New repository secret“:
   - `NTFY_TOPIC` = dein ntfy-Thema aus Schritt 3
   - `ANTHROPIC_API_KEY` = dein Schlüssel von console.anthropic.com (optional, für die Nachrichtenanalyse)
5. **Seite einschalten.** Settings → Pages → Source: **GitHub Actions**.
6. **Ersten Lauf starten.** Reiter „Actions“ → „Cockpit aktualisieren“ → „Run workflow“.
   Nach 1–2 Minuten ist die Seite unter `https://DEINNAME.github.io/cockpit/` erreichbar.

## Käufe eintragen

Öffne `positions.json` auf GitHub (Stift-Symbol zum Bearbeiten) und trage jeden Kauf ein:

```json
{
  "kapital": 1000,
  "positionen": [
    {"ticker": "ABCD", "kaufkurs": 12.40, "kaufdatum": "2026-12-03", "stueck": 25, "einsatz_eur": 290, "teilverkauft": false}
  ]
}
```

- `kaufkurs` in US-Dollar, `einsatz_eur` = was dich der Kauf in Euro gekostet hat
- Nach einem Teilverkauf `"teilverkauft": true` setzen und `stueck`/`einsatz_eur` anpassen
- Verkaufte Aktien aus der Liste löschen

Speichern startet sofort einen neuen Lauf.

## Regeln ändern

Alle Grenzwerte stehen oben in `cockpit/signals.py` (z. B. `STOP = -12.0`).

## Tests (für Entwickler)

```
python -m pytest -q
```
