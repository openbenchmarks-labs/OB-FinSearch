# tests

Offline tests for the judge. Run them all from the repo root with `.venv/bin/pytest`.

- `test_answer_judge.py` — Reading the judge's verdict out of its reply, even when other braces come first; the judge model, the trap line, and Bedrock model ids.
- `test_board_summary.py` — Board math: accuracy across repeats, answers that change between repeats, failed judge calls, filing age bands, and answers whose every search failed (left out when the failure was ours, wrong when it was the tool's, in every task), and cost and agent time over the scored answers only.
- `test_live_grade.py` — Live lookup grading for stocks and coins, the answer key readers, and the cost table.
