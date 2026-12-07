"""Live lookup calls Tako differently; everything else is identical in both modes."""

import os

os.environ.setdefault("TAKO_API_KEY", "test")

from harness import adapters, search_api
from harness.adapters.tako import card_hits


def test_tako_live_request_adds_data_source_and_cards_come_first():
    tako = adapters.get("tako")
    assert set(tako.search_request("EQT closing price", 10).body["sources"]) == {"web"}
    assert set(tako.live_search_request("EQT closing price", 10).body["sources"]) == {"data", "web"}
    payload = {
        "cards": [{"card_id": "c1", "title": "EQT stock price",
                   "description": "EQT closed at $52.31.", "semantic_description": "Source: Nasdaq.",
                   "webpage_url": "https://tako.com/card/c1",
                   "content": {"dataset": {"columns": [{"name": "Timestamp"}, {"name": "EQT (USD)"}],
                                           "rows": [["2026-10-07T19:55:00+00:00", 52.25], ["2026-10-07T20:00:00+00:00", 52.31]]}}}],
        "web_results": [{"url": "https://www.nasdaq.com/market-activity/stocks/eqt", "title": "EQT", "snippet": "$52.31"}],
    }
    assert [h["url"] for h in tako.parse_hits(payload, 10)] == ["https://www.nasdaq.com/market-activity/stocks/eqt"]
    live = tako.live_parse_hits(payload, 10)
    assert [h["url"] for h in live] == ["https://tako.com/card/c1", "https://www.nasdaq.com/market-activity/stocks/eqt"]
    assert live[0]["metadata"] == {"kind": "card", "card_id": "c1", "n_rows": 2}
    assert "52.31" in live[0]["snippet"] and "cannot be fetched" in live[0]["snippet"]


def test_other_adapters_are_unchanged_in_live_mode():
    class Acme(search_api.Adapter):
        key, provider, env_keys = "acme_test", "Acme", ()

        def search_request(self, query, max_results):
            return search_api.HttpRequest("GET", "https://acme.example/s", {}, params={"q": query})

        def parse_hits(self, payload, max_results):
            return [search_api.hit("https://acme.example/1", "one", "1")]

    a = Acme()
    assert a.live_search_request("q", 10) == a.search_request("q", 10)
    assert a.live_parse_hits({}, 10) == a.parse_hits({}, 10)
    assert isinstance(card_hits({"cards": "not a list"}), list) and card_hits({}) == []
