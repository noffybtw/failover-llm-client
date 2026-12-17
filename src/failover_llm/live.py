"""Live run (docs/LIVE.md): N calls through [fake that always fails with 503 -> claude-cli].

Measured per call: the added latency of the failover path (call start -> first claude-cli attempt),
whether the call was answered, and what the CLI reported as cost. The run ends with a summary that
compares the ledger total with the sum of the costs the CLI reported. The run stops after the first
call that was not answered (its row is kept). calls.jsonl, events.jsonl, envelopes.jsonl and
summary.json are written through `scrub`, so session ids, uuids and e-mail addresses never reach
disk; ledger.jsonl holds no provider text.
"""

from __future__ import annotations

import json
import os
import statistics
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .backoff import BackoffPolicy
from .budget import Budget, BudgetExceeded, BudgetLocked
from .client import FailoverClient, FailoverError
from .clock import Clock, SystemClock
from .events import EventLog, append_jsonl, read_jsonl, scrub
from .providers.base import Reply
from .providers.claude_cli import ClaudeCliProvider
from .providers.fake import FakeProvider

HARD_CAP = 10  # counted claude-cli attempts for the whole live run (plan card)
# Each of these switches the CLI to paid or third-party auth (names from the Claude Code docs).
PAID_AUTH_VARS = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
)
PROMPTS = [
    "Reply with exactly one word: the colour of a clear daytime sky.",
    "Reply with exactly one word: the opposite of cold.",
    "Reply with exactly one number written in digits: two plus two.",
    "Reply with exactly one word: the planet we live on.",
    "Reply with exactly one word: what bees make.",
    "Reply with exactly one word: the season after winter.",
    "Reply with exactly one word: the largest ocean on Earth.",
    "Reply with exactly one word: the metal with the symbol Fe.",
    "Reply with exactly one word: the day after Monday.",
    "Reply with exactly one word: frozen water.",
]


class Timed:
    """Wraps a provider and notes the clock at the start of each attempt."""

    def __init__(self, inner: Any, clock: Clock):
        self.inner = inner
        self.clock = clock
        self.name = inner.name
        self.model = inner.model
        self.metered = inner.metered
        self.starts: list[float] = []

    def complete(self, prompt: str, *, system: str | None, timeout_s: float) -> Reply:
        self.starts.append(self.clock.monotonic())
        return self.inner.complete(prompt, system=system, timeout_s=timeout_s)


class EnvelopeRecorder:
    """Wraps the subprocess runner and appends every CLI stdout (scrubbed) to envelopes.jsonl."""

    def __init__(self, runner: Callable[..., Any], path: Path):
        self.runner = runner
        self.path = path

    def __call__(self, argv, **kw):
        proc = self.runner(argv, **kw)
        try:
            env = json.loads(proc.stdout or "")
            row = env if isinstance(env, dict) else {"unparsable": True}
        except ValueError:
            row = {"unparsable": True, "stdout_chars": len(proc.stdout or "")}
        append_jsonl(self.path, {"exit_code": proc.returncode, "envelope": row})
        return proc


def refuse_api_key(environ: dict[str, str]) -> None:
    found = [name for name in PAID_AUTH_VARS if environ.get(name)]
    if found:
        raise SystemExit(
            f"{', '.join(found)} set: the live run uses the CLI subscription login only;"
            " nothing run"
        )


