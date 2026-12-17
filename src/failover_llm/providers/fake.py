"""fake provider: scripted outcomes on the injected clock; no process, no network.

Used by the tests, the offline demo and as the always-failing first provider of the live chain.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from ..classify import status_class
from ..clock import Clock
from .base import ProviderFailure, Reply, parse_json_body


@dataclass(frozen=True)
class Ok:
    text: str = "ok"
    cost_usd: float | None = 0.0
    duration_s: float = 0.0


@dataclass(frozen=True)
class Http:
    """A non-200 status, optionally with Retry-After (seconds)."""

    status: int
    retry_after_s: float | None = None
    cost_usd: float | None = 0.0
    duration_s: float = 0.0


@dataclass(frozen=True)
class Body:
    """HTTP 200 with this raw body; it must parse as {"text": ...} to be an answer."""

    raw: str
    cost_usd: float | None = 0.0
    duration_s: float = 0.0


@dataclass(frozen=True)
class Timeout:
    duration_s: float = 30.0


@dataclass(frozen=True)
class Reset:
    duration_s: float = 0.0


Outcome = Ok | Http | Body | Timeout | Reset


class FakeProvider:
    """Plays `script` one outcome per attempt (the last one repeats), or asks `script(n)`."""

    def __init__(
        self,
        name: str,
        script: Sequence[Outcome] | Callable[[int], Outcome],
        clock: Clock,
        *,
        metered: bool = False,
        model: str = "fake-model",
    ):
        self.name = name
        self.script = script
        self.clock = clock
        self.metered = metered
        self.model = model
        self.prompts: list[str] = []
        self.spent_usd: list[float] = []  # cost of every attempt that ran, as the provider saw it
        self.started: list[float] = []  # clock.monotonic() at the start of each attempt

    @classmethod
    def always_failing(cls, name: str, clock: Clock, status: int = 503) -> FakeProvider:
        return cls(name, [Http(status)], clock)

    def _next(self) -> Outcome:
        n = len(self.prompts) - 1
        if callable(self.script):
            return self.script(n)
        return self.script[min(n, len(self.script) - 1)]

    def _pass(self, seconds: float) -> None:
        """Time the attempt takes: moved on a FakeClock, slept on a real one."""
        if seconds > 0:
            getattr(self.clock, "advance", self.clock.sleep)(seconds)

    def complete(self, prompt: str, *, system: str | None, timeout_s: float) -> Reply:
        self.prompts.append(prompt)
        self.started.append(self.clock.monotonic())
        out = self._next()
        if out.duration_s > timeout_s:
            self._pass(max(timeout_s, 0.0))
            self.spent_usd.append(getattr(out, "cost_usd", 0.0) or 0.0)
            raise ProviderFailure("timeout", detail="no answer within the call's time left")
        self._pass(out.duration_s)
        cost = getattr(out, "cost_usd", 0.0)
        self.spent_usd.append(cost or 0.0)
        if isinstance(out, Ok):
            return Reply(out.text, self.model, out.cost_usd)
        if isinstance(out, Http):
            raise ProviderFailure(
                status_class(out.status),
                status=out.status,
                retry_after_s=out.retry_after_s,
                cost_usd=out.cost_usd,
            )
        if isinstance(out, Body):
            data = parse_json_body(out.raw)
            if not isinstance(data.get("text"), str):
                raise ProviderFailure("bad_response", status=200, detail="no text field")
            return Reply(data["text"], self.model, out.cost_usd, raw=data)
        if isinstance(out, Timeout):
            raise ProviderFailure("timeout")
        raise ProviderFailure("connection", detail="connection reset")
