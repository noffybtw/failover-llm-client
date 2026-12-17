"""How long to wait before the next attempt on the same provider, or None to stop waiting."""

from __future__ import annotations

import random
from dataclasses import dataclass


@dataclass(frozen=True)
class BackoffPolicy:
    base_s: float = 0.5
    cap_s: float = 8.0
    max_attempts: int = 3  # attempts per provider for retry-class errors (first try included)
    bad_response_retries: int = 1  # an unparsable 200 is tried once more, then failover

    def jitter(self, retry_number: int, rng: random.Random) -> float:
        """Full jitter: uniform in [0, min(cap, base * 2**n)] for the n-th retry (n from 0)."""
        return rng.uniform(0.0, min(self.cap_s, self.base_s * (2**retry_number)))


def plan_wait(
    policy: BackoffPolicy,
    retry_number: int,
    retry_after_s: float | None,
    now: float,
    deadline: float,
    rng: random.Random,
) -> float | None:
    """The wait before the next attempt. Retry-After wins over the jitter (the server knows when it
    can take the request). None when the wait would reach the call's deadline: then the caller
    fails over instead of waiting past it."""
    wait = retry_after_s if retry_after_s is not None else policy.jitter(retry_number, rng)
    if now + wait >= deadline:
        return None
    return wait
