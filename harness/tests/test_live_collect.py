from datetime import UTC, date, datetime

from harness import live_collect as collect


def test_close_time_and_calendar():
    assert collect.close_time(date(2026, 10, 7)) == datetime(2026, 10, 7, 20, 0, tzinfo=UTC)
    assert collect.close_time(date(2026, 11, 27)) == datetime(2026, 11, 27, 18, 0, tzinfo=UTC)   # half day
    for bad in (date(2026, 10, 10), date(2026, 11, 26)):
        try:
            collect.close_time(bad)
            raise AssertionError("expected SystemExit")
        except SystemExit:
            pass


def test_query_template_filled():
    eq = {"asset": "equity", "name": "EQT", "ticker": "EQT"}
    cr = {"asset": "crypto", "name": "XRP", "ticker": "XRP"}
    t = datetime(2026, 10, 7, 17, 30, tzinfo=UTC)
    assert collect.query_for(eq, "EQT (EQT) closing price {{date}}", "October 7, 2026", t) == \
        "EQT (EQT) closing price October 7, 2026"
    assert collect.query_for(cr, "XRP (XRP) price {{date}} {{time}}", "", t) == "XRP (XRP) price October 7, 2026 17:30 UTC"


def test_2027_calendar():
    assert collect.close_time(date(2027, 11, 26)) == datetime(2027, 11, 26, 18, 0, tzinfo=UTC)   # half day
    assert collect.close_time(date(2027, 12, 31)) == datetime(2027, 12, 31, 21, 0, tzinfo=UTC)   # New Year's 2028 not observed
    for holiday in (date(2027, 3, 26), date(2027, 6, 18), date(2027, 7, 5), date(2027, 12, 24)):
        try:
            collect.close_time(holiday)
            raise AssertionError(f"expected SystemExit for {holiday}")
        except SystemExit:
            pass


def test_exception_in_our_code_is_classed_local_not_the_vendors(monkeypatch):
    from harness import adapters

    def broken(*_a, **_k):
        raise RuntimeError("adapter bug")

    monkeypatch.setattr(adapters, "search", broken)
    row = collect._call_once("exa_lite", "q", {})
    assert row["status"] == "error" and row["error"].startswith("our code: ") and row["error_class"] == "local"
