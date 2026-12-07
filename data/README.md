# data

No question files are committed to this folder.

## Public vs. held-out evaluation sets

- **Public split:** Hosted on Hugging Face at [`openbenchmarks/OB-FinSearch`](https://huggingface.co/datasets/openbenchmarks/OB-FinSearch). `finsearch run` downloads it automatically; pass `--data <path>` to use a local folder or single `.jsonl` file instead.
- **Held-out split (private):** Evaluation sets used for published boards stay private so tools cannot train on them.

## Files and schema

| File | Description | Fields |
|---|---|---|
| `historical-lookup.jsonl` | A figure from one company or series: a filing, often read with its earnings call. 2 searches. | `id`, `question`, `answer`, `tolerance` |
| `multi-hop-lookup.jsonl` | Figures pulled from several companies, quarters or releases into a ranking, trend or comparison. 6 searches. | `id`, `question`, `answer`, `tolerance` |
| `live-lookup-stocks.jsonl` | Stocks queried right after a market moment. | `id`, `asset` (`equity`), `name`, `ticker`, `query_template` |
| `live-lookup-filings.jsonl` | Questions about company filings published the same day. | `id`, `question`, `answer`, `tolerance`, `filed_at` (ISO 8601 with time zone) |

The harness reads the earlier names, `live-lookup.jsonl` and `live-filings.jsonl`, when a dataset does not have the files above.

A single `.jsonl` file passed with `--data` sets each row's task with `lookup` (`historical` or `multi_hop`). An `answer` may end with `Also accept: ...` (other correct answers) and `Wrong: ...` (likely wrong answers); the judge reads both.

Live lookup runs are graded against an answer key passed via `--closes`:

- `live-closes.jsonl` — One line per date and stock: official close and prior close. Optional fields `last_trade_low`, `last_trade_high` and `after_hours` let the grader tell a last-trade or after-hours answer apart from other wrong answers (see `judge/live_answer_keys.py`).
