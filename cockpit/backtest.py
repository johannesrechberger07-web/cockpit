"""Rückblick (Backtest): Wie hätten sich die Insider-Signale seit 2021 entwickelt?

    python -m cockpit.backtest collect   # Daten holen (dauert ~30 Minuten, läuft auf GitHub)
    python -m cockpit.backtest analyze   # auswerten, Modell schreiben (data/model.json, docs/backtest.md)

Für jedes historische Insider-Cluster wird nachgebaut, was das Cockpit an diesem Tag gesehen hätte.
Danach werden die Verkaufsregeln des Nutzers (Stop -12 %, Hälfte ab +25 %, Nachlauf -15 %,
Zeit-Stop 12 Wochen) Tag für Tag durchgespielt. "Gewinn" heißt: mit diesen Regeln im Plus ausgestiegen.
Nur Standardbibliothek.
"""
from __future__ import annotations

import csv
import json
import math
import random
import statistics
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError

from cockpit import events
from cockpit.http import get_json, get_text
from cockpit.insiders import EXEC_RE, delta_own, parse_table
from cockpit.signals import MAX_DROP, MAX_RISE, MIN_PRICE, MIN_VALUE, PARTIAL, STOP, TIME_DAYS, TIME_MIN_GAIN, TRAIL

START = date(2020, 1, 1)          # Käufe ab hier (2020 nur als Vorgeschichte)
SIGNAL_START = date(2021, 1, 1)   # Signale ab hier
COOLDOWN_DAYS = 30                # pro Aktie höchstens ein Signal in 30 Tagen
COST = 0.005                      # 0,5 % Kosten pro Kauf+Verkauf (Gebühren, Spread)
MAX_HOLD_DAYS = 365
OUT = Path("data/backtest")

MONTH_URL = (
    "http://openinsider.com/screener?s=&o=&pl=&ph=&ll=&lh=&fd=-1&fdr={a}+-+{b}&td=0&tdr=&fdlyl=&fdlyh="
    "&daysago=&xp=1&vl=25&vh=&ocl=&och=&sic1=-1&sicl=100&sich=9999&grp=0&nfl=&nfh=&nil=&nih="
    "&nol=&noh=&v2l=&v2h=&oc2l=&oc2h=&sortcol=0&cnt=5000&page=1"
)
CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{t}?period1={p1}&period2={p2}&interval=1d"


# ---------------------------------------------------------------- Daten holen

def month_ranges(start: date, end: date):
    d = date(start.year, start.month, 1)
    while d <= end:
        nxt = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
        yield d, min(nxt - timedelta(days=1), end)
        d = nxt


def fetch_purchases(start: date, end: date, pause: float = 3.0) -> list[dict]:
    out = []
    for a, b in month_ranges(start, end):
        url = MONTH_URL.format(a=a.strftime("%m%%2F%d%%2F%Y"), b=b.strftime("%m%%2F%d%%2F%Y"))
        for attempt in range(4):
            try:
                rows = parse_table(get_text(url, timeout=60))
                break
            except Exception as e:  # noqa: BLE001
                print(f"  {a:%Y-%m} Versuch {attempt + 1}: {e}", flush=True)
                time.sleep(20 * (attempt + 1))
        else:
            rows = []
        rows = [r for r in rows if str(r.get("trade_type", "")).startswith("P")]
        print(f"{a:%Y-%m}: {len(rows)} Käufe", flush=True)
        out.extend(rows)
        time.sleep(pause)
    return out


def fetch_chart(ticker: str, start: date, end: date) -> list[tuple[date, float, float]]:
    """[(Tag, Schlusskurs, Volumen)] – Kurse split-bereinigt."""
    p1 = int(datetime(start.year, start.month, start.day, tzinfo=timezone.utc).timestamp())
    p2 = int(datetime(end.year, end.month, end.day, tzinfo=timezone.utc).timestamp())
    for attempt in range(4):
        try:
            js = get_json(CHART.format(t=ticker.replace(".", "-"), p1=p1, p2=p2), timeout=30)
            res = js["chart"]["result"][0]
            q = res["indicators"]["quote"][0]
            out = []
            for t, c, v in zip(res["timestamp"], q["close"], q["volume"]):
                if c:
                    out.append((datetime.fromtimestamp(t, tz=timezone.utc).date(), float(c), float(v or 0)))
            return out
        except HTTPError as e:
            if e.code in (404, 400):
                return []
            time.sleep(30 * (attempt + 1))
        except (KeyError, IndexError, TypeError):
            return []
        except Exception:  # noqa: BLE001
            time.sleep(10 * (attempt + 1))
    return []


# ---------------------------------------------------------------- Merkmale

_delta_own = delta_own  # dieselbe Umrechnung wie live


