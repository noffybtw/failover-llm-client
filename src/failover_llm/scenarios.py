"""Named failover scenarios on a fake clock: the offline demo and the scenario table in
docs/RESULTS.md.

Each scenario builds its own clock, fake providers, ledger and client (seeded RNG for the jitter,
call ids numbered per scenario instead of random ones), runs one or more calls and compares what
happened with what it expects. Output is byte-for-byte reproducible.
"""

from __future__ import annotations

import json
import random
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .backoff import BackoffPolicy
from .budget import Budget, BudgetExceeded
from .client import FailoverClient, FailoverError
from .clock import FakeClock
from .events import EventLog, append_jsonl
from .providers.fake import Body, FakeProvider, Http, Ok, Timeout

TRUNCATED_BODY = '{"text": "The answer is forty-tw'  # tests/bad_samples/truncated_200_body.json


class NumberedClient(FailoverClient):
    """Call ids `call1`, `call2`, ... so the scenario files are reproducible (the library's ids come
    from OS entropy)."""

    def __init__(self, *args: Any, **kw: Any):
        super().__init__(*args, **kw)
        self.calls_made = 0

    def _new_call_id(self) -> str:
        self.calls_made += 1
        return f"call{self.calls_made}"


class Run:
    def __init__(self, name: str, out: Path, *, deadline_s: float = 60.0, threshold: int = 3):
        self.name = name
        self.clock = FakeClock()
        self.events = EventLog(self.clock, out / "events.jsonl")
        self.ledger = out / "ledgers" / f"{name}.jsonl"
        self.deadline_s = deadline_s
        self.threshold = threshold
        self.providers: list[FakeProvider] = []
        self.outcomes: list[str] = []
        self.results: list[Any] = []

    def provider(self, name: str, script, metered: bool = False) -> FakeProvider:
        p = FakeProvider(name, script, self.clock, metered=metered, model=f"{name}-model")
        self.providers.append(p)
        return p

    def client(self, budget: Budget | None = None) -> FailoverClient:
        return NumberedClient(
            self.providers,
            clock=self.clock,
            budget=budget,
            events=self.events,
            policy=BackoffPolicy(base_s=0.5, cap_s=8.0, max_attempts=3),
            deadline_s=self.deadline_s,
            breaker_threshold=self.threshold,
            breaker_cooldown_s=30.0,
            rng=random.Random(self.name),
        )

    def call(self, client: FailoverClient, max_cost_usd: float = 0.01) -> None:
        try:
            r = client.call(f"scenario {self.name}", max_cost_usd=max_cost_usd)
        except (FailoverError, BudgetExceeded) as exc:
            self.outcomes.append(type(exc).__name__)
            self.results.append(None)
        else:
            self.outcomes.append(f"answer from {r.provider}")
            self.results.append(r)

    def row(self, expect: dict[str, Any], budget: Budget | None = None) -> dict[str, Any]:
        mine = self.events.events
        got = {
            "outcomes": self.outcomes,
            "attempts": {p.name: len(p.prompts) for p in self.providers},
            "waited_s": round(sum(e.get("wait_s", 0.0) for e in mine), 6),
            "elapsed_s": round(self.clock.monotonic(), 6),
            "answers": [r.text if r else None for r in self.results],
        }
        if budget is not None:
            got["ledger_usd"] = budget.totals().committed_usd
        ok = all(got.get(k) == v for k, v in expect.items())
        return {"scenario": self.name, "expect": expect, "got": got, "pass": ok}


def _ok_first(out: Path) -> dict:
    s = Run("ok-first", out)
    s.provider("p1", [Ok("answer one")])
    s.provider("p2", [Ok("answer two")])
    s.call(s.client())
    return s.row({"outcomes": ["answer from p1"], "attempts": {"p1": 1, "p2": 0}, "waited_s": 0.0})


def _rate_limit_retry_after(out: Path) -> dict:
    s = Run("429-retry-after", out)
    s.provider("p1", [Http(429, retry_after_s=2.0), Ok("after the wait")])
    s.provider("p2", [Ok("answer two")])
    s.call(s.client())
    return s.row({"outcomes": ["answer from p1"], "attempts": {"p1": 2, "p2": 0}, "waited_s": 2.0})


def _server_error_failover(out: Path) -> dict:
    s = Run("503-retries-then-failover", out)
    s.provider("p1", [Http(503)])
    s.provider("p2", [Ok("answer two")])
    s.call(s.client())
    return s.row({"outcomes": ["answer from p2"], "attempts": {"p1": 3, "p2": 1}})


def _auth_failover(out: Path) -> dict:
    s = Run("401-fails-over-at-once", out)
    s.provider("p1", [Http(401)])
    s.provider("p2", [Ok("answer two")])
    s.call(s.client())
    return s.row({"outcomes": ["answer from p2"], "attempts": {"p1": 1, "p2": 1}, "waited_s": 0.0})


def _invalid_request_stops(out: Path) -> dict:
    s = Run("400-stops-no-failover", out)
    s.provider("p1", [Http(400)])
    s.provider("p2", [Ok("answer two")])
    s.call(s.client())
    return s.row({"outcomes": ["StopError"], "attempts": {"p1": 1, "p2": 0}, "waited_s": 0.0})


def _truncated_200(out: Path) -> dict:
    s = Run("truncated-200-one-retry-then-failover", out)
    s.provider("p1", [Body(TRUNCATED_BODY)])
    s.provider("p2", [Ok("answer two")])
    s.call(s.client())
    return s.row(
        {"outcomes": ["answer from p2"], "attempts": {"p1": 2, "p2": 1}, "answers": ["answer two"]}
    )


