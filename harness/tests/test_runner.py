import json

from harness.runner import done_runs


def write(path, rows):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


def failed(qid, error):
    return {"question_id": qid, "vendor": "x", "repeat": 0, "correct": False, "vendor_error": True,
            "searches": [{"status": "error", "error": error}]}


def test_resume_retries_only_answers_that_failed_on_our_side(tmp_path):
    rows = [{"question_id": "a", "vendor": "x", "repeat": 0, "correct": True,
             "searches": [{"status": "ok", "error": None}]},
            failed("b", "HTTP 503 upstream unavailable"),       # the vendor's miss: kept
            failed("c", "NewConnectionError: refused"),         # our network: run again
            failed("d", "HTTP 429 slow down")]                  # our rate limit: run again
    write(tmp_path / "results.jsonl", rows)
    assert done_runs(tmp_path) == {("a", "x", 0), ("b", "x", 0), ("c", "x", 0), ("d", "x", 0)}
    assert done_runs(tmp_path, retry_vendor_errors=True) == {("a", "x", 0), ("b", "x", 0)}
    kept = [json.loads(line) for line in open(tmp_path / "results.jsonl")]
    assert [r["question_id"] for r in kept] == ["a", "b"]               # the two our-side rows are gone from the file
    backups = list(tmp_path.glob("results.before_vendor_retry_*.jsonl"))
    assert len(backups) == 1 and len(backups[0].read_text().splitlines()) == 4


def test_resume_judges_an_answer_by_its_last_failed_search(tmp_path):
    def two_searches(qid, errors):
        return {"question_id": qid, "vendor": "x", "repeat": 0, "correct": False, "vendor_error": True,
                "searches": [{"status": "error", "error": e} for e in errors]}
    write(tmp_path / "results.jsonl", [two_searches("a", ["HTTP 503 upstream", "HTTP 429 slow down"]),
                                       two_searches("b", ["HTTP 429 slow down", "HTTP 503 upstream"])])
    assert done_runs(tmp_path, retry_vendor_errors=True) == {("b", "x", 0)}