def build_candidates(purchases: list[dict]) -> list[dict]:
    """Cluster so, wie das Cockpit sie am Meldetag gesehen hätte (14 Tage, >=2 Insider, >=100.000 $)."""
    by_t: dict[str, list[dict]] = {}
    for p in purchases:
        if p.get("filing_date") and p.get("trade_date") and p.get("insider"):
            by_t.setdefault(p["ticker"], []).append(p)
    cands = []
    for t, ps in by_t.items():
        ps.sort(key=lambda p: p["filing_date"])
        last_sig = None
        for d in sorted({p["filing_date"] for p in ps}):
            if d < SIGNAL_START or (last_sig and (d - last_sig).days < COOLDOWN_DAYS):
                continue
            win = [p for p in ps if p["filing_date"] <= d and p["trade_date"] >= d - timedelta(days=14)]
            insiders = {p["insider"] for p in win}
            value = sum(p.get("value") or 0 for p in win)
            if len(insiders) < 2 or value < MIN_VALUE:
                continue
            last_sig = d
            titles = " ".join(p.get("title") or "" for p in win)
            first = min(p["trade_date"] for p in win)
            prior = {p["filing_date"] for p in ps if first - timedelta(days=365) <= p["trade_date"] < first - timedelta(days=14)}
            last = max(win, key=lambda p: p["trade_date"])
            down = [x for x in (_delta_own(p.get("delta_own")) for p in win) if x is not None]
            cands.append({
                "ticker": t, "date": d, "company": last.get("company", ""),
                "n_insiders": len(insiders), "total_value": round(value),
                "has_exec": bool(EXEC_RE.search(titles)),
                "ceo": "CEO" in titles.upper(), "cfo": "CFO" in titles.upper(),
                "ten_pct": "10%" in titles, "dir_only": not EXEC_RE.search(titles) and "10%" not in titles,
                "last_trade_date": last["trade_date"], "raw_price": last.get("price"),
                "delta_own": max(down) if down else None,
                "n_prior_year": len(prior),
                "days_to_file": statistics.mean((p["filing_date"] - p["trade_date"]).days for p in win),
            })
    return cands


def _idx_on_or_before(hist, d: date) -> int | None:
    lo, hi, ans = 0, len(hist) - 1, None
    while lo <= hi:
        m = (lo + hi) // 2
        if hist[m][0] <= d:
            ans, lo = m, m + 1
        else:
            hi = m - 1
    return ans


# Verkaufsregel-Varianten zum Vergleich: (Stop %, Hälfte ab %, Nachlauf %, Zeit-Stop Tage, max. Tage)
VARIANTS = {
    "deine": ("Deine Regeln (Stop −12 %, Zeit-Stop 12 Wochen)", STOP, PARTIAL, TRAIL, TIME_DAYS, MAX_HOLD_DAYS),
    "stop20": ("Stop −20 %, sonst gleich", -20.0, PARTIAL, TRAIL, TIME_DAYS, MAX_HOLD_DAYS),
    "lang": ("Stop −25 %, Hälfte ab +25 %, Nachlauf −20 %, kein Zeit-Stop", -25.0, PARTIAL, 20.0, None, MAX_HOLD_DAYS),
    "halten6": ("6 Monate halten, ohne Stop", None, None, None, None, 182),
    "halten12": ("1 Jahr halten, ohne Stop", None, None, None, None, 365),
}


def simulate(closes, entry, stop=STOP, partial=PARTIAL, trail=TRAIL, time_days=TIME_DAYS, max_hold=MAX_HOLD_DAYS):
    """Spielt Verkaufsregeln durch. Rückgabe: (Rendite nach Kosten, Tage, Grund, abgeschlossen)."""
    d0 = closes[0][0]
    high, half, r_half = entry, False, 0.0
    for d, p in closes[1:]:
        high = max(high, p)
        g = p / entry - 1
        days = (d - d0).days
        if stop is not None and g <= stop / 100:
            return ((0.5 * r_half + 0.5 * g) if half else g) - COST, days, "Stop", True
        if partial is not None and not half and g >= partial / 100:
            half, r_half = True, g
        if half and trail is not None and p <= high * (1 - trail / 100):
            return 0.5 * r_half + 0.5 * g - COST, days, "Nachlauf", True
        if time_days is not None and not half and days >= time_days and g < TIME_MIN_GAIN / 100:
            return g - COST, days, "Zeit", True
        if days >= max_hold:
            return ((0.5 * r_half + 0.5 * g) if half else g) - COST, days, "Ende", True
    d, p = closes[-1]
    g = p / entry - 1
    return ((0.5 * r_half + 0.5 * g) if half else g) - COST, (d - d0).days, "offen", False


def simulate_rules(closes: list[tuple[date, float]], entry: float) -> tuple[float, int, str, bool]:
    """Die Regeln des Nutzers (wie im Cockpit)."""
    d0 = closes[0][0]
    high, half, r_half = entry, False, 0.0
    for d, p in closes[1:]:
        high = max(high, p)
        g = p / entry - 1
        days = (d - d0).days
        if g <= STOP / 100:
            ret = (0.5 * r_half + 0.5 * g) if half else g
            return ret - COST, days, "Stop", True
        if not half and g >= PARTIAL / 100:
            half, r_half = True, g
        if half and p <= high * (1 - TRAIL / 100):
            return 0.5 * r_half + 0.5 * g - COST, days, "Nachlauf", True
        if not half and days >= TIME_DAYS and g < TIME_MIN_GAIN / 100:
            return g - COST, days, "Zeit", True
        if days >= MAX_HOLD_DAYS:
            return ((0.5 * r_half + 0.5 * g) if half else g) - COST, days, "1 Jahr", True
    d, p = closes[-1]
    g = p / entry - 1
    return ((0.5 * r_half + 0.5 * g) if half else g) - COST, (d - d0).days, "offen", False


