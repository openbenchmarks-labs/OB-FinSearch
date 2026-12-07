"""Live lookup, step 2: read each vendor's answer out of its results, then check it against market data.

Extraction: GPT-5.6 Sol (medium effort) reads only that call's results and replies in a strict JSON schema
with the price it would report, the time the results attach to it, and the source. The value may be null,
so the model is never forced to invent a price. A call is tried 5 times (waits 3, 6, 12, 24 s); if every try fails
the row keeps {"_error": ...}, grades as no answer, and is extracted again on the next `live-grade`.

A price "matches" a level when it is within max(0.02%, $0.01) of it. Classes, checked in this order:
  extract_failed  every extraction try failed (ours): left out of accuracy, extracted again on the next live-grade
  none            no price
  close           matches the official close
  wrong_currency  a non-USD price
  last_trade      matches the last regular-session trade before the close (when the key has it)
  after_hours     inside the range of trades from the close to the send time (when the key has them)
  prior_close     matches the prior day's close
  other           anything else
Answer keys come from the sources in live_answer_keys.py, never from a search API.
Accuracy is the share of answers in class close. A call that failed on our side (error class local, account or
rate_limit, harness/live_collect.py) is left out of accuracy and counted by class, as is a failed extraction; a
vendor failure counts as wrong.
"""

from __future__ import annotations

import json
import statistics
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path

from harness import config
from harness.live_collect import ERROR_CLASSES, OURS
from harness.model_client import agent_client

from .live_answer_keys import CloseSource, KeyNotAvailable

EXTRACT_MODEL = "gpt-5.6-sol"
EXTRACT_EFFORT = "medium"
EXTRACT_PROMPT = (Path(__file__).parent / "live_extract_equity_prompt.txt").read_text().rstrip("\n")


def _nullable(kind: str, description: str) -> dict:
    return {"type": [kind, "null"], "description": description}


def _schema(types: list[str]) -> dict:
    props = {
        "price": _nullable("number", "the price in the currency below"),
        "stated_time": _nullable("string", "the date/time the results attach to that value, verbatim"),
        "source_url": _nullable("string", "url of the result the value came from"),
        "price_type": {"type": "string", "enum": types},
        "note": _nullable("string", "one short sentence: why this value, or why none"),
        "currency": {"type": ["string", "null"], "description": "e.g. USD, USDT, EUR"},
    }
    return {"type": "object", "additionalProperties": False, "required": list(props), "properties": props}


SCHEMA = _schema(["close", "last_trade", "after_hours", "live", "previous_close", "other", "unclear"])


def results_text(hits: list[dict], limit: int = 60000) -> str:
    text = "\n\n".join(f"[{i + 1}] {h.get('title', '')}\nURL: {h.get('url', '')}\n{h.get('snippet', '')}"
                       for i, h in enumerate(hits)) or "(no results)"
    return text[:limit]


def extract(llm, r: dict, cfg: dict, tries: int = 5) -> dict:
    prompt = EXTRACT_PROMPT.format(query=r["query"], name=r["name"], ticker=r["ticker"], when=cfg["when_day"],
                                   results=results_text(r["hits"]))
    error = ""
    for attempt in range(tries):
        try:
            resp = llm.responses.create(
                model=EXTRACT_MODEL, reasoning={"effort": EXTRACT_EFFORT}, store=False, max_output_tokens=4000,
                text={"format": {"type": "json_schema", "name": "equity_price", "schema": SCHEMA,
                                 "strict": True}},
                input=[{"role": "user", "content": prompt}])
            out = json.loads(resp.output_text)
            u = getattr(resp, "usage", None)
            out["_usage"] = {"input": getattr(u, "input_tokens", None), "output": getattr(u, "output_tokens", None),
                             "cached_input": getattr(getattr(u, "input_tokens_details", None), "cached_tokens", None)}
            return out
        except Exception as exc:  # noqa: BLE001 - network errors, truncated output
            error = f"{type(exc).__name__}: {exc}"[:300]
            if attempt < tries - 1:
                time.sleep(3 * 2 ** attempt)
    print(f"extraction failed after {tries} tries: {error}", flush=True)
    return {"_error": error}


