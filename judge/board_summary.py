"""Board numbers from a run's results.jsonl.

Per (task, vendor): accuracy is the mean over repeats of each repeat's accuracy, sd the sample standard
deviation across repeats, ci the 95% normal interval over all graded runs, flip the share of questions whose
verdict differs between repeats. Rows whose judge call failed are left out (re-grade them with `rejudge`),
not counted wrong. An answer whose every search call failed is classed by its last failed call
(harness/live_collect.py error_class): a failure on our side (local, account, rate_limit) is left out of accuracy;
a vendor failure (5xx, timeout, reset, other 4xx) counts as wrong. Both are counted per cell in errors_by_class;
`finsearch run --resume <dir> --retry-vendor-errors` runs them again. Rows that carry age_s (live filings) also get
accuracy per vendor by filing age.
"""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from pathlib import Path

from harness.live_collect import ERROR_CLASSES, OURS, error_class

AGE_BANDS = ((0, 7200, "under 2 h"), (7200, 21600, "2 to 6 h"), (21600, None, "6 h and over"))   # seconds
Z95 = 1.959963984540054


def wilson_interval(passed: int, n: int) -> tuple[float, float]:
    """95% Wilson score interval for a binomial proportion."""
    if n == 0:
        return 0.0, 1.0
    p = passed / n
    z2 = Z95 ** 2
    denom = 1.0 + z2 / n
    centre = (p + z2 / (2 * n)) / denom
    half = Z95 * math.sqrt(p * (1.0 - p) / n + z2 / (4 * n * n)) / denom
    return round(max(0.0, centre - half), 4), round(min(1.0, centre + half), 4)


def answer_error_class(row: dict) -> str | None:
    """The class of the last failed search when every search of the answer failed; None otherwise."""
    searches = row.get("searches") or []
    if searches and all(s.get("status") != "ok" for s in searches):
        return error_class("error", searches[-1].get("error"))
    return None


def age_band(age_s: float) -> str:
    return next(label for lo, hi, label in AGE_BANDS if age_s >= lo and (hi is None or age_s < hi))


def _mean_sd(xs: list[float]) -> tuple[float, float]:
    m = sum(xs) / len(xs)
    sd = math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1)) if len(xs) > 1 else 0.0
    return m, sd


def compute_summary(rows: list[dict]) -> dict:
    acc: dict = defaultdict(lambda: defaultdict(list))
    per_q: dict = defaultdict(list)
    q_by_vendor: dict = defaultdict(lambda: defaultdict(set))
    errs: dict = defaultdict(Counter)
    judge_models: Counter[str] = Counter()
    judge_fallbacks = 0
    for r in rows:
        cls = answer_error_class(r)
        if cls:
            for task in (r["task"], "all"):
                errs[(task, r["vendor"])][cls] += 1
    graded = [r for r in rows if not r.get("judge_error") and answer_error_class(r) not in OURS]
    for r in graded:
        served = r.get("judge_served_model") or r.get("judge_model")
        if served:
            judge_models[str(served)] += 1
        if r.get("judge_model") and r.get("judge_served_model") and r["judge_served_model"] != r["judge_model"]:
            judge_fallbacks += 1
        for task in (r["task"], "all"):
            acc[(task, r["vendor"])][r.get("repeat", 0)].append(_correct(r))
            q_by_vendor[task][r["vendor"]].add(r["question_id"])
        per_q[(r["task"], r["vendor"], r["question_id"])].append(_correct(r))
    common_by_task: dict[str, set[str]] = {}
    unequal_cohorts: dict[str, dict[str, int]] = {}
    for task, vendor_qs in q_by_vendor.items():
        sets = list(vendor_qs.values())
        common_by_task[task] = set.intersection(*sets) if sets else set()
        if len({frozenset(qs) for qs in sets}) > 1:
            unequal_cohorts[task] = {v: len(qs) for v, qs in sorted(vendor_qs.items())}
    common_acc: dict = defaultdict(lambda: defaultdict(list))
    for r in graded:
        for task in (r["task"], "all"):
            if r["question_id"] in common_by_task.get(task, set()):
                common_acc[(task, r["vendor"])][r.get("repeat", 0)].append(_correct(r))
    cells = []
    for task, vendor in sorted(acc.keys() | errs.keys()):
        reps = acc.get((task, vendor), {})
        e = {c: errs[(task, vendor)][c] for c in ERROR_CLASSES}
        if not reps:   # every answer of the cell failed on our side: no accuracy
            cells.append({"task": task, "vendor": vendor, "questions": 0, "repeats": 0, "accuracy": None, "sd": None,
                          "ci": None, "ci_low": None, "ci_high": None, "common_questions": 0,
                          "common_accuracy": None, "flip": None, "n_runs": 0, "errors_by_class": e})
            continue
        per_rep = [sum(v) / len(v) for v in reps.values()]
        m, sd = _mean_sd(per_rep)
        n_runs = sum(len(v) for v in reps.values())
        passed = sum(1 for v in reps.values() for ok in v if ok)
        ci_low, ci_high = wilson_interval(passed, n_runs)
        ci = round((ci_high - ci_low) / 2, 6)
        c_reps = common_acc.get((task, vendor), {})
        common_m = _mean_sd([sum(v) / len(v) for v in c_reps.values()])[0] if c_reps else None
        qs = [v for k, v in per_q.items() if k[1] == vendor and (task == "all" or k[0] == task)]
        multi = [v for v in qs if len(v) > 1]
        flip = sum(1 for v in multi if len(set(v)) > 1) / max(1, len(multi))
        cells.append({"task": task, "vendor": vendor, "questions": max(len(v) for v in reps.values()),
                      "repeats": len(reps), "accuracy": m, "sd": sd, "ci": ci, "ci_low": ci_low, "ci_high": ci_high,
                      "common_questions": len(common_by_task.get(task, set())), "common_accuracy": common_m,
                      "flip": flip, "n_runs": n_runs, "errors_by_class": e})
    by_age: dict = defaultdict(list)
    for r in graded:
        if r.get("age_s") is not None:
            by_age[(r["vendor"], age_band(r["age_s"]))].append(_correct(r))
    order = [label for *_, label in AGE_BANDS]
    age = [{"vendor": v, "band": b, "accuracy": sum(x) / len(x), "n": len(x)}
           for (v, b), x in sorted(by_age.items(), key=lambda kv: (kv[0][0], order.index(kv[0][1])))]
    # Cost over the same answers as accuracy: failed grading and failures of ours are left out of both.
    cost: dict = defaultdict(float)
    excluded_cost: dict = defaultdict(float)
    scored = {id(r) for r in graded}
    for r in rows:
        into = cost if id(r) in scored else excluded_cost
        into[(r["vendor"], "llm")] += r.get("llm_cost_usd", 0)
        into[(r["vendor"], "judge")] += r.get("judge_cost_usd", 0)
        into[(r["vendor"], "vendor_api")] += r.get("vendor_cost_usd", 0) or 0
    return {"cells": cells, "age": age, "cost": dict(cost), "excluded_cost": dict(excluded_cost),
            "usage": usage_summary(rows), "n_rows": len(rows),
            "n_graded": len(graded), "judge_errors": sum(1 for r in rows if r.get("judge_error")),
            "judge_models": dict(sorted(judge_models.items())), "judge_fallbacks": judge_fallbacks,
            "unequal_cohorts": unequal_cohorts,
            "vendor_errors": sum(1 for r in rows if answer_error_class(r)),
            "left_out_ours": sum(1 for r in rows if answer_error_class(r) in OURS)}