def features(c: dict, hist, spy) -> dict | None:
    i = _idx_on_or_before(hist, c["date"])
    if i is None or i + 1 >= len(hist) or i < 60:
        return None
    closes = [h[1] for h in hist]
    px = closes[i]
    j = _idx_on_or_before(hist, c["last_trade_date"])
    w = closes[max(0, i - 251): i + 1]
    lo, hi = min(w), max(w)
    rets = [closes[k] / closes[k - 1] - 1 for k in range(i - 19, i + 1)]
    dv = statistics.mean(hist[k][1] * hist[k][2] for k in range(i - 19, i + 1))
    si = _idx_on_or_before(spy, c["date"])
    spy_c = [s[1] for s in spy]
    f = {
        "change_since": round((px / closes[j] - 1) * 100, 2) if j is not None else None,
        "pos52": round((px - lo) / (hi - lo), 3) if hi > lo else None,
        "trend20": round((px / closes[i - 20] - 1) * 100, 2),
        "trend60": round((px / closes[i - 60] - 1) * 100, 2),
        "vol20": round(statistics.pstdev(rets) * math.sqrt(252) * 100, 1),
        "dollar_vol": round(dv),
        "spy_above_200": int(si is not None and si >= 200 and spy_c[si] > statistics.mean(spy_c[si - 199: si + 1])),
        "spy_ret20": round((spy_c[si] / spy_c[si - 20] - 1) * 100, 2) if si and si >= 20 else None,
    }
    # Kaufregeln wie im Cockpit (Kurs vs. Insider-Kurs split-sicher über die Kurshistorie)
    ch = f["change_since"]
    fails = []
    if not (c["n_insiders"] >= 3 or (c["n_insiders"] >= 2 and c["has_exec"])):
        fails.append("insider")
    if (c.get("raw_price") or px) < MIN_PRICE:
        fails.append("preis")
    if ch is not None and ch > MAX_RISE:
        fails.append("gestiegen")
    if ch is not None and ch < MAX_DROP:
        fails.append("eingebrochen")
    f["eligible"] = int(not fails)
    f["fails"] = "|".join(fails)
    # Ergebnis: Einstieg zum Schluss des nächsten Handelstags
    entry_d, entry = hist[i + 1][0], hist[i + 1][1]
    f["entry_date"], f["entry"] = entry_d, round(entry, 4)
    for n in (10, 20, 40, 60, 126, 252):
        f[f"r{n}"] = round((closes[i + 1 + n] / entry - 1) * 100, 2) if i + 1 + n < len(closes) else None
    se = _idx_on_or_before(spy, entry_d)
    for n in (40, 126, 252):
        if f[f"r{n}"] is not None and se is not None and se + n < len(spy):
            f[f"spy_r{n}"] = round((spy_c[se + n] / spy_c[se] - 1) * 100, 2)
    # Ungewöhnliches Volumen: stärkster Tag der letzten 5 gegen den Schnitt davor
    base = [hist[k][2] for k in range(max(0, i - 65), i - 4)]
    mb = statistics.mean(base) if base else 0
    f["vol_spike"] = round(max(hist[k][2] for k in range(i - 4, i + 1)) / mb, 2) if mb > 0 else None
    path = [(h[0], h[1]) for h in hist[i + 1:]]
    ret, days, why, done = simulate_rules(path, entry)
    f.update(ret_rules=round(ret * 100, 2), days_held=days, exit=why, closed=int(done))
    for key, (_, *rule) in VARIANTS.items():
        r2, _, _, d2 = simulate(path, entry, *rule)
        f[f"ret_{key}"], f[f"closed_{key}"] = round(r2 * 100, 2), int(d2)
    return f


