from datetime import date

from cockpit import prices
from cockpit.prices import parse_yahoo, parse_stooq


def test_yahoo_filters_none():
    js = {"chart": {"result": [{
        "timestamp": [1764547200, 1764633600, 1764720000],
        "indicators": {"quote": [{"close": [10.0, None, 11.5]}]},
    }]}}
    h = parse_yahoo(js)
    assert [p for _, p in h] == [10.0, 11.5]
    assert isinstance(h[0][0], date)


def test_yahoo_empty_result():
    assert parse_yahoo({"chart": {"result": None, "error": {"code": "Not Found"}}}) == []


def test_stooq_csv():
    csv = "Date,Open,High,Low,Close,Volume\n2026-11-27,1,2,0.5,1.5,100\n2026-11-28,1,2,0.5,0,100\n"
    assert parse_stooq(csv) == [(date(2026, 11, 27), 1.5)]


def test_stooq_no_data():
    assert parse_stooq("No data") == []


def test_get_history_falls_back(monkeypatch):
    def boom(url, timeout=20):
        raise OSError("blocked")
    monkeypatch.setattr(prices, "get_json", boom)
    monkeypatch.setattr(prices, "get_text", lambda url, timeout=20: "Date,Open,High,Low,Close,Volume\n2026-11-27,1,2,0.5,1.5,100\n")
    assert prices.get_history("abc") == [(date(2026, 11, 27), 1.5)]


def test_get_history_all_fail(monkeypatch):
    def boom(*a, **k):
        raise OSError("blocked")
    monkeypatch.setattr(prices, "get_json", boom)
    monkeypatch.setattr(prices, "get_text", boom)
    assert prices.get_history("abc") == []


def test_avg_dollar_volume():
    from cockpit.prices import avg_dollar_volume
    assert avg_dollar_volume([(10, 100), (None, 5), (20, 100)]) == 1500
    assert avg_dollar_volume([]) is None