def _correct(r: dict) -> bool:
    """The verdict that counts: an answer whose every search failed is wrong, whatever the judge said."""
    return bool(r["correct"]) and not answer_error_class(r)


def _pct(xs: list[float], q: float) -> float | None:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, math.ceil(q * len(xs)) - 1)] if xs else None


def usage_summary(rows: list[dict]) -> list[dict]:
    """Per vendor: answers, answers whose every search failed, searches per answer, per-call search latency of the
    attempt that returned (median, p95; successful calls only, connection setup left out), failed calls, time lost to
    retries, our connection setup, per-answer agent time and tokens. Agent time leaves out answers that failed on our
    side (left out of accuracy too)."""
    by_vendor: dict = defaultdict(list)
    for r in rows:
        by_vendor[r["vendor"]].append(r)
    out = []
    for vendor, rs in sorted(by_vendor.items()):
        calls = [c for r in rs for c in r.get("searches") or []]
        ok_ms = [c["latency_ms"] for c in calls if c.get("status") == "ok"]
        walls = [r["wall_ms"] for r in rs if r.get("wall_ms") and answer_error_class(r) not in OURS]
        out.append({
            "vendor": vendor, "answers": len(rs), "vendor_errors": sum(1 for r in rs if answer_error_class(r)),
            "searches_per_answer": len(calls) / len(rs), "search_calls": len(calls),
            "failed_calls": sum(1 for c in calls if c.get("status") != "ok"),
            "search_ms_median": _pct(ok_ms, 0.5), "search_ms_p95": _pct(ok_ms, 0.95),
            "retry_ms": sum(r.get("search_retry_ms") or 0 for r in rs),
            "connect_ms": sum(r.get("search_connect_ms") or 0 for r in rs),
            "wall_ms_median": _pct(walls, 0.5),
            **{k: sum(r.get(k) or 0 for r in rs) for k in ("input_tokens", "cached_input_tokens", "output_tokens",
                                                            "reasoning_tokens", "judge_input_tokens", "judge_output_tokens")},
        })
    return out


