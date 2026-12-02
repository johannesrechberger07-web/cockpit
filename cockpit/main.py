"""Ein Lauf: Daten holen, Signale berechnen, site/data.json schreiben, Push senden."""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from cockpit import insiders, model, news, notify, prices
from cockpit.signals import PUSH_SCORE, buy_signal, position_size, sell_signals

MAX_CANDIDATES = 40
RADAR_MAX_PRICE = 20.0
RADAR_MAX_DOLLAR_VOLUME = 3_000_000  # $ Handelsumsatz pro Tag: darunter ist eine Aktie kaum beachtet
MAX_PUSH = 6
# Allerweltswörter am Anfang von Firmennamen ("Global Net Lease") würden fremde Meldungen mitzählen
COMMON = {"global", "first", "american", "united", "general", "national", "international", "energy",
          "capital", "financial", "group", "holdings", "pacific", "western", "eastern", "southern",
          "northern", "world", "digital", "health", "power", "community", "citizens", "bank"}


def relevant(items: list[dict], ticker: str, company: str) -> list[dict]:
    """Nur Meldungen, die Ticker oder Firmennamen nennen (Yahoo liefert sonst viel Allgemeines)."""
    words = [w for w in re.split(r"[^A-Za-z0-9]+", company or "") if len(w) > 3 and w.lower() not in COMMON][:1]
    keys = [ticker.upper()] + [w.lower() for w in words]
    return [i for i in items if ticker.upper() in i["title"] or any(k in i["title"].lower() for k in keys[1:])]


def default_src():
    return SimpleNamespace(
        purchases=insiders.fetch_purchases,
        sales=insiders.fetch_sales,
        history=prices.get_history,
        ticker_news=news.fetch_ticker_news,
        market_news=news.fetch_market_news,
        analyze=news.analyze,
        dollar_volume=lambda t: prices.DOLLAR_VOLUME.get(t.upper()),
        send=notify.send,
    )