def collect():
    OUT.mkdir(parents=True, exist_ok=True)
    end = date.today()
    pfile = OUT / "purchases.json"
    if pfile.exists():
        purchases = json.loads(pfile.read_text())
        for p in purchases:
            for k in ("trade_date", "filing_date"):
                p[k] = date.fromisoformat(p[k]) if p.get(k) else None
    else:
        purchases = fetch_purchases(START, end)
        pfile.write_text(json.dumps(purchases, default=str))
    cands = build_candidates(purchases)
    print(f"{len(purchases)} Käufe, {len(cands)} Cluster-Kandidaten", flush=True)
    spy = fetch_chart("SPY", START - timedelta(days=400), end)
    rows, missing = [], 0
    for n, t in enumerate(sorted({c["ticker"] for c in cands})):
        hist = fetch_chart(t, START - timedelta(days=400), end)
        time.sleep(0.4)
        tc = [c for c in cands if c["ticker"] == t]
        if not hist:
            missing += len(tc)
            rows += [{**c, "missing": 1} for c in tc]
            continue
        for c in tc:
            f = features(c, hist, spy)
            if f:
                rows.append({**c, **f, "missing": 0})
        if n % 100 == 0:
            print(f"  {n} Aktien, {len(rows)} Zeilen, {missing} ohne Kurse", flush=True)
    keys = sorted({k for r in rows for k in r})
    with open(OUT / "signals.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    print(f"fertig: {len(rows)} Zeilen, davon {missing} ohne Kurse (z. B. von der Börse verschwunden)")


def collect_earnings():
    """Quartalszahlen-Termine seit 2020 (Nasdaq-Kalender), gespeichert und nur ergänzt."""
    OUT.mkdir(parents=True, exist_ok=True)
    efile = OUT / "earnings.json"
    days = json.loads(efile.read_text()) if efile.exists() else {}
    d, end, n = START, date.today(), 0
    while d < end:
        if d.weekday() < 5 and d.isoformat() not in days:
            for attempt in range(3):
                try:
                    days[d.isoformat()] = [[r["ticker"], r["surprise"]] for r in events.fetch_earnings_day(d)]
                    break
                except Exception as e:  # noqa: BLE001
                    print(f"  {d} Versuch {attempt + 1}: {e}", flush=True)
                    time.sleep(10 * (attempt + 1))
            n += 1
            time.sleep(0.3)
            if n % 100 == 0:
                print(f"  {d}: {n} Tage geholt", flush=True)
                efile.write_text(json.dumps(days, separators=(",", ":")))
        d += timedelta(days=1)
    efile.write_text(json.dumps(days, separators=(",", ":")))
    print(f"Zahlen-Termine: {len(days)} Tage")


def _horizons(hist, spy, i, out):
    """Renditen ab Schluss am Tag nach i, plus Index im selben Zeitraum."""
    closes = [h[1] for h in hist]
    entry_d, entry = hist[i + 1][0], hist[i + 1][1]
    se = _idx_on_or_before(spy, entry_d)
    for n in (20, 63, 126, 252):
        ok = i + 1 + n < len(closes)
        out[f"r{n}"] = round((closes[i + 1 + n] / entry - 1) * 100 - COST * 100, 2) if ok else None
        if ok and se is not None and se + n < len(spy):
            out[f"spy_r{n}"] = round((spy[se + n][1] / spy[se][1] - 1) * 100, 2)
    path = [(h[0], h[1]) for h in hist[i + 1:]]
    for key, (_, *rule) in VARIANTS.items():
        r2, _, _, d2 = simulate(path, entry, *rule)
        out[f"ret_{key}"], out[f"closed_{key}"] = round(r2 * 100, 2), int(d2)
    return out


def collect_stakes():
    """Großinvestor-Meldungen (13D) seit 2021 und wie die Aktien danach liefen."""
    OUT.mkdir(parents=True, exist_ok=True)
    sfile = OUT / "stakes.json"
    stakes = json.loads(sfile.read_text()) if sfile.exists() else []
    have = {s["datum"][:7] for s in stakes}
    end = date.today()
    for a, b in month_ranges(SIGNAL_START, end):
        if a.strftime("%Y-%m") in have and b < end - timedelta(days=40):
            continue
        stakes = [s for s in stakes if s["datum"][:7] != a.strftime("%Y-%m")]
        for attempt in range(3):
            try:
                got = []
                for wa in range(0, (b - a).days + 1, 7):  # wochenweise, die Suche liefert höchstens 10 000 Treffer
                    got += events.fetch_stakes(a + timedelta(days=wa), min(b, a + timedelta(days=wa + 6)))
                stakes += got
                print(f"{a:%Y-%m}: {len(got)} Erstmeldungen", flush=True)
                break
            except Exception as e:  # noqa: BLE001
                print(f"  {a:%Y-%m} Versuch {attempt + 1}: {e}", flush=True)
                time.sleep(20 * (attempt + 1))
    sfile.write_text(json.dumps(stakes, separators=(",", ":")))
    spy = fetch_chart("SPY", START - timedelta(days=400), end)
    rows, missing = [], 0
    by_t: dict[str, list] = {}
    for s in stakes:
        by_t.setdefault(s["ticker"], []).append(s)
    for n, (t, items) in enumerate(sorted(by_t.items())):
        hist = fetch_chart(t, START - timedelta(days=400), end)
        time.sleep(0.4)
        if not hist:
            missing += len(items)
            continue
        last = None
        for s in sorted(items, key=lambda x: x["datum"]):
            d = date.fromisoformat(s["datum"])
            if last and (d - last).days < 90:  # mehrere Investoren kurz hintereinander = ein Fall
                continue
            last = d
            i = _idx_on_or_before(hist, d)
            if i is None or i < 25 or i + 1 >= len(hist):
                continue
            row = {**s, "kurs": round(hist[i][1], 4),
                   "vorher5": round((hist[i][1] / hist[i - 5][1] - 1) * 100, 2),
                   "vorher20": round((hist[i][1] / hist[i - 20][1] - 1) * 100, 2)}
            rows.append(_horizons(hist, spy, i, row))
        if n % 200 == 0:
            print(f"  {n} Aktien, {len(rows)} Fälle, {missing} ohne Kurse", flush=True)
    keys = sorted({k for r in rows for k in r})
    with open(OUT / "stakes.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    (OUT / "stakes_missing.txt").write_text(str(missing))
    print(f"fertig: {len(rows)} Großinvestor-Fälle, {missing} Meldungen ohne Kurse")


# ---------------------------------------------------------------- Auswertung

FEATURES = {
    # Name: Umrechnung aus einer Zeile (alles Zahlen, fehlend -> None)
    "n_insiders": lambda r: min(float(r["n_insiders"]), 8),
    "log_value": lambda r: math.log10(max(float(r["total_value"]), 1)),
    "has_exec": lambda r: float(r["has_exec"] == "True"),
    "ceo": lambda r: float(r["ceo"] == "True"),
    "ten_pct": lambda r: float(r["ten_pct"] == "True"),
    "change_since": lambda r: max(-30.0, min(30.0, float(r["change_since"]))),
    "pos52": lambda r: float(r["pos52"]),
    "trend20": lambda r: max(-50.0, min(50.0, float(r["trend20"]))),
    "trend60": lambda r: max(-80.0, min(80.0, float(r["trend60"]))),
    "vol20": lambda r: min(float(r["vol20"]), 200),
    "log_dollar_vol": lambda r: math.log10(max(float(r["dollar_vol"]), 1)),
    "log_price": lambda r: math.log10(max(float(r["raw_price"]), 0.01)),
    "delta_own": lambda r: float(r["delta_own"]),
    "prior_buys": lambda r: min(float(r["n_prior_year"]), 5),
    "days_to_file": lambda r: min(float(r["days_to_file"]), 30),
    "spy_above_200": lambda r: float(r["spy_above_200"]),
    "spy_ret20": lambda r: float(r["spy_ret20"]),
}


LIVE_SKIP = {"prior_buys"}


def _x(r, names):
    out = []
    for n in names:
        try:
            out.append(FEATURES[n](r))
        except (TypeError, ValueError, KeyError):
            return None
    return out


def _sig(z):
    return 1 / (1 + math.exp(-max(-30, min(30, z))))


def fit_logistic(X, y, l2=1.0, iters=3000, lr=0.1):
    """Logistische Regression mit standardisierten Merkmalen (Gradientenabstieg)."""
    k = len(X[0])
    mu = [statistics.mean(x[j] for x in X) for j in range(k)]
    sd = [statistics.pstdev([x[j] for x in X]) or 1.0 for j in range(k)]
    Z = [[(x[j] - mu[j]) / sd[j] for j in range(k)] for x in X]
    w, b, n = [0.0] * k, math.log((sum(y) + 1) / (len(y) - sum(y) + 1)), len(y)
    for _ in range(iters):
        gw, gb = [0.0] * k, 0.0
        for z, t in zip(Z, y):
            e = _sig(b + sum(wj * zj for wj, zj in zip(w, z))) - t
            gb += e
            for j in range(k):
                gw[j] += e * z[j]
        b -= lr * gb / n
        w = [wj - lr * (g / n + l2 * wj / n) for wj, g in zip(w, gw)]
    return {"mu": mu, "sd": sd, "w": w, "b": b}


def predict(m, x):
    return _sig(m["b"] + sum(w * (xi - mu) / sd for w, xi, mu, sd in zip(m["w"], x, m["mu"], m["sd"])))


def auc(p, y):
    pos = [a for a, t in zip(p, y) if t]
    neg = [a for a, t in zip(p, y) if not t]
    if not pos or not neg:
        return None
    s = sorted((v, i) for i, v in enumerate(p))
    ranks = [0.0] * len(p)
    i = 0
    while i < len(s):
        j = i
        while j + 1 < len(s) and s[j + 1][0] == s[i][0]:
            j += 1
        for k in range(i, j + 1):
            ranks[s[k][1]] = (i + j) / 2 + 1
        i = j + 1
    rp = sum(r for r, t in zip(ranks, y) if t)
    return (rp - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg))


def _q(vals, q):
    v = sorted(vals)
    return v[min(len(v) - 1, max(0, int(q * (len(v) - 1))))] if v else None


def _stats(rows, key="ret_rules"):
    r = [float(x[key]) for x in rows if x.get(key) not in (None, "")]
    if not r:
        return {"n": 0}
    return {"n": len(r), "win": round(100 * sum(v > 0 for v in r) / len(r), 1), "avg": round(statistics.mean(r), 1),
            "median": round(statistics.median(r), 1), "p10": round(_q(r, .1), 1), "p90": round(_q(r, .9), 1)}


def _line(label, s):
    if not s.get("n"):
        return f"| {label} | 0 | | | | |"
    return f"| {label} | {s['n']} | {s['win']} % | {s['avg']:+.1f} % | {s['p10']:+.1f} % | {s['p90']:+.1f} % |"


def _idx_stats(rows, key):
    v = [float(r[key]) for r in rows if r.get(key) not in (None, "")]
    return {"win": round(100 * sum(x > 0 for x in v) / len(v), 1), "avg": round(statistics.mean(v), 1)} if v else None


def _cmp_line(label, s, idx):
    if not s.get("n"):
        return f"| {label} | 0 | | | | | |"
    ix = f"{idx['win']:.0f} % / {idx['avg']:+.1f} %" if idx else "–"
    return f"| {label} | {s['n']} | {s['win']} % | {s['avg']:+.1f} % | {s['median']:+.1f} % | {s['p10']:+.1f} % | {ix} |"


CMP_HEAD = ["| Gruppe | Fälle | im Plus | Ø Rendite | typisch (Median) | schlechteste 10 % | Index im Plus / Ø |",
            "|---|---|---|---|---|---|---|"]
# Welcher Index-Zeitraum passt zu welcher Regel (Handelstage)
VAR_IDX = {"deine": "spy_r40", "stop20": "spy_r40", "lang": "spy_r126", "halten6": "spy_r126", "halten12": "spy_r252"}


def _earn_index():
    efile = OUT / "earnings.json"
    if not efile.exists():
        return {}
    by_t: dict[str, list] = {}
    for d, rows in json.loads(efile.read_text()).items():
        for t, s in rows:
            by_t.setdefault(t, []).append((d, s))
    return {t: sorted(v) for t, v in by_t.items()}


def analyze_extra(elig, md) -> dict:
    """Andere Verkaufsregeln, Quartalszahlen, Volumen, Großinvestoren. Ergebnis geht auch auf die Seite."""
    out = {}
    # 1) Verkaufsregeln im Vergleich (nur Fälle, die unter jeder Regel abgeschlossen sind -> gleiche Fälle)
    if all(f"ret_{k}" in elig[0] for k in VARIANTS) if elig else False:
        same = [r for r in elig if all(r.get(f"closed_{k}") == "1" for k in VARIANTS)]
        md += ["", "## Verkaufsregeln im Vergleich", "",
               f"Dieselben {len(same)} Signale, nur anders verkauft. Index = S&P 500 über die passende Haltedauer.", ""] + CMP_HEAD
        out["regeln"] = []
        for k, (label, *_) in VARIANTS.items():
            s, ix = _stats(same, f"ret_{k}"), _idx_stats(same, VAR_IDX[k])
            md.append(_cmp_line(label, s, ix))
            out["regeln"].append({"key": k, "label": label, **s, "index": ix})
    # 2) Quartalszahlen: Termin kurz nach dem Signal? Letzte Zahlen besser als erwartet?
    ei = _earn_index()
    if ei:
        for r in elig:
            ds = ei.get(r["ticker"], [])
            nxt = [d for d, _ in ds if d > r["date"]]
            prev = [(d, s) for d, s in ds if d <= r["date"]]
            r["_d_earn"] = (date.fromisoformat(nxt[0]) - date.fromisoformat(r["date"])).days if nxt else None
            last = prev[-1] if prev else None
            r["_surprise"] = last[1] if last and (date.fromisoformat(r["date"]) - date.fromisoformat(last[0])).days <= 120 else None
        groups = [("Zahlen in den nächsten 14 Tagen", lambda r: r["_d_earn"] is not None and r["_d_earn"] <= 14),
                  ("Zahlen in 15–45 Tagen", lambda r: r["_d_earn"] is not None and 14 < r["_d_earn"] <= 45),
                  ("Zahlen erst später", lambda r: r["_d_earn"] is not None and r["_d_earn"] > 45),
                  ("letzte Zahlen besser als erwartet", lambda r: r["_surprise"] is not None and r["_surprise"] > 0),
                  ("letzte Zahlen schlechter als erwartet", lambda r: r["_surprise"] is not None and r["_surprise"] < 0)]
        md += ["", "## Quartalszahlen", "", "Mit deinen Regeln; Index nach 8 Wochen.", ""] + CMP_HEAD
        out["zahlen"] = []
        for label, f in groups:
            g = [r for r in elig if f(r)]
            s = _stats(g)
            md.append(_cmp_line(label, s, _idx_stats(g, "spy_r40")))
            out["zahlen"].append({"label": label, **s})
    # 3) Ungewöhnliches Volumen in den Tagen vor dem Signal
    vs = [r for r in elig if r.get("vol_spike") not in (None, "")]
    if len(vs) > 100:
        md += ["", "## Ungewöhnliches Handelsvolumen vor dem Signal", ""] + CMP_HEAD
        out["volumen"] = []
        for label, f in (("normal (unter 2-fach)", lambda v: v < 2), ("2- bis 4-fach", lambda v: 2 <= v < 4),
                         ("über 4-fach", lambda v: v >= 4)):
            g = [r for r in vs if f(float(r["vol_spike"]))]
            s = _stats(g)
            md.append(_cmp_line(label, s, _idx_stats(g, "spy_r40")))
            out["volumen"].append({"label": label, **s})
    # 4) Großinvestoren (13D), unabhängig von Insider-Käufen
    sf = OUT / "stakes.csv"
    if sf.exists():
        with open(sf, encoding="utf-8") as fh:
            # ohne Mantelgesellschaften (SPACs, Branche 6770): deren Kurs klebt bei 10 $ und verzerrt alles
            st = [r for r in csv.DictReader(fh) if r.get("kurs") and float(r["kurs"]) >= MIN_PRICE and r.get("sic") != "6770"]
        miss = (OUT / "stakes_missing.txt").read_text().strip() if (OUT / "stakes_missing.txt").exists() else "?"
        md += ["", "## Großinvestor steigt ein (SEC-Meldung 13D, über 5 % mit Einflussabsicht)", "",
               f"{len(st)} Fälle seit 2021 (Kurs ab 1 $), {miss} Meldungen ohne Kurse (meist verschwundene Firmen, "
               "die Zahlen sind daher eher zu gut). Kauf zum Schluss am Tag nach der Meldung, nach Kosten.", ""] + CMP_HEAD
        gi = {"n": len(st), "fehlend": miss, "halten": [], "gruppen": []}
        for n, label in ((20, "1 Monat halten"), (63, "3 Monate halten"), (126, "6 Monate halten"), (252, "1 Jahr halten")):
            s, ix = _stats(st, f"r{n}"), _idx_stats(st, f"spy_r{n}")
            md.append(_cmp_line(label, s, ix))
            gi["halten"].append({"label": label, "tage": n, **s, "index": ix})
        md += ["", "Nach Lage vor der Meldung (6 Monate halten):", ""] + CMP_HEAD
        for label, f in (("Kurs vorher schon über 20 % gestiegen (5 Tage)", lambda r: float(r["vorher5"]) > 20),
                         ("Kurs vorher ruhig (−10 bis +10 %)", lambda r: -10 <= float(r["vorher5"]) <= 10),
                         ("Kurs vorher gefallen (unter −10 %)", lambda r: float(r["vorher5"]) < -10)):
            g = [r for r in st if f(r)]
            s = _stats(g, "r126")
            md.append(_cmp_line(label, s, _idx_stats(g, "spy_r126")))
            gi["gruppen"].append({"label": label, **s})
        out["grossinvestor"] = gi
    return out


def analyze():
    with open(OUT / "signals.csv", encoding="utf-8") as fh:
        allrows = list(csv.DictReader(fh))
    missing = [r for r in allrows if r.get("missing") == "1"]
    rows = [r for r in allrows if r.get("missing") != "1" and r.get("closed") == "1"]
    elig = [r for r in rows if r["eligible"] == "1"]
    md = ["# Rückblick: Insider-Signale seit 2021", "",
          f"Stand {date.today():%d.%m.%Y}. {len(allrows)} Cluster-Kandidaten, davon {len(missing)} ohne Kurse "
          "(meist von der Börse verschwunden – diese fehlen, die Zahlen sind deshalb eher zu optimistisch). "
          f"Ausgewertet: {len(rows)} abgeschlossene Fälle, {len(elig)} davon erfüllten die Kaufregeln.", "",
          "„Gewinn“ = mit den Verkaufsregeln (Stop −12 %, Hälfte ab +25 %, Nachlauf −15 %, Zeit-Stop) "
          f"im Plus ausgestiegen, nach {COST * 100:.1f} % Kosten.", "",
          "| Gruppe | Fälle | Gewinnquote | Ø Rendite | schlechteste 10 % | beste 10 % |", "|---|---|---|---|---|---|",
          _line("alle Kandidaten", _stats(rows)), _line("erfüllen Kaufregeln", _stats(elig))]
    spy = [float(r["spy_r40"]) for r in elig if r.get("spy_r40")]
    if spy:
        md.append(f"\nZum Vergleich: S&P 500 im selben Zeitraum nach 8 Wochen Ø {statistics.mean(spy):+.1f} %, "
                  f"im Plus in {100 * sum(v > 0 for v in spy) / len(spy):.0f} % der Fälle.")

    md += ["", "## Alte Punkte (0–100) gegen Ergebnis", "",
           "| Punkte | Fälle | Gewinnquote | Ø Rendite | schlechteste 10 % | beste 10 % |", "|---|---|---|---|---|---|"]
    # Punkte direkt nachrechnen (wie signals.buy_signal, ohne Nachrichten)
    elig = [r for r in elig if r.get("change_since") not in (None, "")]
    for r in elig:
        n, v, ch = int(r["n_insiders"]), float(r["total_value"]), float(r["change_since"])
        s = min(n, 5) * 7 + (20 if v >= 5e6 else 15 if v >= 1e6 else 10 if v >= 250e3 else 5 if v >= 1e5 else 0)
        s += 15 if r["has_exec"] == "True" else 0
        s += 15 if ch <= 0 else 10 if ch <= 5 else 5 if ch <= MAX_RISE else 0
        p = float(r["pos52"]) if r["pos52"] else 1
        s += 10 if p < .25 else 5 if p < .5 else 0
        r["_score"] = s
    for lo, hi in ((0, 50), (50, 60), (60, 70), (70, 80), (80, 101)):
        md.append(_line(f"{lo}–{hi - 1}", _stats([r for r in elig if lo <= r["_score"] < hi])))

    md += ["", "## Einzelne Merkmale (nur Fälle, die die Kaufregeln erfüllen)", "",
           "| Merkmal | Bereich | Fälle | Gewinnquote | Ø Rendite | schlechteste 10 % | beste 10 % |", "|---|---|---|---|---|---|---|"]
    for name in FEATURES:
        vals = []
        for r in elig:
            x = _x(r, [name])
            if x is not None:
                vals.append((x[0], r))
        if len(vals) < 60:
            continue
        distinct = sorted({v for v, _ in vals})
        if len(distinct) <= 2:
            groups = [(f"= {d:g}", [r for v, r in vals if v == d]) for d in distinct]
        else:
            a, b = _q([v for v, _ in vals], 1 / 3), _q([v for v, _ in vals], 2 / 3)
            groups = [(f"≤ {a:.3g}", [r for v, r in vals if v <= a]), (f"{a:.3g}–{b:.3g}", [r for v, r in vals if a < v <= b]),
                      (f"> {b:.3g}", [r for v, r in vals if v > b])]
        for label, g in groups:
            s = _stats(g)
            if s["n"]:
                md.append(f"| {name} | {label} | {s['n']} | {s['win']} % | {s['avg']:+.1f} % | {s['p10']:+.1f} % | {s['p90']:+.1f} % |")

    # Modell: Training bis Ende 2024, Prüfung ab 2025 (Daten, die das Modell nie gesehen hat)
    # prior_buys bringt fast nichts (Gewicht ~0) und bräuchte live 40 Zusatzabrufe pro Lauf
    names = [n for n in FEATURES if n not in LIVE_SKIP and sum(_x(r, [n]) is not None for r in elig) >= 0.9 * len(elig)]
    data = [(x, r) for r in elig if (x := _x(r, names)) is not None]
    train = [(x, r) for x, r in data if r["date"] < "2025-01-01"]
    test = [(x, r) for x, r in data if r["date"] >= "2025-01-01"]
    y = lambda part: [int(float(r["ret_rules"]) > 0) for _, r in part]  # noqa: E731
    md += ["", "## Modell", "", f"Merkmale: {', '.join(names)}. Training: {len(train)} Fälle bis Ende 2024, "
           f"Prüfung: {len(test)} Fälle ab 2025 (vom Modell nie gesehen)."]
    if len(train) < 100 or len(test) < 30:
        md.append("\nZu wenige Fälle für ein verlässliches Modell.")
        (Path("docs") / "backtest.md").write_text("\n".join(md) + "\n", encoding="utf-8")
        print("\n".join(md))
        return
    m = fit_logistic([x for x, _ in train], y(train))
    pt = [predict(m, x) for x, _ in test]
    a_model, a_score = auc(pt, y(test)), auc([r["_score"] for _, r in test], y(test))
    md.append(f"\nTrennschärfe auf den Prüffällen (AUC, 0,5 = Münzwurf, 1 = perfekt): Modell {a_model:.3f}, alte Punkte {a_score:.3f}.")
    md += ["", "| Merkmal | Gewicht (standardisiert) |", "|---|---|"]
    for n, w in sorted(zip(names, m["w"]), key=lambda t: -abs(t[1])):
        md.append(f"| {n} | {w:+.3f} |")
    # Kalibrierung: vorhergesagt vs. tatsächlich (Prüffälle, in Fünfteln)
    order = sorted(zip(pt, test), key=lambda t: t[0])
    md += ["", "| Vorhersage (Prüffälle) | Fälle | tatsächliche Gewinnquote | Ø Rendite | schlechteste 10 % | beste 10 % |",
           "|---|---|---|---|---|---|"]
    k = 5
    for i in range(k):
        part = order[i * len(order) // k:(i + 1) * len(order) // k]
        s = _stats([r for _, (_, r) in part])
        md.append(f"| {100 * part[0][0]:.0f}–{100 * part[-1][0]:.0f} % | {s['n']} | {s['win']} % | {s['avg']:+.1f} % | {s['p10']:+.1f} % | {s['p90']:+.1f} % |")

    # Live-Modell = das bis 2024 trainierte; Stufen = was in den Prüffällen (ab 2025) wirklich passiert ist.
    # So zeigt die Seite keine geschönten Trainingswerte.
    bins = []
    for i in range(k):
        part = order[i * len(order) // k:(i + 1) * len(order) // k]
        bins.append({"bis": round(part[-1][0], 4) if i < k - 1 else 1.0, **_stats([r for _, (_, r) in part])})
    idx = [float(r["spy_r40"]) for _, r in test if r.get("spy_r40")]
    extra = analyze_extra(elig, md)
    model = {**extra,"stand": date.today().isoformat(), "features": names, **m, "stufen": bins,
             "test_auc": round(a_model, 3), "alt_auc": round(a_score, 3), "n": len(test), "n_training": len(train),
             "basis": _stats([r for _, r in test]), "fehlend": len(missing),
             "index": {"win": round(100 * sum(v > 0 for v in idx) / len(idx), 1), "avg": round(statistics.mean(idx), 1)} if idx else None}
    Path("data/model.json").write_text(json.dumps(model, indent=1), encoding="utf-8")
    (Path("docs") / "backtest.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))


if __name__ == "__main__":
    random.seed(1)
    {"collect": collect, "earnings": collect_earnings, "stakes": collect_stakes, "analyze": analyze}[sys.argv[1] if len(sys.argv) > 1 else "analyze"]()
