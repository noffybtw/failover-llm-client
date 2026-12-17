# Decisions

## Classification table
Every provider failure becomes one error class; the class decides the next step. The table is the
`ACTIONS` dict in `src/failover_llm/classify.py`; tests/unit/test_classify.py compares the rows
between the two markers below with the code, so the document cannot drift from it.

<!-- classification table -->
| Class | From | Action |
|---|---|---|
| `rate_limited` | HTTP 429 | retry |
| `server_error` | HTTP 500-599 except 529 | retry |
| `overloaded` | HTTP 529 | retry |
| `request_timeout` | HTTP 408 | retry |
| `conflict` | HTTP 409 | retry |
| `timeout` | no answer within the time left (client or SDK timeout) | retry |
| `connection` | connection reset or refused | retry |
| `auth` | HTTP 401, 403 | failover |
| `payment` | HTTP 402 | failover |
| `not_found` | HTTP 404 | failover |
| `provider_down` | process cannot start; CLI error envelope without a status | failover |
| `unknown` | any other exception from a provider | failover |
| `invalid_request` | HTTP 400, 413, 422 and every other 4xx | stop |
| `bad_response` | HTTP 200 whose body does not parse, or a reply without text | bad_response |
<!-- classification table -->

- retry: wait (Retry-After if the provider sent one, else full jitter), then the same provider again,
  up to `max_attempts` attempts per provider (three by default). When the retries run out, the
  provider counts as down for this call: failover.
- failover: the next provider in the chain, at once.
- stop: raise `StopError`; no other provider is asked. A request the provider rejected as invalid
  will be rejected (and billed) again elsewhere.
- bad_response: one more attempt on the same provider, then failover. The broken body is never
  returned as an answer.
- The card fixed 429 / 5xx / 529 / timeout / connection reset, 401 / 403 / 404, 400 / 422 and the
  unparsable 200. The other rows are this build's choices: 408 and 409 retry because both SDKs retry
  them too (`_should_retry` in anthropic 2.22.0, `_http_stop_reason` in openai 3.72.0); 402 fails over
  (this account cannot pay, another provider may); 413 and other 4xx stop, because the request
  itself is the problem; an unknown exception fails over rather than retrying a possible bug.
- `x-should-retry`, a header both SDKs obey, is not read: the table above decides alone.

## Retry-After and the deadline
`retry-after-ms` first, then `retry-after` as seconds or as an HTTP date, the same order both SDKs
use. A Retry-After wait replaces the jitter. If the wait would reach the call's deadline, the client
does not wait at all and fails over; a provider is always called with the time left as its timeout.
openai 3.72.0 refuses to retry when Retry-After is above two minutes (`MAX_RETRY_AFTER_DELAY`); here
the deadline is the only limit.

## Budget: reserve before, settle after
- The ledger is one JSONL file. A metered attempt appends a `reserve` row at the caller's worst-case
  cost (`max_cost_usd`, per attempt) before it starts, under an exclusive `flock` held across read,
  check and append; after the attempt a `settle` row books the reported cost. An attempt that would
  pass the call cap or the cost limit is refused and never made.
- A reservation without a settle row (process killed mid-call) or with an unknown cost counts at
  its estimate. A reported cost above the estimate is booked as reported and flagged
  `over_estimate`: the limit holds only while the estimate is a real upper bound.
- Amounts are integer micro-dollars inside, so the comparison with the limit is exact.
- Waiting for the lock is bounded (`lock_timeout_s`, polled on the injected clock, and never longer
  than the call's time left); a busy lock refuses the attempt (`BudgetLocked`) instead of hanging.
  If the wait used up the time left, the call ends with `DeadlineExceeded`; the clock is read again
  after the reservation, so an attempt never starts at or after the deadline, and its timeout is the
  time left after the wait.
- Every ledger row has its own id (call id plus the attempt number of the call). Call ids come from
  OS entropy, never from the jitter RNG (a seeded RNG would repeat them in every run), and a
  reservation whose id is already in the ledger is refused, so every counted attempt has a row.
- A busy lock when the cost is booked after an answer does not lose the answer: the reservation
  stays counted at its estimate and the attempt event carries `settle_locked`.
- Each row is flushed and `fsync`ed. A row that does not parse (a torn last line after a kill) or
  lacks a field stops every later reservation with a one-line error naming the row: the ledger fails
  closed and has to be repaired by hand.
- A `claude` binary that cannot start counts as an attempt but is booked at zero: no process ran.
- Only providers marked `metered` are counted. The fake provider is not, so the live chain's
  always-failing first provider does not use up the cap of ten claude-cli attempts.
- A refusal ends the call; a cheaper provider later in the chain is not tried.

## Circuit breaker
Per provider, in memory of one client (not shared across processes): three failed attempts in a row
open it, an open provider is skipped for the cool-down (thirty seconds by default, on the injected
clock), then one trial attempt closes it on success or opens it again. A stop-class error does not
count: it says nothing about the provider's health.

## SDK adapters without the SDKs
Each adapter takes an injected client and calls `client.messages.create(...)` (Anthropic) or
`client.chat.completions.create(...)` (OpenAI). Errors are read from attributes the SDKs document:
`status_code`, the `response.headers` of the error, and the class names `APIConnectionError`,
`APITimeoutError`, `APIResponseValidationError` (anthropic 2.22.0 and openai 3.72.0
`_exceptions.py`). The core imports no SDK; the extras `[anthropic]` and `[openai]` only declare it.
Both SDK versions build on `httpx2`; the tests use `httpx` responses made by `respx` (same `headers`
and `status_code` interface) and small stand-ins, not the SDK's own objects.
- Both SDK clients retry by themselves (`max_retries`, default two). Those retries would be billed
  without a reservation, so an adapter refuses a client with `max_retries` above zero unless
  `allow_sdk_retries=True` is passed.
- anthropic 2.22.0 returns the body as a plain `str` when it is not JSON and strict response
  validation is off (`_response.py`); the adapter treats any non-message reply as `bad_response`.
- The SDKs report tokens, not cost; without a `cost_fn` the ledger keeps the estimate. A `cost_fn`
  that raises gives an unknown cost too: the answer is kept, never failed over.

## Dependencies
- Runtime: standard library only.
- Dev: pytest, pytest-socket (no network in tests), hypothesis (the three properties), respx (real
  `httpx` responses for the Retry-After header test), ruff.

## Why the live run uses [always-failing fake -> claude-cli]
The real provider's errors (a `429`, a `5xx`, a timeout) cannot be ordered on demand, and a run that waited for one
would spend calls from a cap of ten without any guarantee that it ever sees one. So the live chain puts a fake
provider first that fails every attempt with a retryable `503`, and the one real provider, claude-cli, second.
Every call then has to go through the retry, the backoff, the failover and the circuit breaker before a real
process starts, and the ledger sees only real, counted attempts. What the run can show: the failover path and the
call cap work once against the real CLI on a subscription, that the ledger total matches the costs the CLI
reports, and what the client itself adds before the first real attempt. What it cannot show: how a real provider
fails (its status codes, its `Retry-After`, its timeouts), how a real SDK client behaves, or what a second process
does to the ledger; those stay tested with fakes. Because the fake's circuit opens after three failures, most calls
skip it, so the median latency measures a skipped provider and the maximum the first call's retry wait.

## Exceptions to the template
- No `replay` provider: the client wraps providers rather than replaying recordings; the fake
  provider scripts outcomes on the fake clock instead.
