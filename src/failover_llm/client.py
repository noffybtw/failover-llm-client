"""FailoverClient.call: try providers in order with retries, failover, a deadline and the budget.

Per attempt: circuit check -> budget reservation (metered providers) -> provider call -> ledger
update -> one event. Retry-class errors wait (Retry-After, else full jitter) and try the same
provider again; failover-class errors and exhausted retries move to the next provider; a stop-class
error ends the call at once and is never sent to another provider.
"""

from __future__ import annotations

import random
import secrets
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from .backoff import BackoffPolicy, plan_wait
from .breaker import OPEN, CircuitBreaker
from .budget import Budget, BudgetExceeded, BudgetLocked, LedgerError, Ticket
from .classify import Action, classify
from .clock import Clock, SystemClock
from .events import EventLog
from .providers.base import Provider, ProviderFailure, Reply


class FailoverError(Exception):
    """The call produced no answer."""

    def __init__(self, message: str, call_id: str = "", failure: ProviderFailure | None = None):
        super().__init__(message)
        self.call_id = call_id
        self.failure = failure


class StopError(FailoverError):
    """The request was rejected as invalid; no other provider was asked."""


class AllProvidersFailed(FailoverError):
    """Every provider failed, was skipped by its open circuit, or ran out of retries."""


class DeadlineExceeded(FailoverError):
    """The call's deadline was reached before an answer."""


@dataclass
class CallResult:
    call_id: str
    text: str
    provider: str
    model: str
    cost_usd: float  # booked in the ledger for this call (all attempts); 0 without a budget
    reply_cost_usd: float | None  # what the answering provider reported for the answer
    attempts: int
    waited_s: float
    elapsed_s: float
    first_attempt_s: dict[str, float] = field(default_factory=dict)  # provider -> offset from start
    raw: dict[str, Any] = field(default_factory=dict)


def new_call_id() -> str:
    """From OS entropy, never from the jitter rng: a seeded rng repeats its ids in every run."""
    return secrets.token_hex(8)