def _retry_after_past_deadline(out: Path) -> dict:
    s = Run("retry-after-past-deadline", out, deadline_s=30.0)
    s.provider("p1", [Http(429, retry_after_s=120.0)])
    s.provider("p2", [Ok("answer two")])
    s.call(s.client())
    return s.row({"outcomes": ["answer from p2"], "attempts": {"p1": 1, "p2": 1}, "waited_s": 0.0})


def _timeout_then_ok(out: Path) -> dict:
    s = Run("timeout-then-ok", out)
    s.provider("p1", [Timeout(duration_s=5.0), Ok("second try", duration_s=1.0)])
    s.provider("p2", [Ok("answer two")])
    s.call(s.client())
    return s.row({"outcomes": ["answer from p1"], "attempts": {"p1": 2, "p2": 0}})


def _deadline(out: Path) -> dict:
    s = Run("slow-provider-hits-the-deadline", out, deadline_s=20.0)
    s.provider("p1", [Ok("too late", duration_s=100.0)])
    s.provider("p2", [Ok("answer two")])
    s.call(s.client())
    return s.row(
        {"outcomes": ["DeadlineExceeded"], "attempts": {"p1": 1, "p2": 0}, "elapsed_s": 20.0}
    )


def _breaker(out: Path) -> dict:
    s = Run("circuit-opens-then-half-open-trial", out)
    s.provider("p1", [Http(503)])
    s.provider("p2", [Ok("answer two")])
    c = s.client()
    s.call(c)  # three failed attempts open the circuit
    s.call(c)  # p1 skipped
    s.clock.advance(31.0)
    s.call(c)  # cool-down over: one trial attempt, fails, circuit opens again
    s.call(c)  # skipped again
    return s.row(
        {
            "outcomes": ["answer from p2"] * 4,
            "attempts": {"p1": 4, "p2": 4},
        }
    )


def _budget_one_call(out: Path) -> dict:
    s = Run("budget-left-for-one-call", out)
    s.provider("p1", [Ok("paid answer", cost_usd=0.03)], metered=True)
    budget = Budget(s.ledger, max_calls=10, max_cost_usd=0.05, clock=s.clock)
    c = s.client(budget)
    s.call(c, max_cost_usd=0.04)
    s.call(c, max_cost_usd=0.04)  # 0.03 booked + 0.04 worst case > 0.05: refused before it starts
    return s.row(
        {
            "outcomes": ["answer from p1", "BudgetExceeded"],
            "attempts": {"p1": 1},
            "ledger_usd": 0.03,
        },
        budget,
    )


SCENARIOS: list[Callable[[Path], dict]] = [
    _ok_first,
    _rate_limit_retry_after,
    _server_error_failover,
    _auth_failover,
    _invalid_request_stops,
    _truncated_200,
    _retry_after_past_deadline,
    _timeout_then_ok,
    _deadline,
    _breaker,
    _budget_one_call,
]


def run_all(out: Path) -> list[dict]:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    rows = [scenario(out) for scenario in SCENARIOS]
    for row in rows:
        append_jsonl(out / "scenarios.jsonl", row)
    (out / "scenarios.md").write_text(table(rows), encoding="utf-8")
    passed = sum(r["pass"] for r in rows)
    (out / "summary.json").write_text(
        json.dumps({"scenarios": len(rows), "passed": passed}, indent=2) + "\n", encoding="utf-8"
    )
    return rows


def table(rows: list[dict]) -> str:
    head = "| Scenario | Outcome per call | Attempts per provider | Waited s | Elapsed s"
    head += " | As expected |\n"
    head += "|---|---|---|---|---|---|\n"
    lines = []
    for r in rows:
        g = r["got"]
        attempts = ", ".join(f"{k} {v}" for k, v in g["attempts"].items())
        lines.append(
            f"| {r['scenario']} | {'; '.join(g['outcomes'])} | {attempts} | {g['waited_s']} "
            f"| {g['elapsed_s']} | {'yes' if r['pass'] else 'NO'} |"
        )
    passed = sum(r["pass"] for r in rows)
    return head + "\n".join(lines) + f"\n\nScenarios as expected: {passed}/{len(rows)}\n"


def svg(rows: list[dict]) -> str:
    """docs/demo.svg: the scenario table as plain monospace text (a test pins it to a fresh run)."""
    from html import escape

    lines = ["$ python -m failover_llm demo", ""]
    for r in rows:
        g = r["got"]
        attempts = ", ".join(f"{k} {v}" for k, v in g["attempts"].items())
        mark = "ok " if r["pass"] else "NO "
        lines.append(f"{mark} {r['scenario']:<38} {'; '.join(g['outcomes'])[:40]:<40} {attempts}")
    passed = sum(r["pass"] for r in rows)
    lines += ["", f"scenarios as expected: {passed}/{len(rows)}"]
    height = 24 + 18 * len(lines)
    body = "\n".join(
        f'  <text x="16" y="{28 + 18 * i}">{escape(line)}</text>' for i, line in enumerate(lines)
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="980" height="{height}" '
        f'font-family="monospace" font-size="13">\n'
        f'  <rect width="100%" height="100%" fill="#1e1e1e"/>\n'
        f'  <g fill="#e6e6e6" xml:space="preserve">\n{body}\n  </g>\n</svg>\n'
    )
