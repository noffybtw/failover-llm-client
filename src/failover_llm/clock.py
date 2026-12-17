"""Time goes through a clock object, so every wait, deadline and cool-down is testable without
sleeping."""

from __future__ import annotations

import datetime as dt
import time
from typing import Protocol


class Clock(Protocol):
    def monotonic(self) -> float: ...

    def wall(self) -> float: ...

    def sleep(self, seconds: float) -> None: ...


class SystemClock:
    def monotonic(self) -> float:
        return time.monotonic()

    def wall(self) -> float:
        return time.time()

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)


FAKE_WALL_START = dt.datetime(2026, 12, 1, tzinfo=dt.UTC).timestamp()


class FakeClock:
    """Starts at monotonic 0 and a fixed wall time; `sleep` and `advance` move both, nothing
    waits."""

    def __init__(self, wall_start: float = FAKE_WALL_START):
        self.t = 0.0
        self.wall_start = wall_start
        self.slept: list[float] = []

    def monotonic(self) -> float:
        return self.t

    def wall(self) -> float:
        return self.wall_start + self.t

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.advance(seconds)

    def advance(self, seconds: float) -> None:
        if seconds < 0:
            raise ValueError("time does not go back")
        self.t += seconds


def iso(wall: float) -> str:
    """UTC ISO string (written to logs instead of a raw epoch number)."""
    return dt.datetime.fromtimestamp(wall, dt.UTC).isoformat(timespec="milliseconds")
