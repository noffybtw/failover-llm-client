from __future__ import annotations

import random

import pytest
from conftest import make_client

from failover_llm import AllProvidersFailed, BackoffPolicy, CircuitBreaker
from failover_llm.backoff import plan_wait
from failover_llm.providers.fake import FakeProvider, Http, Ok


def test_full_jitter_stays_inside_the_growing_window():
    p = BackoffPolicy(base_s=0.5, cap_s=4.0)
    rng = random.Random(3)
    for n, top in [(0, 0.5), (1, 1.0), (2, 2.0), (3, 4.0), (6, 4.0)]:
        waits = [p.jitter(n, rng) for _ in range(200)]
        assert min(waits) >= 0.0 and max(waits) <= top
        assert max(waits) > top * 0.8  # full jitter, not a fixed delay


def test_retry_after_wins_and_a_wait_reaching_the_deadline_is_refused():
    p, rng = BackoffPolicy(), random.Random(1)
    assert plan_wait(p, 0, 2.5, now=0.0, deadline=10.0, rng=rng) == 2.5
    assert plan_wait(p, 0, 10.0, now=0.0, deadline=10.0, rng=rng) is None
    assert plan_wait(p, 0, 120.0, now=5.0, deadline=30.0, rng=rng) is None


def test_retry_after_past_the_deadline_fails_over_without_waiting(clock):
    p1 = FakeProvider("p1", [Http(429, retry_after_s=120.0)], clock)
    p2 = FakeProvider("p2", [Ok("two")], clock)
    r = make_client(clock, [p1, p2], deadline_s=30.0).call("q", max_cost_usd=0.0)
    assert (r.provider, r.waited_s, len(p1.prompts)) == ("p2", 0.0, 1)
    assert clock.slept == []


def test_breaker_opens_after_threshold_and_half_opens_after_cooldown(clock):
    b = CircuitBreaker(clock, failure_threshold=2, cooldown_s=10.0)
    b.record_failure()
    assert b.allow()
    b.record_failure()
    assert not b.allow()
    clock.advance(9.9)
    assert not b.allow()
    clock.advance(0.1)
    assert b.allow() and b.state == "half_open"
    b.record_failure()  # the trial failed: open again for a full cool-down
    assert not b.allow()
    clock.advance(10.0)
    assert b.allow()
    b.record_success()
    assert b.state == "closed" and b.failures == 0


def test_open_circuit_skips_the_provider_on_the_next_calls(clock):
    p1 = FakeProvider("p1", [Http(503)], clock)
    p2 = FakeProvider("p2", [Ok("two")], clock)
    c = make_client(clock, [p1, p2], breaker_threshold=3, breaker_cooldown_s=30.0)
    for _ in range(3):
        assert c.call("q", max_cost_usd=0.0).provider == "p2"
    assert len(p1.prompts) == 3  # three failures in the first call, then skipped
    skipped = [e for e in c.events.events if e["outcome"] == "skipped"]
    assert [e["provider"] for e in skipped] == ["p1", "p1"]
    clock.advance(30.0)
    c.call("q", max_cost_usd=0.0)
    assert len(p1.prompts) == 4  # one trial after the cool-down


def test_breaker_open_on_every_provider_means_no_attempt(clock):
    p1 = FakeProvider("p1", [Http(503)], clock)
    c = make_client(clock, [p1], breaker_threshold=1)
    with pytest.raises(AllProvidersFailed):
        c.call("q", max_cost_usd=0.0)
    n = len(p1.prompts)
    with pytest.raises(AllProvidersFailed):
        c.call("q", max_cost_usd=0.0)
    assert len(p1.prompts) == n == 1


def test_full_jitter_draws_from_zero_to_the_top_of_the_window():
    class Recorder:
        def __init__(self):
            self.calls = []

        def uniform(self, a, b):
            self.calls.append((a, b))
            return 0.123

    p, rng = BackoffPolicy(base_s=0.5, cap_s=4.0), Recorder()
    assert [p.jitter(n, rng) for n in (0, 1, 2, 3, 6)] == [0.123] * 5
    assert rng.calls == [(0.0, 0.5), (0.0, 1.0), (0.0, 2.0), (0.0, 4.0), (0.0, 4.0)]
