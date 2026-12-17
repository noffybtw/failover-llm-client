# Live run (part two) - run on 2026-12-17

Ten calls through the chain [fake provider that always fails with a retryable 503 -> claude-cli
`claude-sonnet-5-5`], counted against a hard cap of ten claude-cli attempts. It ran once, on 2026-12-17 (see "What happened" at the end);
the commands are also tested as written against a fake `claude` script (tests/contract/test_live.py).

## Commands
Run from a fresh clone, with the Claude Code CLI logged in through a subscription. The command
refuses to start when any of `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_BASE_URL`,
`CLAUDE_CODE_USE_BEDROCK` or `CLAUDE_CODE_USE_VERTEX` is set (paid or third-party auth).

```bash
pip install -e .
python -m failover_llm live-run --out results/live --calls 10 --budget-calls 10 --max-cost-usd 0.25 --budget-usd 2.5 --model claude-sonnet-5-5
python -m failover_llm live-run --out results/live --calls 1 --budget-calls 10 --max-cost-usd 0.25 --budget-usd 2.5 --model claude-sonnet-5-5
grep -rEl '[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z]{2,}' results/live
```

- The first command makes the ten calls and exits 0 when all ten were answered. It stops after the
  first call that was not answered (exit 1; the rows written so far are kept).
- Run the second command only when the first exited 0. It is the over-the-cap check: the eleventh
  call is refused by the ledger before any claude-cli process starts, so it exits 1 and the ledger
  still holds ten counted attempts.
- The grep must print nothing: `calls.jsonl`, `events.jsonl`, `envelopes.jsonl` and `summary.json`
  are written through `scrub` (e-mail addresses masked as `<email>`, the values of the keys
  `session_id` and `uuid` replaced by fixed placeholders; an id inside free text is not masked).
  `ledger.jsonl` is written without it and holds no provider text (ids, provider names, costs, times).
- Never change `--out`: the ledger file `results/live/ledger.jsonl` is the cap; a new file is a new cap.

## Rules
- Cap: ten counted claude-cli attempts in all (`--budget-calls` cannot be set above ten). A retry of
  a claude-cli attempt counts too, so fewer than ten calls may be answered; that is reported, not
  hidden. One counted attempt is one `claude` process, including any API retries the CLI makes
  inside it. A `claude` binary that cannot start counts as an attempt and is booked at zero.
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

## What happened
Run on 2026-12-17 from 20:05:20 UTC, on the code of commit 2a54b8f, in a fresh `git clone --no-local` of it, with
Claude Code CLI 2.1.318 logged in through a subscription (none of the five paid-auth variables was set). The two
commands above ran as written; their output is results/live/run-log.txt, the numbers are rows R5 to R12 of
docs/RESULTS.md (copied from results/live/summary.json).
- First command: exit 0. 10/10 calls answered (R5), all by claude-cli (10/10, R6); the fake provider
  answered none. 10/10 counted claude-cli attempts (R7): every call started the CLI exactly once, so no
  attempt was a retry.
- Second command: exit 1, as expected. The ledger refused the eleventh call (1 refused by the budget, R8)
  and no claude process started; the ledger still held 10 counted attempts.
- Cost: the ledger total, 0.025711 USD (R10), equals the sum of the costs the CLI reported in its
  10 envelopes (R9: yes). It is the API-equivalent figure, not money paid.
- Failover path: the first call made 3 attempts and the second 2 (retry wait and failover on the
  fake's 503); from then on the fake's circuit was open, so 8 later attempts on the fake were skipped
  (`circuit_open` in events.jsonl) and each call made 1 attempt. Failover latency, call start to the first
  claude-cli attempt: median 0.004887 s (R11), maximum 0.436777 s (R12), the first call, which paid the
  retry wait. The median mostly measures a skipped provider, not a 503 on every call.
- The e-mail grep printed nothing and exited 1 (none found).
- Not seen live: a 429, a 5xx or a timeout from a real provider, a real SDK client, a second process on the
  ledger, a retry of a claude-cli attempt. Those stay tested with fakes only. One run, ten calls, no spread.