def _load(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _iso(o):
    if isinstance(o, (date, datetime)):
        return o.isoformat()
    raise TypeError(type(o))


def run(src=None, today: date | None = None, root: Path | str = ".", env=None):
    src = src or default_src()
    env = os.environ if env is None else env
    root = Path(root)
    now = datetime.now(ZoneInfo("Europe/Vienna"))
    today = today or now.date()
    warnings: list[str] = []
    state = _load(root / "data" / "state.json", {})
    pages_url = env.get("PAGES_URL") or None

    # Depot
    pf = _load(root / "positions.json", None)
    if not isinstance(pf, dict):
        warnings.append("positions.json konnte nicht gelesen werden – Depot leer.")
        pf = {"kapital": 1000, "positionen": []}
    capital = float(pf.get("kapital") or 0)
    positions = [p for p in pf.get("positionen", []) if p.get("ticker") and p.get("kaufkurs") and p.get("kaufdatum")]

    # Insider-Käufe
    try:
        clusters = insiders.build_clusters(src.purchases(), today=today)
    except Exception as e:
        warnings.append(f"Insider-Daten nicht abrufbar ({e.__class__.__name__}).")
        clusters = []
    cands = [c for c in clusters if c["n_insiders"] >= 2 and c["total_value"] >= 100_000][:MAX_CANDIDATES]

    tickers = {c["ticker"] for c in cands} | {p["ticker"].upper() for p in positions}
    hist, tnews = {}, {}
    for t in sorted(tickers):
        try:
            hist[t] = src.history(t)
        except Exception:
            hist[t] = []
        try:
            tnews[t] = src.ticker_news(t)
        except Exception:
            tnews[t] = []

    # Nachrichtenanalyse (nur neu, wenn sich Schlagzeilen geändert haben)
    try:
        market = src.market_news()
    except Exception:
        market = []
    names = {c["ticker"]: c.get("company", "") for c in cands}
    tnews_rel = {t: relevant(v, t, names.get(t, "")) for t, v in tnews.items()}
    digest = hashlib.sha1(json.dumps([market, tnews_rel, bool(env.get("ANTHROPIC_API_KEY"))], sort_keys=True).encode()).hexdigest()
    analysis = state.get("analyse") or {}
    if digest != state.get("analyse_hash"):
        fresh = src.analyze(market, tnews_rel, env.get("ANTHROPIC_API_KEY", ""))
        if fresh and "fehler" not in fresh:
            analysis, state["analyse"], state["analyse_hash"] = fresh, fresh, digest
        elif fresh.get("fehler"):
            warnings.append(fresh["fehler"])
    sent_map = {k.upper(): (v or {}).get("stimmung") for k, v in (analysis.get("ticker") or {}).items()}
    for item in analysis.get("markt") or []:
        for a in item.get("aktien") or []:
            t = str(a.get("ticker", "")).upper()
            if a.get("richtung") == "negativ" and int(a.get("staerke") or 0) >= 3 and sent_map.get(t) != "positiv":
                sent_map[t] = "negativ"

    # Kaufsignale
    buys, radar, watch, alerts = [], [], [], []
    for c in cands:
        s = buy_signal(c, hist.get(c["ticker"], []), sent_map.get(c["ticker"]))
        row = {**c, **s, "news": relevant(tnews.get(c["ticker"], []), c["ticker"], c.get("company", "")),
               "verlauf": [round(p, 2) for _, p in hist.get(c["ticker"], [])[-90:]],
"umsatz_tag": getattr(src, "dollar_volume", lambda t: None)(c["ticker"]),
               "news_grund": ((analysis.get("ticker") or {}).get(c["ticker"]) or {}).get("grund")}
        if not s["eligible"]:
            watch.append(row)
        else:
            buys.append(row)
            if s["price"] and s["price"] < RADAR_MAX_PRICE and row["umsatz_tag"] is not None \
                    and row["umsatz_tag"] < RADAR_MAX_DOLLAR_VOLUME:
                radar.append(row)
            if s["score"] >= PUSH_SCORE:
                alerts.append({"key": f"BUY:{c['ticker']}:{c['last_trade_date']}",
                               "title": f"KAUFEN-Signal: {c['ticker']} (Score {s['score']})",
                               "message": f"{c['company']}\n" + "\n".join(s["reasons"]) + f"\nKurs: {s['price']:.2f} $",
                               "tags": ["chart_with_upwards_trend"], "prio": 100 - s["score"]})
    buys.sort(key=lambda r: -r["score"])
    radar.sort(key=lambda r: -r["score"])

    # Einschätzung aus dem Rückblick (data/model.json): wie liefen vergleichbare Signale seit 2021?
    mdl = model.load(root)
    if mdl:
        try:
            spy = src.history("SPY")
        except Exception:
            spy = []
        for row in buys + watch[:20]:
            n_prior = None
            if model.needs_prior(mdl):
                n_prior = getattr(src, "prior_buys", model.prior_buys)(row["ticker"], row["first_trade_date"])
            lr = model.live_row(row, hist.get(row["ticker"], []), spy, row.get("umsatz_tag"), n_prior)
            row["einschaetzung"] = model.assess(mdl, lr)
        # nach angezeigter historischer Trefferquote sortieren (bei Gleichstand Modell-Wert) (die alten Punkte sagen laut Rückblick nichts voraus)
        buys.sort(key=lambda r: (-((r.get("einschaetzung") or {}).get("stufe") or {}).get("win", 0),
                                -((r.get("einschaetzung") or {}).get("chance") or 0)))

    # Depot + Verkaufssignale
    depot = []
    for p in positions:
        t = p["ticker"].upper()
        h = hist.get(t, [])
        try:
            sells = len({s["insider"] for s in src.sales(t)})
        except Exception:
            sells = 0
        sig = sell_signals(p, h, sent_map.get(t), sells, today)
        price = h[-1][1] if h else None
        depot.append({**p, "ticker": t, "kurs": price,
                      "gewinn_pct": round((price / float(p["kaufkurs"]) - 1) * 100, 2) if price else None,
                      "signale": sig, "verlauf": [round(x, 2) for _, x in h[-90:]]})
        for s in sig:
            alerts.append({"key": f"SELL:{t}:{s['kind']}:{p['kaufdatum']}",
                           "title": f"VERKAUFEN-Hinweis: {t} ({s['kind']})", "message": s["text"],
                           "tags": ["chart_with_downwards_trend"], "prio": -1})

    topic = env.get("NTFY_TOPIC", "")
    if topic:  # ohne Thema nichts als gemeldet markieren, sonst gehen Signale verloren
        for a in notify.new_alerts(sorted(alerts, key=lambda a: a["prio"]), state, today, MAX_PUSH):
            src.send(topic, a["title"], a["message"], tags=a["tags"], click=pages_url)

    data = {
        "stand": now.strftime("%d.%m.%Y %H:%M"),
        "warnungen": warnings,
        "kapital": capital,
        "vorschlag_betrag": position_size(capital, positions),
        "kauf": buys,
        "radar": radar,
        "beobachten": watch[:20],
        "depot": depot,
        "nachrichten": analysis.get("markt") or [],
        "schlagzeilen": market[:15],
        "analyse_aktiv": bool(env.get("ANTHROPIC_API_KEY")),
        "analyse_art": analysis.get("quelle") or ("claude" if analysis else ""),
        "modell": {k: mdl.get(k) for k in ("stand", "n", "n_training", "test_auc", "alt_auc", "basis", "fehlend", "index")} if mdl else None,
    }
    (root / "site").mkdir(parents=True, exist_ok=True)
    (root / "site" / "data.json").write_text(json.dumps(data, default=_iso, ensure_ascii=False, indent=1), encoding="utf-8")
    (root / "data").mkdir(parents=True, exist_ok=True)
    (root / "data" / "state.json").write_text(json.dumps(state, default=_iso, ensure_ascii=False, indent=1), encoding="utf-8")
    return data


if __name__ == "__main__":
    run()
