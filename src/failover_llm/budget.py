"""Hard spending limit: a ledger file of counted attempts and their cost, shared across processes.

Every metered attempt is reserved BEFORE it starts, at the caller's worst-case cost estimate, under
an exclusive `flock` around read, check and append. If the reservation would pass the call cap or
the cost limit, the attempt is refused and never made. After the attempt the actual cost is
appended; until then (or if the process dies, or the provider reports no cost) the reservation
counts at its estimate. Amounts are integer micro-dollars inside, so sums are exact.
"""

from __future__ import annotations

import fcntl
import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from .clock import Clock, iso

MICROS = 1_000_000


class BudgetExceeded(Exception):
    """The attempt would pass the call cap or the cost limit; it was not made."""


class BudgetLocked(Exception):
    """The ledger lock was not free within lock_timeout_s; the attempt was not made."""


def to_micros(usd: float) -> int:
    if usd < 0:
        raise ValueError("cost cannot be negative")
    return round(usd * MICROS)


def to_usd(micros: int) -> float:
    return round(micros / MICROS, 6)


@dataclass(frozen=True)
class Ticket:
    entry_id: str
    max_micros: int


@dataclass(frozen=True)
class Totals:
    calls: int
    committed_micros: int  # settled costs + open reservations at their estimate
    open_reservations: int

    @property
    def committed_usd(self) -> float:
        return to_usd(self.committed_micros)


def totals_of(entries: list[dict[str, Any]]) -> Totals:
    reserved: dict[str, int] = {}
    settled: dict[str, int] = {}
    for e in entries:
        if e.get("op") == "reserve":
            reserved[e["id"]] = to_micros(e["max_cost_usd"])
        elif e.get("op") == "settle":
            settled[e["id"]] = to_micros(e["cost_usd"])
    committed = sum(settled.get(k, v) for k, v in reserved.items())
    return Totals(len(reserved), committed, sum(1 for k in reserved if k not in settled))


class Budget:
    def __init__(
        self,
        path: Path,
        *,
        max_calls: int,
        max_cost_usd: float,
        clock: Clock,
        lock_timeout_s: float = 10.0,
        poll_s: float = 0.05,
    ):
        if max_calls < 0:
            raise ValueError("max_calls cannot be negative")
        self.path = Path(path)
        self.max_calls = max_calls
        self.max_micros = to_micros(max_cost_usd)
        self.clock = clock
        self.lock_timeout_s = lock_timeout_s
        self.poll_s = poll_s

    @contextmanager
    def _locked(self) -> Iterator[IO[str]]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a+", encoding="utf-8") as fh:
            start = self.clock.monotonic()
            while True:
                try:
                    fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if self.clock.monotonic() - start >= self.lock_timeout_s:
                        raise BudgetLocked(
                            f"ledger lock busy for {self.lock_timeout_s} s"
                        ) from None
                    self.clock.sleep(self.poll_s)
            try:
                yield fh
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)

    def _read_entries(self, fh: IO[str]) -> list[dict[str, Any]]:
        fh.seek(0)
        return [json.loads(line) for line in fh if line.strip()]

    def _append(self, fh: IO[str], entry: dict[str, Any]) -> None:
        fh.seek(0, 2)
        fh.write(json.dumps(entry, sort_keys=True) + "\n")
        fh.flush()

    def reserve(self, *, provider: str, call_id: str, attempt: int, max_cost_usd: float) -> Ticket:
        """`attempt` numbers the attempts of one call across all providers (ids must not repeat)."""
        want = to_micros(max_cost_usd)
        entry_id = f"{call_id}-{attempt}"
        with self._locked() as fh:
            t = totals_of(self._read_entries(fh))
            if t.calls + 1 > self.max_calls:
                raise BudgetExceeded(f"call cap {self.max_calls} reached ({t.calls} counted)")
            if t.committed_micros + want > self.max_micros:
                raise BudgetExceeded(
                    f"cost limit {to_usd(self.max_micros)} USD: {t.committed_usd} committed"
                    f" + {to_usd(want)} worst case would pass it"
                )
            self._append(
                fh,
                {
                    "op": "reserve",
                    "id": entry_id,
                    "provider": provider,
                    "max_cost_usd": to_usd(want),
                    "ts": iso(self.clock.wall()),
                },
            )
        return Ticket(entry_id, want)

    def settle(self, ticket: Ticket, cost_usd: float | None) -> float:
        """Append the actual cost; an unknown cost keeps the estimate. Returns what was booked."""
        booked = ticket.max_micros if cost_usd is None else to_micros(cost_usd)
        entry = {
            "op": "settle",
            "id": ticket.entry_id,
            "cost_usd": to_usd(booked),
            "cost_known": cost_usd is not None,
            "ts": iso(self.clock.wall()),
        }
        if booked > ticket.max_micros:
            entry["over_estimate"] = True
        with self._locked() as fh:
            self._append(fh, entry)
        return to_usd(booked)

    def totals(self) -> Totals:
        if not self.path.is_file():
            return Totals(0, 0, 0)
        with self._locked() as fh:
            return totals_of(self._read_entries(fh))
