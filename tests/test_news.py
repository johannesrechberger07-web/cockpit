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


def test_analyze_without_key():
    assert analyze([{"title": "a", "link": "l"}], {}, "") == {}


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
