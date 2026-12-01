from datetime import datetime, timezone

from cockpit import news
from cockpit.news import parse_rss, analyze, extract_json

RSS = """<?xml version="1.0"?><rss><channel>
<item><title>Fed holds rates</title><link>https://x/1</link><pubDate>Mon, 30 Nov 2026 14:00:00 GMT</pubDate></item>
<item><title>  Chipmaker beats   estimates </title><link>https://x/2</link></item>
</channel></rss>"""


def test_parse_rss():
    items = parse_rss(RSS)
    assert [i["title"] for i in items] == ["Fed holds rates", "Chipmaker beats estimates"]
    assert items[0]["link"] == "https://x/1"


def test_parse_rss_garbage():
    assert parse_rss("not xml") == []


def test_analyze_without_key_uses_keywords():
    out = analyze([{"title": "a", "link": "l"}], {"ABC": [{"title": "ABC recalls 1 million cars", "link": "x"}]}, "")
    assert out["quelle"] == "stichwort"
    assert out["ticker"]["ABC"]["stimmung"] == "negativ"


NOW = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)


def test_score_headline_directions():
    assert news.score_headline("Acme beats estimates, raises full-year guidance")[0] >= 5
    assert news.score_headline("Acme files for Chapter 11 bankruptcy")[0] <= -3
    assert news.score_headline("Fed holds rates steady")[0] == 0
    assert news.score_headline("Missile maker expands plant")[0] == 0  # "miss" nicht in "Missile"


def test_keyword_analyze_format_and_rules():
    per = {
        "ABC": [{"title": "ABC beats estimates", "link": "a", "published": "Mon, 30 Nov 2026 14:00:00 GMT"}],
        "XYZ": [{"title": "XYZ shares plunge after weak quarter", "link": "b", "published": "Mon, 30 Nov 2026 14:00:00 GMT"},
                {"title": "XYZ faces SEC probe over accounting", "link": "c", "published": "Mon, 30 Nov 2026 15:00:00 GMT"}],
        "OLD": [{"title": "OLD announces class action settlement", "link": "d", "published": "Mon, 01 Jun 2026 14:00:00 GMT"}],
    }
    market = [{"title": "Retailers rally; Acme (NASDAQ: ABC) jumps", "link": "m"}, {"title": "Stocks fall", "link": "n"}]
    out = news.keyword_analyze(market, per, now=NOW)
    assert out["ticker"]["ABC"]["stimmung"] == "positiv"
    assert out["ticker"]["XYZ"]["stimmung"] == "negativ"      # SEC-Ermittlung = klares Ereignis
    assert "OLD" not in out["ticker"]                          # zu alt
    titles = [m["titel"] for m in out["markt"]]
    assert "Retailers rally; Acme (NASDAQ: ABC) jumps" in titles
    assert "Stocks fall" not in titles                          # kein Ticker genannt
    item = out["markt"][0]
    assert set(item) >= {"titel", "link", "zusammenfassung", "aktien"}
    assert item["aktien"][0]["richtung"] in ("positiv", "negativ") and 1 <= item["aktien"][0]["staerke"] <= 3


def test_real_headlines_from_first_run():
    s = news.score_headline
    # "Default" in einer Meldung über eine andere Firma darf kein Zahlungsausfall-Ereignis sein
    assert s("CoreWeave’s Swaps Price a 68% Default Chance. That’s Bad News for Galaxy Digital")[1] < 3
    assert s("Contango Silver & Gold Intersects Gold and Advances Underground Exploration")[0] == 0
    assert s("CytoSorbents Announces Closing of $6.25 Million Common Stock Financing")[0] < 0
    assert s("Once Upon A Farm Stock Sees Fair Value Falls After Recall And Guidance Cut")[1] == 3
    assert s("Issuer defaults on bond payments")[1] == 3


def test_small_signals_do_not_add_up_to_strong():
    per = {"SNEX": [{"title": "SNEX Q4 Earnings Miss Estimates Despite Revenue Growth, Stock Dips", "link": "x",
                     "published": "Mon, 30 Nov 2026 14:00:00 GMT"}]}
    out = news.keyword_analyze([], per, now=NOW)
    assert out["markt"][0]["aktien"][0]["staerke"] == 2
    assert out["ticker"]["SNEX"]["stimmung"] == "neutral"


def test_price_drop_alone_does_not_block():
    per = {"XYZ": [{"title": "XYZ stock tumbles 8%", "link": "b", "published": "Mon, 30 Nov 2026 14:00:00 GMT"}]}
    assert news.keyword_analyze([], per, now=NOW)["ticker"]["XYZ"]["stimmung"] == "neutral"


def test_extract_json_from_fenced_text():
    assert extract_json('Hier:\n```json\n{"markt": []}\n```') == {"markt": []}
    assert extract_json("kein json") == {}


def test_analyze_calls_api(monkeypatch):
    seen = {}

    def fake_post(url, payload, headers, timeout=60):
        seen["payload"] = payload
        return {"content": [{"type": "text", "text": '{"markt": [{"titel": "Zinsen"}], "ticker": {"ABC": {"stimmung": "negativ", "grund": "x"}}}'}]}

    monkeypatch.setattr(news, "post_json", fake_post)
    out = analyze([{"title": "Fed", "link": "l"}], {"ABC": [{"title": "ABC recall", "link": "m"}]}, "key")
    assert out["ticker"]["ABC"]["stimmung"] == "negativ"
    assert "ABC recall" in seen["payload"]["messages"][0]["content"]