class FailoverClient:
    def __init__(
        self,
        providers: Sequence[Provider],
        *,
        clock: Clock | None = None,
        budget: Budget | None = None,
        events: EventLog | None = None,
        policy: BackoffPolicy | None = None,
        deadline_s: float = 120.0,
        breaker_threshold: int = 3,
        breaker_cooldown_s: float = 30.0,
        rng: random.Random | None = None,
    ):
        if not providers:
            raise ValueError("at least one provider")
        names = [p.name for p in providers]
        if len(set(names)) != len(names):
            raise ValueError("provider names must be unique")
        self.providers = list(providers)
        self.clock = clock or SystemClock()
        self.budget = budget
        self.events = events or EventLog(self.clock)
        self.policy = policy or BackoffPolicy()
        self.deadline_s = deadline_s
        self.rng = rng or random.Random()  # jitter only
        self.breakers = {
            p.name: CircuitBreaker(self.clock, breaker_threshold, breaker_cooldown_s)
            for p in self.providers
        }

    def _reserve(
        self, provider: Provider, call_id: str, attempt: int, max_cost: float, max_wait_s: float
    ):
        if self.budget is None or not provider.metered:
            return None
        return self.budget.reserve(
            provider=provider.name,
            call_id=call_id,
            attempt=attempt,
            max_cost_usd=max_cost,
            max_wait_s=max_wait_s,
        )

    def _settle(self, ticket: Ticket | None, cost: float | None) -> tuple[float, bool]:
        """(booked, settle_locked). A busy lock at settle keeps the reservation at its estimate
        (the ledger already counts it so) instead of losing an answer that was paid for."""
        if ticket is None or self.budget is None:
            return 0.0, False
        try:
            return self.budget.settle(ticket, cost), False
        except BudgetLocked:
            return round(ticket.max_micros / 1_000_000, 6), True

    def _new_call_id(self) -> str:
        return new_call_id()

    def call(
        self,
        prompt: str,
        *,
        max_cost_usd: float,
        system: str | None = None,
        deadline_s: float | None = None,
    ) -> CallResult:
        """`max_cost_usd` is the caller's worst-case cost of ONE attempt; it is what the budget
        reserves before each metered attempt."""
        call_id = self._new_call_id()
        start = self.clock.monotonic()
        deadline = start + (self.deadline_s if deadline_s is None else deadline_s)
        waited = 0.0
        booked = 0.0
        attempts = 0
        first: dict[str, float] = {}
        last_failure: ProviderFailure | None = None

        def log(provider: str, attempt: int, error_class: str, outcome: str, **extra: Any) -> None:
            if not extra.get("settle_locked"):
                extra.pop("settle_locked", None)  # the flag is written only when it is set
            self.events.write(
                call_id=call_id,
                provider=provider,
                attempt=attempt,
                error_class=error_class,
                outcome=outcome,
                t_s=round(self.clock.monotonic() - start, 6),
                **extra,
            )

        for provider in self.providers:
            breaker = self.breakers[provider.name]
            if not breaker.allow():
                log(provider.name, 0, "circuit_open", "skipped", wait_s=0.0, cost_usd=0.0)
                continue
            attempt = 0
            bad_seen = 0
            while True:
                now = self.clock.monotonic()
                if now >= deadline:
                    log(
                        provider.name, attempt + 1, "deadline", "deadline", wait_s=0.0, cost_usd=0.0
                    )
                    raise DeadlineExceeded(f"deadline reached after {attempts} attempts", call_id)
                attempt += 1
                attempts += 1
                try:
                    ticket = self._reserve(
                        provider, call_id, attempts, max_cost_usd, max_wait_s=deadline - now
                    )
                except BudgetLocked:
                    if self.clock.monotonic() < deadline:
                        log(provider.name, attempt, "budget", "refused", wait_s=0.0, cost_usd=0.0)
                        raise
                    # the lock wait was capped by the time left and used all of it
                    log(provider.name, attempt, "deadline", "deadline", wait_s=0.0, cost_usd=0.0)
                    msg = f"deadline reached waiting for the ledger lock ({attempts - 1} attempts)"
                    raise DeadlineExceeded(msg, call_id) from None
                except (BudgetExceeded, LedgerError):
                    log(provider.name, attempt, "budget", "refused", wait_s=0.0, cost_usd=0.0)
                    raise
                now = self.clock.monotonic()  # the reservation may have waited for the lock
                if now >= deadline:
                    cost, locked = self._settle(ticket, 0.0)
                    booked += cost
                    log(
                        provider.name,
                        attempt,
                        "deadline",
                        "deadline",
                        wait_s=0.0,
                        cost_usd=cost,
                        settle_locked=locked,
                    )
                    raise DeadlineExceeded(
                        f"deadline reached before attempt {attempts} started", call_id
                    )
                first.setdefault(provider.name, round(now - start, 6))
                try:
                    reply = provider.complete(prompt, system=system, timeout_s=deadline - now)
                    if not isinstance(reply, Reply) or not isinstance(reply.text, str):
                        raise ProviderFailure("bad_response", status=200, detail="no reply text")
                except ProviderFailure as exc:
                    failure = exc
                    cost, locked = self._settle(ticket, failure.cost_usd)
                    booked += cost
                except Exception as exc:  # a provider bug must not hide behind a retry loop
                    failure = ProviderFailure("unknown", detail=type(exc).__name__)
                    cost, locked = self._settle(ticket, None)
                    booked += cost
                else:
                    cost, locked = self._settle(ticket, reply.cost_usd)
                    booked += cost
                    breaker.record_success()
                    log(
                        provider.name,
                        attempt,
                        "ok",
                        "ok",
                        wait_s=0.0,
                        cost_usd=cost,
                        settle_locked=locked,
                    )
                    return CallResult(
                        call_id=call_id,
                        text=reply.text,
                        provider=provider.name,
                        model=reply.model,
                        cost_usd=round(booked, 6),
                        reply_cost_usd=reply.cost_usd,
                        attempts=attempts,
                        waited_s=round(waited, 6),
                        elapsed_s=round(self.clock.monotonic() - start, 6),
                        first_attempt_s=first,
                        raw=reply.raw,
                    )

                last_failure = failure
                action = classify(failure)
                info = {"status": failure.status, "cost_usd": cost, "settle_locked": locked}
                if action is Action.STOP:
                    log(provider.name, attempt, failure.error_class, "stop", wait_s=0.0, **info)
                    raise StopError(f"request rejected: {failure}", call_id, failure)
                breaker.record_failure()
                retry = False
                if action is Action.RETRY:
                    retry = attempt < self.policy.max_attempts
                elif action is Action.BAD_RESPONSE:
                    bad_seen += 1
                    retry = (
                        bad_seen <= self.policy.bad_response_retries
                        and attempt < self.policy.max_attempts
                    )
                if retry and breaker.state == OPEN:
                    retry = False
                wait = None
                if retry:
                    wait = plan_wait(
                        self.policy,
                        attempt - 1,
                        failure.retry_after_s,
                        self.clock.monotonic(),
                        deadline,
                        self.rng,
                    )
                if wait is None:
                    log(provider.name, attempt, failure.error_class, "failover", wait_s=0.0, **info)
                    break
                log(
                    provider.name,
                    attempt,
                    failure.error_class,
                    "retry",
                    wait_s=round(wait, 6),
                    **info,
                )
                self.clock.sleep(wait)
                waited += wait

        raise AllProvidersFailed(
            f"no provider answered ({attempts} attempts)", call_id, last_failure
        )