def extract_cost(ex: dict) -> float:
    """What the extraction call cost (see PRICES in harness/config.py)."""
    u = ex.get("_usage") or {}
    return round(config.llm_cost(EXTRACT_MODEL, u.get("input") or 0, u.get("cached_input") or 0,
                                 u.get("output") or 0), 6)


def _price(ex: dict) -> float | None:
    try:
        return float(ex["price"]) if ex.get("price") is not None else None
    except (TypeError, ValueError):
        return None


def near(p: float | None, x: float | None) -> bool:
    return p is not None and x is not None and abs(p - x) <= max(x * 0.0002, 0.01)


def _epoch(t) -> float:
    return t if isinstance(t, (int, float)) else datetime.fromisoformat(str(t).replace("Z", "+00:00")).timestamp()


def grade_equity(rows: list[dict], cfg: dict, source: CloseSource) -> list[dict]:
    day = date.fromisoformat(cfg["trade_date"])
    keys = source.closes(sorted({r["ticker"] for r in rows}), day)
    out = []
    for r in rows:
        g, ex = keys[r["ticker"]], r.get("extracted") or {}
        p = _price(ex)
        cur = (ex.get("currency") or "USD").upper()
        last_lo, last_hi = g.get("last_trade_low"), g.get("last_trade_high")
        ah = [(lo, hi) for ts, lo, hi in g.get("after_hours") or [] if _epoch(ts) <= r["t_sent"]]
        if ex.get("_error"):                 # our extraction failed: left out of accuracy, extracted again next time
            cls = "extract_failed"
        elif p is None:
            cls = "none"
        elif near(p, g["close"]):
            cls = "close"
        elif cur not in {"USD", "US$", "$"}:
            cls = "wrong_currency"
        elif last_lo is not None and (near(p, last_lo) or near(p, last_hi) or last_lo <= p <= last_hi):
            cls = "last_trade"
        elif ah and min(lo for lo, _ in ah) - 0.01 <= p <= max(hi for _, hi in ah) + 0.01:
            cls = "after_hours"
        elif near(p, g["prior_close"]):
            cls = "prior_close"
        else:
            cls = "other"
        out.append({"price": p, "currency": cur, "close": g["close"], "prior_close": g["prior_close"],
                    "last_trade": [last_lo, last_hi], "class": cls, "correct": cls == "close",
                    "key_available": g["close"] is not None})
    return out


def grade(run_dir: Path, close_source: CloseSource | None = None) -> Path:
    cfg = json.loads((run_dir / "config.json").read_text())
    rows = [json.loads(line) for line in open(run_dir / "raw.jsonl") if line.strip()]
    rows = [r for r in rows if r.get("asset", "equity") == "equity"]
    if not rows:
        raise SystemExit(f"no stock rows in {run_dir}")
    llm = agent_client()
    todo = [r for r in rows if "extracted" not in r or (r["extracted"] or {}).get("_error")]   # failed ones again
    print(f"extracting {len(todo)} answers with {EXTRACT_MODEL} ...", flush=True)
    with ThreadPoolExecutor(32) as pool:
        for r, ex in zip(todo, pool.map(lambda r: extract(llm, r, cfg) if r["status"] == "ok" else {}, todo)):
            r["extracted"] = ex
    _save_extractions(run_dir, rows)

    print(f"answer key for {len(rows)} answers ...", flush=True)
    try:
        if close_source is None:
            raise KeyNotAvailable("no answer key given (--closes)")
        res = grade_equity(rows, cfg, close_source)
    except KeyNotAvailable as exc:
        raise SystemExit(f"not graded: {exc}") from None
    close_ts = datetime.fromisoformat(cfg["close"]).timestamp()
    graded: list[dict] = []
    for r, g in zip(rows, res):
        ex = r.get("extracted") or {}
        graded.append({k: r.get(k) for k in ("id", "asset", "ticker", "name", "offset_s", "vendor", "query",
                                             "t_sent", "latency_ms", "status", "error_class")}
                      | {"sent_after_close_s": round(r["t_sent"] - close_ts, 2),
                         "stated_time": ex.get("stated_time"), "price_type": ex.get("price_type"),
                         "source_url": ex.get("source_url"), "vendor_cost_usd": r.get("vendor_cost_usd") or 0.0,
                         "extract_cost_usd": extract_cost(ex)} | g)
    (run_dir / "graded.jsonl").write_text("".join(json.dumps(g, default=str) + "\n" for g in graded))
    path = write_live_summary(run_dir, graded)
    print(path.read_text())
    return path


