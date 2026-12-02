from datetime import date, timedelta

from cockpit import backtest as bt

D0 = date(2023, 3, 1)


def series(prices):
    return [(D0 + timedelta(days=i), p) for i, p in enumerate(prices)]


def test_stop_loss():
    ret, days, why, done = bt.simulate_rules(series([10, 9.5, 8.7]), 10)
    assert why == "Stop" and done and round(ret, 3) == round(-0.13 - bt.COST, 3)


def test_half_then_trailing():
    # +30 % -> Hälfte verkauft, dann 15 % unter Hoch (13 -> 11,05) -> Rest raus
    ret, _, why, _ = bt.simulate_rules(series([10, 13, 12, 11.0]), 10)
    assert why == "Nachlauf"
    assert round(ret, 3) == round(0.5 * 0.30 + 0.5 * 0.10 - bt.COST, 3)


def test_time_stop():
    prices = [10] + [10.1] * 100
    ret, days, why, _ = bt.simulate_rules(series(prices), 10)
    assert why == "Zeit" and days == bt.TIME_DAYS


def test_open_position():
    *_, why, done = bt.simulate_rules(series([10, 10.5, 11]), 10)
    assert why == "offen" and not done


def P(t, ins, td, fd, val, title="Dir", price=5.0, own="+10%"):
    return {"ticker": t, "insider": ins, "trade_date": td, "filing_date": fd, "value": val, "title": title,
            "price": price, "trade_type": "P - Purchase", "delta_own": own}


def test_build_candidates_cluster_and_cooldown():
    d = date(2023, 5, 10)
    ps = [P("ABC", "A", d, d, 80_000, "CEO"), P("ABC", "B", d + timedelta(days=2), d + timedelta(days=3), 60_000, own="New"),
          P("ABC", "C", d + timedelta(days=5), d + timedelta(days=6), 50_000),           # innerhalb Sperrfrist
          P("XYZ", "A", d, d, 500_000)]                                                   # nur 1 Insider
    c = bt.build_candidates(ps)
    assert [x["ticker"] for x in c] == ["ABC"]
    assert c[0]["date"] == d + timedelta(days=3) and c[0]["n_insiders"] == 2 and c[0]["has_exec"]
    assert c[0]["delta_own"] == 100.0


def test_auc_and_logistic():
    X = [[i] for i in range(40)]
    y = [int(i >= 20) for i in range(40)]
    m = bt.fit_logistic(X, y, iters=500)
    p = [bt.predict(m, x) for x in X]
    assert bt.auc(p, y) == 1.0
    assert p[0] < 0.5 < p[-1]
    assert bt.auc([0.5] * 4, [0, 1, 0, 1]) == 0.5
