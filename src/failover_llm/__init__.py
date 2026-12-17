"""One call interface over several LLM providers: retries, failover, a hard spending limit."""

from .backoff import BackoffPolicy
from .breaker import CircuitBreaker
from .budget import Budget, BudgetExceeded, BudgetLocked, LedgerError
from .classify import Action, classify
from .client import (
    AllProvidersFailed,
    CallResult,
    DeadlineExceeded,
    FailoverClient,
    FailoverError,
    StopError,
)
from .clock import FakeClock, SystemClock
from .events import EventLog, scrub
from .providers.base import ProviderFailure, Reply

__version__ = "0.1.0"

__all__ = [
    "Action",
    "AllProvidersFailed",
    "BackoffPolicy",
    "Budget",
    "BudgetExceeded",
    "BudgetLocked",
    "CallResult",
    "CircuitBreaker",
    "DeadlineExceeded",
    "EventLog",
    "FailoverClient",
    "FailoverError",
    "FakeClock",
    "LedgerError",
    "ProviderFailure",
    "Reply",
    "StopError",
    "SystemClock",
    "classify",
    "scrub",
]
