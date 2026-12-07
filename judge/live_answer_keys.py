"""Live lookup answer keys. The grader reads them from a source; it never asks a search API.

One row per (date, ticker): the official close (the primary listing exchange's closing auction) and the prior close.
    {"date": "2026-10-07", "ticker": "EQT", "close": 52.31, "prior_close": 52.47}
Optional fields let the grader tell two kinds of wrong answer apart (classes last_trade and after_hours in
live_grade.py); without them those answers grade as other:
    "last_trade_low", "last_trade_high"   the price range of the last second with regular-session exchange trades
                                          before the close
    "after_hours"                         [[time, low, high], ...]: exchange trades after the close, per second
                                          (time as ISO 8601 or epoch seconds)

Sources that ship here:
    file    a JSONL file, a folder holding live-closes.jsonl, or hf:<owner>/<name>[@rev]
    mock    fixed prices, for tests and dry runs ("mock" or "mock:<close>,<prior>")
Anything else plugs in with --close-source module:ClassName; the class takes the --closes string and implements
CloseSource below.
"""

from __future__ import annotations

import importlib
import json
from datetime import date
from pathlib import Path
from typing import Protocol

CLOSES_FILE = "live-closes.jsonl"
OPTIONAL = ("last_trade_low", "last_trade_high", "after_hours")


class KeyNotAvailable(RuntimeError):
    """The source has nothing for that day yet."""


class CloseSource(Protocol):
    def closes(self, tickers: list[str], day: date) -> dict[str, dict]:
        """{ticker: {"close": float | None, "prior_close": float | None, and any OPTIONAL fields}};
        raise KeyNotAvailable if none."""
        ...


def _rows(spec: str, filename: str) -> list[dict]:
    if spec.startswith("hf:"):
        from huggingface_hub import hf_hub_download

        repo, _, rev = spec[3:].partition("@")
        path = Path(hf_hub_download(repo_id=repo, filename=filename, repo_type="dataset", revision=rev or None))
    else:
        path = Path(spec)
        if path.is_dir():
            path = path / filename
    if not path.exists():
        raise FileNotFoundError(f"answer-key file not found: {path}")
    with open(path) as fh:
        return [json.loads(line) for line in fh if line.strip()]


class FileCloseSource:
    def __init__(self, spec: str):
        self.rows = {(r["date"], r["ticker"]): r for r in _rows(spec, CLOSES_FILE)}

    def closes(self, tickers, day):
        d = day.isoformat()
        out = {}
        for t in tickers:
            row = self.rows.get((d, t), {})
            out[t] = {"close": row.get("close"), "prior_close": row.get("prior_close")} | {
                k: row[k] for k in OPTIONAL if row.get(k) is not None}
        if all(v["close"] is None for v in out.values()):
            raise KeyNotAvailable(f"no closes for {d} in the answer key yet")
        return out


class MockCloseSource:
    """Every ticker closes at <close> (default 100) with prior close <prior> (default 99)."""

    def __init__(self, spec: str = ""):
        parts = [float(x) for x in spec.split(",") if x.strip()] if spec else []
        self.close, self.prior = (parts + [100.0, 99.0][len(parts):])[:2]

    def closes(self, tickers, day):
        return {t: {"close": self.close, "prior_close": self.prior} for t in tickers}


def close_source(spec: str, class_path: str = "") -> CloseSource | None:
    if class_path:
        module, _, name = class_path.partition(":")
        return getattr(importlib.import_module(module), name)(spec)
    if spec == "mock" or spec.startswith("mock:"):
        return MockCloseSource(spec[5:])
    if not spec:
        return None
    return FileCloseSource(spec)