def run_live(
    out: Path,
    *,
    calls: int,
    budget_calls: int,
    max_cost_usd: float,
    budget_usd: float,
    model: str,
    base_delay_s: float = 0.5,
    cooldown_s: float = 60.0,
    clock: Clock | None = None,
    runner: Callable[..., Any] = subprocess.run,
    executable: str = "claude",
    environ: dict[str, str] | None = None,
) -> dict[str, Any]:
    refuse_api_key(dict(os.environ) if environ is None else environ)
    if not 0 <= budget_calls <= HARD_CAP:
        raise ValueError(f"budget_calls must be between 0 and {HARD_CAP}, got {budget_calls}")
    if not 1 <= calls <= len(PROMPTS):
        raise ValueError(f"calls must be between 1 and {len(PROMPTS)}")
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    clock = clock or SystemClock()
    fake = Timed(FakeProvider.always_failing("always-503", clock, status=503), clock)
    cli = Timed(
        ClaudeCliProvider(
            model, runner=EnvelopeRecorder(runner, out / "envelopes.jsonl"), executable=executable
        ),
        clock,
    )
    budget = Budget(
        out / "ledger.jsonl", max_calls=budget_calls, max_cost_usd=budget_usd, clock=clock
    )
    client = FailoverClient(
        [fake, cli],
        clock=clock,
        budget=budget,
        events=EventLog(clock, out / "events.jsonl"),
        policy=BackoffPolicy(base_s=base_delay_s, cap_s=4.0, max_attempts=2),
        deadline_s=300.0,
        breaker_threshold=3,
        breaker_cooldown_s=cooldown_s,
    )
    done = len(read_jsonl(out / "calls.jsonl"))
    for n in range(done, done + calls):
        prompt = PROMPTS[n % len(PROMPTS)]
        cli_before = len(cli.starts)
        start = clock.monotonic()
        row: dict[str, Any] = {"n": n + 1, "prompt": prompt, "requested_model": model}
        try:
            r = client.call(prompt, max_cost_usd=max_cost_usd)
        except (FailoverError, BudgetExceeded, BudgetLocked) as exc:
            row.update(answered=False, error=type(exc).__name__, detail=str(exc)[:200])
        else:
            row.update(
                answered=True,
                call_id=r.call_id,
                provider=r.provider,
                model=r.model,
                text=r.text,
                reply_cost_usd=r.reply_cost_usd,
                booked_usd=r.cost_usd,
                attempts=r.attempts,
            )
        row["cli_attempts"] = len(cli.starts) - cli_before
        if row["cli_attempts"]:
            row["failover_latency_s"] = round(cli.starts[cli_before] - start, 6)
        row["elapsed_s"] = round(clock.monotonic() - start, 6)
        append_jsonl(out / "calls.jsonl", row)
        if not row["answered"]:
            break  # stop at the first error: a human looks before more paid attempts start
    summary = summarize(out)
    (out / "summary.json").write_text(json.dumps(scrub(summary), indent=2) + "\n", encoding="utf-8")
    return summary


def summarize(out: Path) -> dict[str, Any]:
    rows = read_jsonl(out / "calls.jsonl")
    envelopes = read_jsonl(out / "envelopes.jsonl")
    ledger = Budget(out / "ledger.jsonl", max_calls=0, max_cost_usd=0, clock=SystemClock())
    totals = ledger.totals()
    reported = [e["envelope"].get("total_cost_usd") for e in envelopes]
    known = [float(c) for c in reported if isinstance(c, int | float) and not isinstance(c, bool)]
    latencies = [r["failover_latency_s"] for r in rows if "failover_latency_s" in r]
    sum_reported = round(sum(known), 6)
    return {
        "calls": len(rows),
        "answered": sum(1 for r in rows if r.get("answered")),
        "answered_by_claude_cli": sum(1 for r in rows if r.get("provider") == "claude-cli"),
        "refused_by_budget": sum(1 for r in rows if r.get("error") == "BudgetExceeded"),
        "counted_cli_attempts": totals.calls,
        "cli_envelopes": len(envelopes),
        "cli_attempts_without_cost": len(reported) - len(known),
        "ledger_total_usd": totals.committed_usd,
        "sum_reported_cost_usd": sum_reported,
        "ledger_equals_reported": totals.committed_usd == sum_reported
        and len(known) == len(reported) == totals.calls,
        "failover_latency_s": latencies,
        "failover_latency_p50_s": round(statistics.median(latencies), 6) if latencies else None,
        "failover_latency_max_s": max(latencies) if latencies else None,
        "cost_note": (
            "API-equivalent cost reported by the claude CLI under a subscription, not money paid"
        ),
    }
