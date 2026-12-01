from datetime import date
from pathlib import Path

from cockpit.insiders import parse_table, build_clusters

HTML = (Path(__file__).parent / "fixtures" / "openinsider.html").read_text()


def test_parse_reads_columns_by_name():
    rows = parse_table(HTML)
    assert len(rows) == 5
    r = rows[0]
    assert r["ticker"] == "ABC"
    assert r["insider"] == "Miller John"
    assert r["title"] == "CEO, Dir"
    assert r["trade_type"] == "P - Purchase"
    assert r["price"] == 10.5
    assert r["value"] == 210000.0
    assert r["trade_date"] == date(2026, 11, 25)
    assert r["filing_date"] == date(2026, 11, 27)


def test_parse_returns_empty_without_table():
    assert parse_table("<html>nothing</html>") == []


def test_clusters_only_recent_purchases():
    rows = parse_table(HTML)
    cl = build_clusters(rows, days=14, today=date(2026, 12, 1))
    assert [c["ticker"] for c in cl] == ["ABC"]
    c = cl[0]
    assert c["n_insiders"] == 2
    assert c["has_exec"] is True
    assert c["total_value"] == 210000 + 54000 + 10900
    assert c["last_trade_date"] == date(2026, 11, 26)
    assert c["last_trade_price"] == 10.9
    assert c["company"] == "Alpha Bau Corp"


def test_exec_detection_ignores_directors():
    rows = [
        {"ticker": "Q", "company": "Q", "insider": "A", "title": "Dir", "trade_type": "P - Purchase",
         "price": 1.0, "value": 1.0, "trade_date": date(2026, 11, 30), "filing_date": date(2026, 11, 30), "qty": 1.0},
        {"ticker": "Q", "company": "Q", "insider": "B", "title": "Director", "trade_type": "P - Purchase",
         "price": 1.0, "value": 1.0, "trade_date": date(2026, 11, 30), "filing_date": date(2026, 11, 30), "qty": 1.0},
    ]
    assert build_clusters(rows, today=date(2026, 12, 1))[0]["has_exec"] is False
