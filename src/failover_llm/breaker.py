"""Circuit breaker per provider: after N failed attempts in a row it opens and the provider is
skipped until a cool-down on the injected clock has passed; then one trial attempt decides."""

from __future__ import annotations

from .clock import Clock

CLOSED, OPEN, HALF_OPEN = "closed", "open", "half_open"


class CircuitBreaker:
    def __init__(self, clock: Clock, failure_threshold: int = 3, cooldown_s: float = 30.0):
        if failure_threshold < 1:
            raise ValueError("failure_threshold must be at least 1")
        self.clock = clock
        self.failure_threshold = failure_threshold
        self.cooldown_s = cooldown_s
        self.state = CLOSED
        self.failures = 0
        self.opened_at: float | None = None

    def allow(self) -> bool:
        if self.state == OPEN:
            assert self.opened_at is not None
            if self.clock.monotonic() - self.opened_at < self.cooldown_s:
                return False
            self.state = HALF_OPEN
        return True

    def record_success(self) -> None:
        self.state = CLOSED
        self.failures = 0
        self.opened_at = None

    def record_failure(self) -> None:
        self.failures += 1
        if self.state == HALF_OPEN or self.failures >= self.failure_threshold:
            self.state = OPEN
            self.opened_at = self.clock.monotonic()