def usage_lines(usage: list[dict]) -> list[str]:
    def num(x: float | None, scale: float = 1) -> str:
        return "" if x is None else f"{x / scale:,.1f}" if scale != 1 else f"{x:,.0f}"

    lines = ["", "## Search calls, latency and tokens", "",
             "Search latency is per successful call, for the attempt that returned, without our connection setup "
             "(DNS, TCP, TLS; in Setup s); failed attempts and backoff are in Retry s. "
             "Agent time is model time plus, per turn, the slowest search, without rate-limit backoff, retries or "
             "connection setup. "
             "Answers whose every search failed are left out of accuracy when the failure was on our side "
             "(local, account, rate limit) and count as wrong when it was the vendor's.", "",
             ("| Vendor | Answers | Every search failed | Searches / answer | Failed calls | Search ms median | "
              "Search ms p95 | Retry s | Setup s | Agent s median | Input tok | Cached tok | Output tok | "
              "Reasoning tok | Judge in tok | Judge out tok |"),
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for u in usage:
        lines.append(f"| {u['vendor']} | {u['answers']} | {u['vendor_errors']} | {u['searches_per_answer']:.1f} | "
                     f"{u['failed_calls']} | {num(u['search_ms_median'])} | {num(u['search_ms_p95'])} | "
                     f"{u['retry_ms'] / 1000:,.1f} | {u['connect_ms'] / 1000:,.1f} | {num(u['wall_ms_median'], 1000)} | "
                     f"{u['input_tokens']:,} | "
                     f"{u['cached_input_tokens']:,} | {u['output_tokens']:,} | {u['reasoning_tokens']:,} | "
                     f"{u['judge_input_tokens']:,} | {u['judge_output_tokens']:,} |")
    return lines


def read_rows(out_dir: Path) -> list[dict]:
    path = out_dir / "results.jsonl"
    if not path.exists():
        return []
    with open(path) as fh:
        return [json.loads(line) for line in fh if line.strip()]


def write_summary(out_dir: Path) -> Path:
    s = compute_summary(read_rows(out_dir))
    lines = ["# Finance search run", "", f"Run directory: `{out_dir}`", "",
             "Accuracy is the mean over repeats; SD is across repeats; the 95% CI is the Wilson interval over all graded runs. "
             "Flip rate is the share of questions with different verdicts across repeats. Every search failed counts "
             "answers by the cause of the last failed call: local / account / rate limit (left out of accuracy) / "
             "vendor (counted wrong).", "",
             "| Task | Vendor | Questions | Repeats | Accuracy | SD | 95% CI | Flip rate | Every search failed |",
             "|---|---|---|---|---|---|---|---|---|"]
    for c in s["cells"]:
        failed = " / ".join(str(c["errors_by_class"][k]) for k in ERROR_CLASSES)
        if c["accuracy"] is None:
            lines.append(f"| {c['task']} | {c['vendor']} | 0 | 0 | - | - | - | - | {failed} |")
            continue
        lines.append(f"| {c['task']} | {c['vendor']} | {c['questions']} | {c['repeats']} | {c['accuracy']:.1%} | "
                     f"{c['sd'] * 100:.1f} pts | [{c['ci_low']:.1%}, {c['ci_high']:.1%}] | {c['flip']:.0%} | {failed} |")
    if s["unequal_cohorts"]:
        lines += ["", f"Note: unequal graded question sets across vendors: {json.dumps(s['unequal_cohorts'])}."]
    if s["judge_models"] or s["judge_fallbacks"]:
        lines += ["", f"Judge models served: {json.dumps(s['judge_models'])}; server-side fallbacks: {s['judge_fallbacks']}."]
    if s["age"]:
        lines += ["", "## Accuracy by filing age", "", "| Vendor | Filing age | Answers | Accuracy |", "|---|---|---|---|"]
        lines += [f"| {a['vendor']} | {a['band']} | {a['n']} | {a['accuracy']:.1%} |" for a in s["age"]]
    lines += ["", "## Cost (USD)", "", "| Vendor | LLM | Judge | Search API | Total |", "|---|---|---|---|---|"]
    for v in sorted({k[0] for k in s["cost"]}):
        parts = [s["cost"].get((v, k), 0.0) for k in ("llm", "judge", "vendor_api")]
        lines.append(f"| {v} | ${parts[0]:.2f} | ${parts[1]:.2f} | ${parts[2]:.2f} | ${sum(parts):.2f} |")
    if s["excluded_cost"]:
        lines += ["", "Cost is over the answers scored for accuracy. Answers left out (failed grading, failures on our "
                      f"side) cost ${sum(s['excluded_cost'].values()):.2f} more, not in the table."]
    lines += usage_lines(s["usage"])
    lines += ["", f"Runs: {s['n_rows']}; graded: {s['n_graded']}; judge errors (left out of accuracy, "
                  f"re-grade with `finsearch rejudge`): {s['judge_errors']}; answers whose every search failed: "
                  f"{s['vendor_errors']}, of which {s['left_out_ours']} on our side (left out of accuracy) and the "
                  f"rest the vendor's (counted wrong); re-run them with `--resume <dir> --retry-vendor-errors`"]
    path = out_dir / "summary.md"
    path.write_text("\n".join(lines) + "\n")
    (out_dir / "summary.json").write_text(json.dumps(
        {**s, "cost": [{"vendor": k[0], "kind": k[1], "usd": v} for k, v in s["cost"].items()],
         "excluded_cost": [{"vendor": k[0], "kind": k[1], "usd": v} for k, v in s["excluded_cost"].items()]},
        indent=1))
    return path
