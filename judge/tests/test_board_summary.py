import math

import pytest

from judge.board_summary import compute_summary


def row(q, v, rep, ok, task="historical-lookup", **kw):
    return {"question_id": q, "vendor": v, "repeat": rep, "correct": ok, "task": task, **kw}


def test_mean_sd_flip_and_judge_errors():
    rows = [row("a", "x", 0, True), row("b", "x", 0, False),
            row("a", "x", 1, True), row("b", "x", 1, True),
            row("a", "x", 2, True), row("b", "x", 2, True, judge_error="parse")]
    s = compute_summary(rows)
    cell = next(c for c in s["cells"] if c["task"] == "historical-lookup")
    per_rep = [0.5, 1.0, 1.0]
    m = sum(per_rep) / 3
    sd = math.sqrt(sum((x - m) ** 2 for x in per_rep) / 2)
    assert math.isclose(cell["accuracy"], m) and math.isclose(cell["sd"], sd)
    assert cell["flip"] == 0.5                     # b flips (False, True); a doesn't
    assert s["judge_errors"] == 1 and s["n_graded"] == 5


def test_all_row_pools_tasks():
    rows = [row("a", "x", 0, True), row("m", "x", 0, False, task="multi-hop-lookup")]
    cells = {c["task"]: c for c in compute_summary(rows)["cells"]}
    assert cells["all"]["accuracy"] == 0.5 and cells["all"]["questions"] == 2


def test_filing_age_bands():
    rows = [row("a", "x", 0, True, task="live-filings", age_s=600),
            row("b", "x", 0, False, task="live-filings", age_s=9000),
            row("c", "x", 0, True, task="live-filings", age_s=9000),
            row("d", "x", 0, True, task="live-filings", age_s=40000, judge_error="parse")]
    age = {a["band"]: a for a in compute_summary(rows)["age"]}
    assert age["under 2 h"]["accuracy"] == 1.0 and age["2 to 6 h"]["accuracy"] == 0.5
    assert "6 h and over" not in age                # judge errors are left out
    assert compute_summary([row("a", "x", 0, True)])["age"] == []


def test_answers_whose_every_search_failed_count_as_wrong():
    failed = [{"status": "error", "latency_ms": 900}]
    rows = [row("a", "x", 0, True, searches=[{"status": "ok", "latency_ms": 100}], wall_ms=2000, input_tokens=10),
            row("b", "x", 0, True, searches=failed, vendor_error=True, wall_ms=3000, input_tokens=5)]
    s = compute_summary(rows)
    cell = next(c for c in s["cells"] if c["task"] == "historical-lookup")
    assert cell["accuracy"] == 0.5 and s["vendor_errors"] == 1 and s["n_graded"] == 2   # wrong even if judged correct
    u = s["usage"][0]
    assert u["vendor_errors"] == 1 and u["failed_calls"] == 1 and u["search_ms_median"] == 100
    assert u["input_tokens"] == 15 and u["wall_ms_median"] == 2000


# (error of the last failed search, its class, whether the answer stays in accuracy as wrong)
POOL = "HTTPSConnectionPool(host='api.example.com', port=443)"
FAILURES = [((f"ConnectionError: {POOL}: Max retries exceeded (Caused by NewConnectionError('Failed to establish "
              "a new connection'))"), "local", False),
            ((f"ConnectionError: {POOL}: Max retries exceeded (Caused by NameResolutionError(\"Failed to resolve "
              "'api.example.com'\"))"), "local", False),
            ("HTTP 429: {'error': {'code': 'insufficient_quota'}}", "account", False),
            ("gaierror: [Errno 8] getaddrinfo failed", "local", False),
            (f"SSLError: {POOL}: Max retries exceeded (Caused by SSLError('certificate verify failed'))", "local", False),
            ("OSError: [Errno 24] Too many open files", "local", False),
            ("HTTP 401: invalid api key", "account", False),
            ("HTTP 402: out of credits", "account", False),
            ("HTTP 433: add credits to continue", "account", False),
            ("HTTP 429: too many requests", "rate_limit", False),
            ("HTTP 503: service unavailable", "vendor", True),
            ("HTTP 502: {'error': 'upstream ConnectionError'}", "vendor", True),
            ("ConnectionError: ('Connection aborted.', RemoteDisconnected('Remote end closed connection'))", "vendor", True),
            ("ConnectionError: ('Connection aborted.', ConnectionResetError(54, 'Connection reset by peer'))", "vendor", True),
            (f"ReadTimeout: {POOL}: Read timed out. (read timeout=60)", "vendor", True)]


@pytest.mark.parametrize("task", ["historical-lookup", "multi-hop-lookup", "live-filings"])
@pytest.mark.parametrize("error, cls, counted_wrong", FAILURES)
def test_every_search_failed_is_left_out_when_ours_and_wrong_when_the_vendors(task, error, cls, counted_wrong):
    ok = [{"status": "ok", "latency_ms": 100}]
    failed = [{"status": "error", "error": "HTTP 500: first try"}, {"status": "error", "error": error}]
    rows = [row("a", "x", 0, True, task=task, searches=ok, age_s=600),
            row("b", "x", 0, True, task=task, searches=failed, vendor_error=True, age_s=600)]
    s = compute_summary(rows)
    cell = next(c for c in s["cells"] if c["task"] == task)
    assert cell["accuracy"] == (0.5 if counted_wrong else 1.0)
    assert cell["errors_by_class"] == {k: int(k == cls) for k in ("local", "account", "rate_limit", "vendor")}
    assert s["n_graded"] == (2 if counted_wrong else 1)


def test_wilson_ci_does_not_collapse_at_perfect_or_zero_accuracy():
    rows = [row("a", "x", 0, True), row("b", "x", 0, True), row("c", "x", 0, True)]
    cell = next(c for c in compute_summary(rows)["cells"] if c["task"] == "historical-lookup")
    assert cell["accuracy"] == 1.0
    assert cell["ci_high"] == 1.0
    assert cell["ci_low"] < 0.5
    assert cell["ci"] > 0.0


def test_judge_fallback_tracking_and_unequal_cohort_reporting():
    rows = [
        row("q1", "a", 0, True, judge_model="claude-opus-5-5", judge_served_model="claude-opus-5-5"),
        row("q2", "a", 0, False, judge_model="claude-opus-5-5", judge_served_model="claude-sonnet-5-5"),
        row("q1", "b", 0, True, judge_model="claude-opus-5-5", judge_served_model="claude-opus-5-5"),
    ]
    s = compute_summary(rows)
    assert s["judge_models"] == {"claude-opus-5-5": 2, "claude-sonnet-5-5": 1}
    assert s["judge_fallbacks"] == 1
    assert s["unequal_cohorts"] == {"historical-lookup": {"a": 2, "b": 1}, "all": {"a": 2, "b": 1}}
    by_vendor = {c["vendor"]: c for c in s["cells"] if c["task"] == "historical-lookup"}
    assert by_vendor["a"]["accuracy"] == 0.5
    assert by_vendor["a"]["common_questions"] == 1
    assert by_vendor["a"]["common_accuracy"] == 1.0
    assert by_vendor["b"]["common_accuracy"] == 1.0
