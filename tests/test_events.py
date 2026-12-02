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
