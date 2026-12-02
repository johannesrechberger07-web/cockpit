from datetime import date, timedelta

from cockpit import backtest, events

D = date(2024, 1, 2)


def test_parse_stake_hit_takes_subject_and_investor():
    src = {"form": "SCHEDULE 13D", "file_date": "2026-12-01", "adsh": "x", "sics": ["3728", "3420"],
           "display_names": ["AIR INDUSTRIES GROUP  (AIRI)  (CIK 0001009891)", "Star Equity Fund, LP  (CIK 0001915673)"]}
    s = events.parse_stake_hit(src)
    assert s["ticker"] == "AIRI" and s["investor"] == "Star Equity Fund, LP" and s["sic"] == "3728"
    assert s["firma"] == "AIR INDUSTRIES GROUP"


def test_parse_stake_hit_skips_amendments_and_missing_ticker():
    base = {"file_date": "2026-12-01", "display_names": ["Alight, Inc. /DE  (CIK 0001844744)", "ADIA  (CIK 0001362558)"]}
    assert events.parse_stake_hit({**base, "form": "SC 13D"}) is None
    assert events.parse_stake_hit({**base, "form": "SC 13D/A",
                                   "display_names": ["X Corp  (XX)  (CIK 1)", "Y  (CIK 2)"]}) is None


def test_parse_earnings_day():
    js = {"data": {"rows": [{"symbol": "aapl", "surprise": "5.56", "time": "time-pre-market"},
                            {"symbol": "SHEL", "surprise": "N/A"}, {"symbol": ""}]}}
    rows = events.parse_earnings_day(js)
    assert rows == [{"ticker": "AAPL", "surprise": 5.56, "zeit": "time-pre-market"},
                    {"ticker": "SHEL", "surprise": None, "zeit": ""}]


def test_upcoming_earnings_first_date_wins_and_skips_weekend():
    calls = []

    def fake(d):
        calls.append(d)
        return [{"ticker": "ABC"}] if d.day in (4, 11) else [{"ticker": "XYZ"}]
    out = events.upcoming_earnings(date(2026, 12, 4), days=8, fetch=fake)  # Freitag
    assert out["ABC"] == "2026-12-04" and out["XYZ"] == "2026-12-07"
    assert all(d.weekday() < 5 for d in calls)


def _path(prices):
    return [(D + timedelta(days=i), p) for i, p in enumerate(prices)]


def test_simulate_without_stop_holds_through_dip():
    path = _path([10] + [8] * 100 + [13] * 100)
    ret, days, why, done = backtest.simulate(path, 10, None, None, None, None, 182)
    assert why == "Ende" and done and abs(ret - (0.3 - backtest.COST)) < 1e-9
    ret2, _, why2, _ = backtest.simulate(path, 10)  # deine Regeln: Stop bei -12 %
    assert why2 == "Stop" and ret2 < 0


def test_simulate_rules_unchanged():
    path = _path([10, 10.5, 12.6, 12.0, 10.6])
    assert backtest.simulate_rules(path, 10) == backtest.simulate(path, 10)


def test_analyze_extra_with_all_sources(tmp_path, monkeypatch):
    import csv
    import json
    import random
    monkeypatch.setattr(backtest, "OUT", tmp_path)
    rnd = random.Random(3)
    elig = []
    for i in range(300):
        r = {"ticker": f"T{i % 50}", "date": (D + timedelta(days=i)).isoformat(), "ret_rules": str(rnd.uniform(-15, 20)),
             "spy_r40": "1.0", "spy_r126": "2.0", "spy_r252": "-1.0", "vol_spike": str(rnd.uniform(0.5, 6))}
        for k in backtest.VARIANTS:
            r[f"ret_{k}"], r[f"closed_{k}"] = str(rnd.uniform(-30, 40)), "1"
        elig.append(r)
    (tmp_path / "earnings.json").write_text(json.dumps(
        {(D + timedelta(days=d)).isoformat(): [[f"T{t}", 3.0 if t % 2 else -2.0] for t in range(50)] for d in range(0, 330, 30)}))
    keys = ["ticker", "datum", "kurs", "sic", "vorher5", "r20", "spy_r20", "r63", "spy_r63", "r126", "spy_r126", "r252", "spy_r252"]
    with open(tmp_path / "stakes.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        for i in range(80):
            w.writerow({"ticker": "S", "datum": "2024-01-01", "kurs": "5", "sic": "6770" if i < 10 else "2836",
                        "vorher5": str(rnd.uniform(-30, 40)), "r20": "1", "spy_r20": "1", "r63": "-2", "spy_r63": "",
                        "r126": str(rnd.uniform(-50, 80)), "spy_r126": "3", "r252": "", "spy_r252": ""})
    md = []
    out = backtest.analyze_extra(elig, md)
    assert [v["key"] for v in out["regeln"]] == list(backtest.VARIANTS)
    assert out["regeln"][0]["n"] == 300 and out["regeln"][0]["index"]["win"] == 100.0
    assert len(out["zahlen"]) == 5 and sum(z["n"] for z in out["zahlen"][:3]) > 0
    assert len(out["volumen"]) == 3
    gi = out["grossinvestor"]
    assert gi["n"] == 70  # SPACs (6770) raus
    assert gi["halten"][3]["n"] == 0 and gi["halten"][1]["index"] is None
    assert any("Großinvestor" in line for line in md)


def test_analyze_extra_without_new_columns(tmp_path, monkeypatch):
    monkeypatch.setattr(backtest, "OUT", tmp_path)
    assert backtest.analyze_extra([{"ticker": "A", "date": "2024-01-01", "ret_rules": "1"}], []) == {}
