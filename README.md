# failover-llm-client - one call interface over several LLM providers with retries, failover and a hard spending limit

![demo](docs/demo.svg)

## What it does
An app that calls an LLM has to survive rate limits, outages and broken replies without paying twice
for the same mistake. This library takes a prompt and an ordered list of providers. It retries only
errors that can pass on a retry, moves to the next provider on the rest, and never sends a request
that a provider rejected as invalid to another one. Before every paid attempt it checks a shared
ledger, so a call that could pass the spending limit is refused before it starts: the call cap is
hard, the cost limit is hard while each attempt's estimate is an upper bound on its real cost. Every
attempt is logged as one JSON line.

## Architecture
```mermaid
flowchart LR
  C[call] --> B[budget check: calls and cost ledger, file lock]
  B --> P1[provider 1]
  P1 -->|429 / 5xx / timeout| RT[retry: backoff + jitter, Retry-After]
  RT --> P1
  P1 -->|still failing or auth error| CB[circuit open, cool-down]
  CB --> P2[provider 2] --> P3[provider n]
  P1 -->|400 invalid request| STOP[raise, no failover]
  P1 & P2 & P3 --> LOG[attempt log JSONL] --> B2[ledger update]
```
`client.py` runs the loop; `classify.py` turns every failure into retry, failover or stop (one
table, [docs/DECISIONS.md](docs/DECISIONS.md)); `backoff.py` plans the wait (Retry-After first, else
full jitter, never past the call's deadline); `breaker.py` skips a provider that keeps failing until a
cool-down has passed; `budget.py` reserves the worst case in a ledger file under `flock` before each
metered attempt and books the actual cost after it; `events.py` writes the attempt log; `clock.py`
makes all time injectable. No LLM decides anything here: the LLM is only what the providers call
(`providers/claude_cli.py`, and adapters for injected Anthropic and OpenAI SDK clients).

## Key decisions
| Decision | Options considered | Why this one | Trade-off |
|---|---|---|---|
| Invalid request (`400`, `422`) stops the call | fail over on every error | the next provider would reject and bill the same request again | a provider that is wrong about "invalid" is not routed around |
| An HTTP `200` whose body does not parse gets one retry, then failover | return what arrived; retry until the deadline | a cut-off answer is never handed to the caller, and a provider that keeps sending broken bodies is left quickly | one extra attempt per broken reply |
| Reserve the worst case before each paid attempt, book the actual cost after | check the total after the call; count calls only | the call cap holds even while calls run, the cost limit too while the estimate is an upper bound, and a crashed process leaves its reservation counted | the caller must give a real upper bound per attempt; a looser one refuses calls early |
| One ledger file with `flock` across processes | an in-process counter; a database | several workers on one host share one limit with the standard library only | one host only; a busy lock refuses the attempt after a bounded wait |
| Retry-After wins over the jitter but never crosses the deadline | always honour it; ignore it | the provider knows when it can take the request; a wait past the deadline would only delay the failover | a long Retry-After sends the call to the next provider at once |
| SDK adapters take an injected client and read documented error attributes | depend on the SDKs; mock HTTP under them | the core stays standard-library only and both SDKs fit one classifier | the adapters were tested with fakes shaped after the SDK source, not against the live APIs |
| SDK clients must have their own retries off | let both layers retry | retries inside the SDK would be billed without a reservation | the caller has to build the client with `max_retries=0` |

## How quality is checked
- Tests: unit (classification table, backoff, breaker, budget, client loop, scrub), contract (the claude-cli provider against an injected runner and a synthetic envelope, the SDK adapters against fake clients, the docs/LIVE.md commands as written against a fake `claude` on PATH), three hypothesis properties and the offline scenarios; all offline and on a fake clock, except the two-process budget tests and the subprocess tests (scenario output across interpreters, the docs/LIVE.md commands), which run on real time but do not depend on its timing; run with `pytest`: 159 tests passed [R13] on the commit that imported the live run; 153 [R3] on the fix commit, where one test skipped (it pins the scenario raw files of that code, which came in the next commit); 125 [R1] on the first code commit
- Scenarios: 11/11 [R4] failover scenarios on a fake clock behave as expected (retry after a `429` with Retry-After, retries then failover on `503`, at-once failover on `401`, stop on `400`, the truncated body, a Retry-After past the deadline, a timeout, the deadline, the circuit opening and its trial, the budget refusing the second call); table: results/20261217-fix-scenarios/scenarios.md
- Bad samples (tests/unit/test_bad_samples.py): a truncated HTTP `200` body is retried once, then failed over and never returned; a `400` from the first provider never reaches the second; two processes with budget left for one call: exactly one proceeds (a child process holding the lock, and a race of two processes behind a start barrier)
- Properties (hypothesis, any sequence of provider outcomes): total spend never passes the limit; waits never exceed the deadline; a stop-class error is never sent to a second provider
- Eval: no eval: the library makes no quality claim about answers, only about which provider is asked and what is spent
- Cost and latency: one live run on 2026-12-17 (commands and what happened in [docs/LIVE.md](docs/LIVE.md), raw files in results/live/), ten calls through [an always-failing fake provider -> claude-cli `claude-sonnet-5-5`]: 10/10 [R5] calls answered, all by claude-cli (10/10 [R6]), using 10/10 [R7] counted claude-cli attempts of the cap; the eleventh call, over the cap, was refused by the ledger before any claude process started (1 [R8] call refused); the ledger total, 0.025711 [R10] USD, equals the sum of the costs the CLI reported (row R9: yes); failover latency, from the call start to the start of the first claude-cli attempt, has a median of 0.004887 [R11] s and a maximum of 0.436777 [R12] s (the first call, which paid the fake provider's retry wait; from the third call on the fake's circuit was open and the fake was skipped). The costs are the API-equivalent cost reported by the Claude Code CLI; runs were made under a subscription, so it is not money paid, and the CLI adds its own system prompt, so a call costs more than a bare API call
- What the live run shows: the failover path (a retryable `503` from the fake, its retry, then the claude-cli provider), the open circuit and the call cap work live, once, on the subscription CLI. What it does not show: how the client behaves on a real provider's `429`, server errors or timeouts, with a real Anthropic or OpenAI SDK client, or with a second process on the same ledger; those stay tested only with fakes. The latency is this client's own overhead against a fake that fails at once; it says nothing about a real outage. One run, ten one-word prompts, no spread
- CI: GitHub Actions, lint and tests, offline, no secrets

## Failure modes and limits
- Live: one run only (ten calls, and an eleventh refused by the ledger), no spread, ten one-word prompts, one model, one host. The first provider in the chain was a fake that always fails with a retryable `503`, because a real provider's errors cannot be ordered on demand; only the claude-cli provider was real, and only its success path. A real CLI error envelope (auth, `429`, a server error), a CLI timeout, a retry of a claude-cli attempt (every call started the CLI exactly once), a real SDK client and a second process on the ledger did not occur live and are tested only with fakes: an injected runner and a fake `claude` script that returns a synthetic envelope built from the key structure of a captured one. The cost figures are API-equivalent, not money paid.
- SDK adapters tested with fakes shaped after anthropic 2.22.0 / openai 3.72.0, not against the live APIs; the SDKs were read, not installed. Both versions build on `httpx2`; the tests use `httpx` responses and small stand-ins with the same attributes.
- The limit holds only while each attempt's real cost stays within the caller's estimate; a higher reported cost is booked as reported and flagged, not prevented. The SDKs report tokens, not cost, so without a `cost_fn` every SDK attempt is booked at its estimate.
- The ledger lock is a POSIX `flock` on a local file: one host, not a network file system, not Windows. The circuit breaker lives in one client object; separate processes do not share circuit state.
- Ledger rows are flushed and `fsync`ed, but a process killed inside a write can still leave a torn last line: the ledger then fails closed (every later call stops with a one-line error naming the row) and the file needs a manual repair.
- A claude-cli error envelope without a status is treated as provider-down, so an invalid request that arrives that way is failed over.
- One counted claude-cli attempt is one `claude` process, including any retries the CLI makes inside it.
- E-mail masking of stored answers is tested only with a fake that puts an address in the answer; whether the account address reaches answers with this flag set is not known.
- The two-process race test cannot prove that no race exists; the deterministic test is the one where a child process holds the lock.
- The `x-should-retry` header that both SDKs obey is not read, and `408` / `409` are retried by this table's own choice; status codes outside the table fall back to the rules in docs/DECISIONS.md.
- Tests ran on Linux with Python 3.12 only (not on macOS or Windows); CI and the pinned action SHAs were not run on a GitHub runner from this build.

## Run it
`pip install -e . && python -m failover_llm demo` (offline: the failover scenarios on a fake clock; prints the table and where the output went). `python examples/offline_chain.py` shows the API with two fake providers. Live, optional, capped: [docs/LIVE.md](docs/LIVE.md).

## Stack
- Python standard library only at runtime (`fcntl`, `json`, `subprocess`)
- anthropic, openai - optional extras `[anthropic]` / `[openai]`: only declare the SDK for users of the adapters; the code never imports them
- pytest, pytest-socket, hypothesis, respx, ruff - dev only (tests offline by force, properties, real `httpx` responses for the Retry-After test, lint and format)

## How this was built
Designed and reviewed by Yaroslav Kostyk; code written with Claude Code agents under review (see commit trailers).

## License
MIT
