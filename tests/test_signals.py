from datetime import date, timedelta

from cockpit.signals import buy_signal, sell_signals, position_size

T = date(2026, 12, 1)


def hist(prices, end=T):
    n = len(prices)
    return [(end - timedelta(days=n - 1 - i), p) for i, p in enumerate(prices)]


def cluster(**kw):
    c = {"ticker": "ABC", "company": "Alpha", "n_insiders": 3, "has_exec": True,
         "total_value": 500_000, "last_trade_price": 10.0, "last_trade_date": T - timedelta(days=3)}
    c.update(kw)
    return c


def test_buy_eligible_basic():
    s = buy_signal(cluster(), hist([12, 11, 10, 10.4]), None)
    assert s["eligible"] is True
    assert round(s["change_since"], 1) == 4.0
    assert s["score"] >= 60


def test_two_insiders_need_exec():
    assert buy_signal(cluster(n_insiders=2, has_exec=True), hist([10]), None)["eligible"] is True
    assert buy_signal(cluster(n_insiders=2, has_exec=False), hist([10]), None)["eligible"] is False


def test_min_value_100k():
    assert buy_signal(cluster(total_value=99_999), hist([10]), None)["eligible"] is False
    assert buy_signal(cluster(total_value=100_000), hist([10]), None)["eligible"] is True


def test_too_late_over_10_percent():
    assert buy_signal(cluster(), hist([11.0]), None)["eligible"] is True
    assert buy_signal(cluster(), hist([11.01]), None)["eligible"] is False


def test_penny_stock_excluded():
    assert buy_signal(cluster(last_trade_price=0.9), hist([0.95]), None)["eligible"] is False


def test_negative_news_blocks():
    assert buy_signal(cluster(), hist([10]), "negativ")["eligible"] is False


def test_no_history_not_eligible():
    s = buy_signal(cluster(), [], None)
    assert s["eligible"] is False and s["price"] is None


def pos(**kw):
    p = {"ticker": "ABC", "kaufkurs": 10.0, "kaufdatum": (T - timedelta(days=10)).isoformat(),
         "stueck": 10, "einsatz_eur": 100, "teilverkauft": False}
    p.update(kw)
    return p


def kinds(sigs):
    return {s["kind"] for s in sigs}


def test_stop_loss_minus_12():
    assert "STOP" in kinds(sell_signals(pos(), hist([10, 8.8]), None, 0, T))
    assert "STOP" not in kinds(sell_signals(pos(), hist([10, 8.81]), None, 0, T))


def test_partial_sale_at_25():
    assert "TEILVERKAUF" in kinds(sell_signals(pos(), hist([10, 12.5]), None, 0, T))
    assert "TEILVERKAUF" not in kinds(sell_signals(pos(teilverkauft=True), hist([10, 12.5]), None, 0, T))


def test_trailing_only_after_25_percent_high():
    assert "NACHLAUF" in kinds(sell_signals(pos(), hist([10, 14, 11.9]), None, 0, T))
    assert "NACHLAUF" not in kinds(sell_signals(pos(), hist([10, 12, 10.1]), None, 0, T))


def test_time_stop_84_days():
    old = pos(kaufdatum=(T - timedelta(days=84)).isoformat())
    assert "ZEIT" in kinds(sell_signals(old, hist([10, 10.4]), None, 0, T))
    assert "ZEIT" not in kinds(sell_signals(old, hist([10, 10.5]), None, 0, T))


def test_news_and_insider_sells():
    k = kinds(sell_signals(pos(), hist([10, 10]), "negativ", 2, T))
    assert {"NEWS", "INSIDER"} <= k


def test_position_size():
    assert position_size(1000, []) == 350
    assert position_size(1000, [pos(einsatz_eur=350), pos(einsatz_eur=350)]) == 300
    assert position_size(1000, [pos(), pos(), pos()]) == 0


def test_crash_since_insider_buy_excluded():
    assert buy_signal(cluster(), hist([7.5]), None)["eligible"] is True
    s = buy_signal(cluster(), hist([7.49]), None)
    assert s["eligible"] is False and "eingebrochen" in s["fails"][0]
