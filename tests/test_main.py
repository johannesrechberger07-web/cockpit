import json
from datetime import date, timedelta
from types import SimpleNamespace

from cockpit import main
from cockpit.notify import new_alerts

T = date(2026, 12, 1)


def test_new_alerts_dedup_and_prune():
    state = {"gemeldet": {"OLD": "2026-08-01", "B": "2026-11-30"}}
    a = [{"key": "A"}, {"key": "B"}]
    assert [x["key"] for x in new_alerts(a, state, T)] == ["A"]
    assert "OLD" not in state["gemeldet"]
    assert new_alerts(a, state, T) == []


def fake_src(sent):
    hist = [(T - timedelta(days=5 - i), p) for i, p in enumerate([12, 11, 10, 10.2, 10.3])]
    trades = [
        {"ticker": "ABC", "company": "Alpha", "insider": n, "title": t, "trade_type": "P - Purchase",
         "price": 10.0, "qty": 1, "value": 200_000, "trade_date": T - timedelta(days=2), "filing_date": T - timedelta(days=1)}
        for n, t in [("A", "CEO"), ("B", "Dir"), ("C", "Dir")]
    ]
    return SimpleNamespace(
        purchases=lambda: trades,
        sales=lambda t: [],
        history=lambda t: hist if t in ("ABC", "HELD") else [],
        ticker_news=lambda t: [],
        market_news=lambda: [{"title": "Fed", "link": "l"}],
        analyze=lambda m, p, k: {},
        send=lambda *a, **k: sent.append(a) or True,
        dollar_volume=lambda t: 800_000,
    )


def test_run_writes_data_and_notifies_once(tmp_path):
    (tmp_path / "positions.json").write_text(json.dumps({"kapital": 1000, "positionen": [
        {"ticker": "HELD", "kaufkurs": 12.0, "kaufdatum": "2026-11-20", "stueck": 20, "einsatz_eur": 220}]}))
    sent = []
    kw = dict(src=fake_src(sent), today=T, root=tmp_path, env={"NTFY_TOPIC": "t"})
    main.run(**kw)
    data = json.loads((tmp_path / "site" / "data.json").read_text())
    assert data["kauf"][0]["ticker"] == "ABC"
    assert data["radar"][0]["ticker"] == "ABC"
    assert data["depot"][0]["ticker"] == "HELD"
    assert any(s["kind"] == "STOP" for s in data["depot"][0]["signale"])
    assert data["vorschlag_betrag"] == 350
    n_first = len(sent)
    assert n_first == 2  # 1 Kauf + 1 Stop
    main.run(**kw)
    assert len(sent) == n_first


def test_run_survives_broken_positions_and_source(tmp_path):
    (tmp_path / "positions.json").write_text("{kaputt")
    src = fake_src([])

    def boom():
        raise OSError("down")
    src.purchases = boom
    main.run(src=src, today=T, root=tmp_path, env={})
    data = json.loads((tmp_path / "site" / "data.json").read_text())
    assert data["kauf"] == [] and data["depot"] == []
    assert len(data["warnungen"]) == 2


def test_strong_negative_market_news_blocks_buy(tmp_path):
    src = fake_src([])
    src.analyze = lambda m, p, k: {"markt": [{"titel": "x", "aktien": [{"ticker": "ABC", "richtung": "negativ", "staerke": 3}]}]}
    main.run(src=src, today=T, root=tmp_path, env={"ANTHROPIC_API_KEY": "k"})
    data = json.loads((tmp_path / "site" / "data.json").read_text())
    assert data["kauf"] == []
    assert "Nachrichten negativ" in data["beobachten"][0]["fails"]


def test_no_topic_marks_nothing(tmp_path):
    sent = []
    main.run(src=fake_src(sent), today=T, root=tmp_path, env={})
    state = json.loads((tmp_path / "data" / "state.json").read_text())
    assert state.get("gemeldet", {}) == {} and sent == []


def test_limit_marks_only_sent():
    state = {}
    a = [{"key": str(i)} for i in range(10)]
    assert len(new_alerts(a, state, T, 6)) == 6
    assert len(state["gemeldet"]) == 6
    assert [x["key"] for x in new_alerts(a, state, T, 6)] == ["6", "7", "8", "9"]


def test_model_assessment_is_attached(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "model.json").write_text(json.dumps({
        "features": ["n_insiders", "has_exec"], "mu": [2, 0.5], "sd": [1, 0.5], "w": [0.5, 0.2], "b": 0.0, "n": 500,
        "stufen": [{"bis": 0.5, "n": 100, "win": 45.0, "avg": -1.0, "median": -2.0, "p10": -13.0, "p90": 20.0},
                   {"bis": 1.0, "n": 100, "win": 60.0, "avg": 4.0, "median": 2.0, "p10": -12.5, "p90": 35.0}]}))
    main.run(src=fake_src([]), today=T, root=tmp_path, env={})
    data = json.loads((tmp_path / "site" / "data.json").read_text())
    e = data["kauf"][0]["einschaetzung"]
    assert e["stufe"]["win"] == 60.0 and 50 < e["chance"] <= 100
    assert data["modell"]["n"] == 500


def test_relevant_news_filter():
    items = [{"title": "Alpha Bau wins contract"}, {"title": "Stocks rally on Fed"}, {"title": "ABC beats estimates"}]
    assert [i["title"] for i in main.relevant(items, "ABC", "Alpha Bau Corp")] == ["Alpha Bau wins contract", "ABC beats estimates"]


def test_earnings_dates_and_stakes(tmp_path):
    src = fake_src([])
    calls = []
    src.earnings = lambda d: calls.append(d) or {"ABC": "2026-12-10", "OLD": "2026-11-01"}
    src.stakes = lambda a, b: [
        {"ticker": "ABC", "firma": "Alpha", "investor": "Fonds A", "datum": "2026-11-28", "form": "SCHEDULE 13D", "sic": "1000"},
        {"ticker": "ABC", "firma": "Alpha", "investor": "Fonds B", "datum": "2026-11-20", "form": "SCHEDULE 13D", "sic": "1000"},
        {"ticker": "SPAC", "firma": "Mantel", "investor": "X", "datum": "2026-11-28", "form": "SCHEDULE 13D", "sic": "6770"},
        {"ticker": "HELD", "firma": "Held", "investor": "Y", "datum": "2026-11-27", "form": "SCHEDULE 13D", "sic": "2000"}]
    main.run(src=src, today=T, root=tmp_path, env={})
    data = json.loads((tmp_path / "site" / "data.json").read_text())
    assert data["kauf"][0]["zahlen_termin"] == "2026-12-10"
    assert data["kauf"][0]["grossinvestor"]["investor"] == "Fonds A"
    assert [s["ticker"] for s in data["grossinvestoren"]] == ["ABC", "HELD"]
    assert data["grossinvestoren"][1]["seit_meldung"] is not None
    main.run(src=src, today=T, root=tmp_path, env={})
    assert len(calls) == 1  # Termine nur einmal am Tag holen
