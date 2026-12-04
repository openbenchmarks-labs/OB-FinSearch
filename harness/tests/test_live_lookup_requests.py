"""Live lookup calls Tako differently; everything else is identical in both modes."""

import os

os.environ.setdefault("TAKO_API_KEY", "test")

from harness import adapters, search_api
from harness.adapters.tako import card_hits


def test_tako_live_request_adds_data_source_and_cards_come_first():
    tako = adapters.get("tako")
    assert set(tako.search_request("XRP price", 10).body["sources"]) == {"web"}
    assert set(tako.live_search_request("XRP price", 10).body["sources"]) == {"data", "web"}
    payload = {
        "cards": [{"card_id": "c1", "title": "XRP to USD conversion rate",
                   "description": "The current rate is $1.36036 per XRP.", "semantic_description": "Source: CoinMarketCap.",
                   "webpage_url": "https://tako.com/card/c1",
                   "content": {"dataset": {"columns": [{"name": "Timestamp"}, {"name": "XRP (USD)"}],
                                           "rows": [["2026-10-08T18:50:00+00:00", 1.3603], ["2026-10-08T18:55:00+00:00", 1.3610]]}}}],
        "web_results": [{"url": "https://coinmarketcap.com/currencies/xrp/", "title": "XRP price", "snippet": "$1.36"}],
    }
    assert [h["url"] for h in tako.parse_hits(payload, 10)] == ["https://coinmarketcap.com/currencies/xrp/"]
    live = tako.live_parse_hits(payload, 10)
    assert [h["url"] for h in live] == ["https://tako.com/card/c1", "https://coinmarketcap.com/currencies/xrp/"]
    assert live[0]["metadata"] == {"kind": "card", "card_id": "c1", "n_rows": 2}
    assert "1.361" in live[0]["snippet"] and "cannot be fetched" in live[0]["snippet"]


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


def test_unreadable_200_reply_is_our_failed_call_and_keeps_its_charge(monkeypatch):
    from harness.live_collect import error_class
    list_price = adapters.get("exa_lite").search_unit_cost_usd
    for body in ({"results": ["not an object"], "costDollars": {"total": 0.004}}, {"_raw": "<html>"}, []):
        monkeypatch.setattr(search_api, "send", lambda req, _b=body, **__: search_api.VendorCall("ok", 1, {}, _b, None))
        call = adapters.search("exa_lite", "ETH price", max_results=5)
        assert call.status == "error" and call.error.startswith("unreadable reply: ") and call.hits == []
        assert call.cost_usd == list_price
        assert error_class(call.status, call.error) == "local"
