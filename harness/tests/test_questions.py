import json

import pytest

from harness.questions import load_live_filings, load_live_items, load_questions


def _write(path, rows):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


def test_folder_maps_files_to_search_classes(tmp_path):
    _write(tmp_path / "historical-lookup.jsonl", [{"id": "h1", "question": "Q?", "answer": "A", "tolerance": "exact"}])
    _write(tmp_path / "multi-hop-lookup.jsonl", [{"id": "m1", "question": "Q2?", "answer": "B", "tolerance": ""}])
    qs = {q["id"]: q for q in load_questions(str(tmp_path))}
    assert qs["h1"]["search"] == "single" and qs["h1"]["task"] == "historical-lookup"
    assert qs["m1"]["search"] == "multi" and qs["m1"]["task"] == "multi-hop-lookup"
    assert [q["id"] for q in load_questions(str(tmp_path), ("multi-hop-lookup",))] == ["m1"]


def test_single_file_needs_a_class(tmp_path):
    f = tmp_path / "x.jsonl"
    _write(f, [{"id": "a", "question": "Q", "answer": "A", "search": "multi"}])
    assert load_questions(str(f))[0]["task"] == "multi-hop-lookup"
    _write(f, [{"id": "a", "question": "Q", "answer": "A"}])
    with pytest.raises(ValueError):
        load_questions(str(f))


def test_single_file_reads_lookup(tmp_path):
    f = tmp_path / "x.jsonl"
    _write(f, [{"id": "a", "question": "Q", "answer": "A", "lookup": "multi_hop", "search": "single"},
               {"id": "b", "question": "Q", "answer": "A", "lookup": "historical"}])
    qs = {q["id"]: q for q in load_questions(str(f))}
    assert qs["a"]["search"] == "multi" and qs["a"]["task"] == "multi-hop-lookup"
    assert qs["b"]["search"] == "single"


def test_duplicate_ids_rejected(tmp_path):
    f = tmp_path / "x.jsonl"
    _write(f, [{"id": "a", "question": "Q", "answer": "A", "search": "single"}] * 2)
    with pytest.raises(ValueError):
        load_questions(str(f))


def test_live_items_reject_unknown_assets(tmp_path):
    f = tmp_path / "live-lookup.jsonl"
    _write(f, [{"id": "x", "asset": "fx", "name": "EUR", "ticker": "EUR", "query_template": "q"}])
    with pytest.raises(ValueError):
        load_live_items(str(tmp_path))


def test_live_items_need_a_query_template(tmp_path):
    f = tmp_path / "live-lookup.jsonl"
    _write(f, [{"id": "x", "asset": "equity", "name": "EQT", "ticker": "EQT"}])
    with pytest.raises(ValueError, match="query_template"):
        load_live_items(str(tmp_path))
    _write(f, [{"id": "x", "asset": "equity", "name": "EQT", "ticker": "EQT", "query_template": "{{date}}"}])
    assert load_live_items(str(tmp_path))[0]["ticker"] == "EQT"


def test_live_filings_need_a_filing_time(tmp_path):
    f = tmp_path / "live-filings.jsonl"
    row = {"id": "f1", "question": "Q", "answer": "A", "filed_at": "2026-11-17T21:00:00Z"}
    _write(f, [row])
    assert load_live_filings(str(tmp_path))[0]["tolerance"] == ""
    _write(f, [{**row, "filed_at": ""}])
    with pytest.raises(ValueError, match="filed_at"):
        load_live_filings(str(f))
    _write(f, [{**row, "filed_at": "2026-11-17T21:00:00"}])
    with pytest.raises(ValueError, match="time zone"):
        load_live_filings(str(f))
    _write(f, [{**row, "filed_at": "yesterday"}])
    with pytest.raises(ValueError, match="ISO 8601"):
        load_live_filings(str(f))
