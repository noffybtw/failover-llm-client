from __future__ import annotations

import json
import random
from pathlib import Path

import pytest
from hypothesis import settings

from failover_llm import BackoffPolicy, EventLog, FailoverClient, FakeClock

ROOT = Path(__file__).resolve().parents[1]
CAPTURED = Path(__file__).parent / "fixtures" / "captured"
BAD = Path(__file__).parent / "bad_samples"

# No example database (it stores absolute paths) and the same examples on every run.
settings.register_profile("repo", database=None, derandomize=True, deadline=None, max_examples=150)
settings.load_profile("repo")


def load_captured(name: str) -> dict:
    return json.loads((CAPTURED / name).read_text())


def make_client(clock, providers, **kw) -> FailoverClient:
    kw.setdefault("policy", BackoffPolicy(base_s=0.5, cap_s=8.0, max_attempts=3))
    kw.setdefault("events", EventLog(clock))
    kw.setdefault("rng", random.Random(1))
    return FailoverClient(providers, clock=clock, **kw)


@pytest.fixture
def clock():
    return FakeClock()