def _save_extractions(run_dir: Path, rows: list[dict]) -> None:
    """Keep extractions next to the raw hits, so re-grading doesn't pay for them again."""
    by_key = {(r["id"], r["vendor"], r["offset_s"]): r for r in rows}
    all_rows = [json.loads(line) for line in open(run_dir / "raw.jsonl") if line.strip()]
    merged = [by_key.get((r["id"], r["vendor"], r["offset_s"]), r) for r in all_rows]
    tmp = run_dir / "raw.jsonl.tmp"
    tmp.write_text("".join(json.dumps(r, default=str) + "\n" for r in merged))
    tmp.replace(run_dir / "raw.jsonl")


def write_live_summary(run_dir: Path, graded: list[dict]) -> Path:
    lines = [f"# Live lookup run {run_dir.name}", ""]
    keyed = [x for x in graded if x["key_available"]]
    # our failures (calls and extractions) are left out, counted below
    g = [x for x in keyed if x.get("error_class") not in OURS and x["class"] != "extract_failed"]
    if keyed:
        offsets = sorted({x["offset_s"] for x in g})
        vendors = sorted({x["vendor"] for x in g})
        cell = defaultdict(list)
        for x in g:
            cell[(x["vendor"], x["offset_s"])].append(x["correct"])
            cell[(x["vendor"], "all")].append(x["correct"])
        lines += ["## Stocks: official close", "", "Share of answers in class `close`, by delay after the close.", "",
                  "| Vendor | " + " | ".join(f"+{o}s" for o in offsets) + " | All |",
                  "|---|" + "---|" * (len(offsets) + 1)]
        for v in vendors:
            vals = [cell[(v, o)] for o in offsets] + [cell[(v, "all")]]
            lines.append(f"| {v} | " + " | ".join(f"{sum(c) / len(c):.0%}" if c else "-" for c in vals) + " |")
        classes = Counter((x["vendor"], x["class"]) for x in g)
        names = sorted({c for _, c in classes})
        lines += ["", "Answer classes (all delays)", "", "| Vendor | " + " | ".join(names) + " |",
                  "|---|" + "---|" * len(names)]
        for v in vendors:
            lines.append(f"| {v} | " + " | ".join(str(classes.get((v, c), 0)) for c in names) + " |")
        lat = {v: statistics.median([x["latency_ms"] for x in g if x["vendor"] == v]) for v in vendors}
        lines += ["", "Median latency (ms): " + ", ".join(f"{v} {lat[v]:.0f}" for v in vendors), ""]
        failed = Counter(x["vendor"] for x in keyed if x["class"] == "extract_failed")
        if failed:
            lines += ["Extraction failed (ours, left out above; run live-grade again to retry): "
                      + ", ".join(f"{v} {n}" for v, n in sorted(failed.items())), ""]
        errs = Counter((x["vendor"], x["error_class"]) for x in keyed if x.get("error_class"))
        if errs:
            names = ERROR_CLASSES
            lines += [("Failed calls by cause: local, account and rate_limit are ours and left out above; vendor "
                       "counts as wrong."), "", "| Vendor | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
            for v in sorted({v for v, _ in errs}):
                lines.append(f"| {v} | " + " | ".join(str(errs.get((v, c), 0)) for c in names) + " |")
            lines.append("")
    missing = sorted({x["ticker"] for x in graded if not x["key_available"]})
    if missing:
        lines += [f"No answer key for {', '.join(missing)} (left out above).", ""]
    cost: dict = defaultdict(lambda: [0.0, 0.0])
    for x in graded:
        cost[x["vendor"]][0] += x.get("extract_cost_usd") or 0.0
        cost[x["vendor"]][1] += x.get("vendor_cost_usd") or 0.0
    lines += ["## Cost (USD)", "", f"Extraction is {EXTRACT_MODEL} priced as the reference model; search API is the "
              "vendor's per-call price.", "", "| Vendor | Extraction | Search API | Total |", "|---|---|---|---|"]
    for v in sorted(cost):
        e, s = cost[v]
        lines.append(f"| {v} | ${e:.2f} | ${s:.2f} | ${e + s:.2f} |")
    lines.append("")
    path = run_dir / "summary.md"
    path.write_text("\n".join(lines))
    return path
