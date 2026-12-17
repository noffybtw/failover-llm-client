# Live run (part two) - plan, not run yet

Ten calls through the chain [fake provider that always fails with a retryable 503 -> claude-cli
`claude-sonnet-5-5`], counted against a hard cap of ten claude-cli attempts. Nothing below has run
yet; the commands are tested as written against a fake `claude` script (tests/contract/test_live.py).

## Commands
Run from a fresh clone, with the Claude Code CLI logged in through a subscription (no
`ANTHROPIC_API_KEY` in the environment: the command refuses to start when it is set).

```bash
pip install -e .
python -m failover_llm live-run --out results/live --calls 10 --budget-calls 10 --max-cost-usd 0.25 --budget-usd 2.5 --model claude-sonnet-5-5
python -m failover_llm live-run --out results/live --calls 1 --budget-calls 10 --max-cost-usd 0.25 --budget-usd 2.5 --model claude-sonnet-5-5
grep -rEl '[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z]{2,}' results/live
```

- The first command makes the ten calls and exits 0 when all ten were answered.
- The second command is the over-the-cap check: the eleventh call is refused by the ledger before
  any claude-cli process starts, so it exits 1 and the ledger still holds ten counted attempts.
- The grep must print nothing: every stored file is written through `scrub` (e-mail addresses
  masked as `<email>`, `session_id` and `uuid` replaced by fixed placeholders).
- Never change `--out`: the ledger file `results/live/ledger.jsonl` is the cap; a new file is a new cap.

## Rules
- Cap: ten counted claude-cli attempts in all (`--budget-calls` cannot be set above ten). A retry of
  a claude-cli attempt counts too, so fewer than ten calls may be answered; that is reported, not
  hidden.
- Each attempt reserves the caller's worst case (`--max-cost-usd`) before it starts; the cost the CLI
  reports (`total_cost_usd`) replaces the reservation after the attempt.
- The fake provider is free and not counted. It fails each attempt with a 503, so the first calls pay
  its retries and backoff; after three failures its circuit opens and later calls skip it until the
  cool-down (sixty seconds) has passed.

## What is reported (results/live/summary.json)
- Added latency of the failover path: for each call, the time from the call start to the start of
  the first claude-cli attempt (`failover_latency_s`, median and maximum).
- Calls answered (`answered`, `answered_by_claude_cli`), calls refused by the budget.
- Ledger total (`ledger_total_usd`) next to the sum of the costs the CLI reported in its envelopes
  (`sum_reported_cost_usd`); `ledger_equals_reported` is true only when every counted attempt has a
  reported cost and the two sums are equal.
- Costs are the API-equivalent figures the CLI reports under a subscription, not money paid; the CLI
  adds its own system prompt, so a call costs more than a bare API call.

Files: `calls.jsonl` (one row per call), `events.jsonl` (one row per attempt), `ledger.jsonl`,
`envelopes.jsonl` (each CLI stdout, scrubbed), `summary.json`.
