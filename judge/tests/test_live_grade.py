from datetime import date

import pytest

from judge import live_answer_keys as keys
from judge import live_grade as grade



def test_equity_classes():
    rows = [{"ticker": "X", "t_sent": 1000, "extracted": {"price": p, "currency": c}}
            for p, c in [(50.009, "USD"), (48.0, "USD"), (45.0, "EUR"), (49.0, "USD"), (None, None)]]
    out = grade.grade_equity(rows, {"trade_date": "2026-10-07"}, keys.MockCloseSource("50,48"))
    assert [o["class"] for o in out] == ["close", "prior_close", "wrong_currency", "other", "none"]

    class Key:
        def closes(self, tickers, day):
            return {"X": {"close": 50.0, "prior_close": 48.0, "last_trade_low": 49.5, "last_trade_high": 49.6,
                          "after_hours": [[900, 51.0, 51.2], [1100, 52.0, 52.0]]}}

    rows = [{"ticker": "X", "t_sent": 1000, "extracted": ex}
            for ex in [{"price": 49.55}, {"price": 51.1}, {"price": 52.0}, {"_error": "timeout"}]]
    out = grade.grade_equity(rows, {"trade_date": "2026-10-07"}, Key())
    assert [o["class"] for o in out] == ["last_trade", "after_hours", "other", "extract_failed"]


def test_file_close_source(tmp_path):
    (tmp_path / "live-closes.jsonl").write_text(
        '{"date": "2026-10-07", "ticker": "EQT", "close": 52.31, "prior_close": 52.47}\n')
    src = keys.close_source(str(tmp_path))
    assert src.closes(["EQT", "EPD"], date(2026, 10, 7)) == {
        "EQT": {"close": 52.31, "prior_close": 52.47}, "EPD": {"close": None, "prior_close": None}}
    with pytest.raises(keys.KeyNotAvailable):
        src.closes(["EQT"], date(2026, 10, 8))


def test_plugged_close_source():
    src = keys.close_source("7,6", "judge.live_answer_keys:MockCloseSource")
    assert src.closes(["A"], date(2026, 10, 7))["A"] == {"close": 7.0, "prior_close": 6.0}


def test_summary_reports_extraction_and_vendor_cost(tmp_path):
    ex = {"_usage": {"input": 1_000_000, "cached_input": 0, "output": 100_000}}   # $4 + $2 at the Sol reference price
    assert grade.extract_cost(ex) == 6.0 and grade.extract_cost({}) == 0.0
    graded = [{"asset": "equity", "vendor": "v", "offset_s": 5, "ticker": "X", "class": "close", "correct": True,
               "key_available": True, "latency_ms": 100, "extract_cost_usd": 6.0, "vendor_cost_usd": 0.5},
              {"asset": "equity", "vendor": "v", "offset_s": 30, "ticker": "X", "class": "last_trade", "correct": False,
               "key_available": True, "latency_ms": 100, "extract_cost_usd": 1.0, "vendor_cost_usd": 0.5}]
    text = grade.write_live_summary(tmp_path, graded).read_text()
    assert "| v | $7.00 | $1.00 | $8.00 |" in text and "| v | 100% | 0% | 50% |" in text


@pytest.mark.parametrize("error_class, stays_wrong", [("local", False), ("account", False), ("rate_limit", False),
                                                      ("vendor", True)])
def test_failed_live_call_is_left_out_when_ours_and_wrong_when_the_vendors(tmp_path, error_class, stays_wrong):
    base = {"asset": "equity", "vendor": "v", "offset_s": 5, "ticker": "X", "key_available": True, "latency_ms": 100}
    graded = [base | {"status": "ok", "error_class": None, "class": "close", "correct": True},
              base | {"status": "error", "error_class": error_class, "class": "none", "correct": False}]
    text = grade.write_live_summary(tmp_path, graded).read_text()
    assert ("| v | 50% | 50% |" if stays_wrong else "| v | 100% | 100% |") in text
    counts = {c: int(c == error_class) for c in ("local", "account", "rate_limit", "vendor")}
    assert "| v | " + " | ".join(str(counts[c]) for c in counts) + " |" in text
