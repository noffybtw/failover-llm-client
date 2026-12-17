from __future__ import annotations

import json

import pytest
from conftest import make_client

from failover_llm import AllProvidersFailed, Budget, DeadlineExceeded, EventLog
from failover_llm.providers.base import Reply
from failover_llm.providers.fake import FakeProvider, Http, Ok, Reset, Timeout


def test_first_provider_answers(clock):
    p1 = FakeProvider("p1", [Ok("one")], clock)
    p2 = FakeProvider("p2", [Ok("two")], clock)
    r = make_client(clock, [p1, p2]).call("q", max_cost_usd=0.0)
    assert (r.text, r.provider, r.attempts, p2.prompts) == ("one", "p1", 1, [])


@pytest.mark.parametrize("outcome", [Http(429), Http(500), Http(529), Timeout(1.0), Reset()])
def test_retry_class_errors_are_retried_on_the_same_provider(clock, outcome):
    p1 = FakeProvider("p1", [outcome, Ok("one")], clock)
    p2 = FakeProvider("p2", [Ok("two")], clock)
    r = make_client(clock, [p1, p2]).call("q", max_cost_usd=0.0)
    assert (r.provider, len(p1.prompts), p2.prompts) == ("p1", 2, [])


@pytest.mark.parametrize("status", [401, 403, 404])
def test_failover_class_errors_move_on_at_once(clock, status):
    p1 = FakeProvider("p1", [Http(status)], clock)
    p2 = FakeProvider("p2", [Ok("two")], clock)
    r = make_client(clock, [p1, p2]).call("q", max_cost_usd=0.0)
    assert (r.provider, len(p1.prompts), r.waited_s) == ("p2", 1, 0.0)


def test_retries_exhausted_then_failover_then_all_failed(clock):
    p1 = FakeProvider("p1", [Http(503)], clock)
    p2 = FakeProvider("p2", [Http(502)], clock)
    with pytest.raises(AllProvidersFailed) as e:
        make_client(clock, [p1, p2], breaker_threshold=10).call("q", max_cost_usd=0.0)
    assert len(p1.prompts) == 3 and len(p2.prompts) == 3
    assert e.value.failure.status == 502


def test_provider_gets_the_time_left_and_deadline_stops_the_call(clock):
    seen = []

    class Slow:
        name, model, metered = "slow", "m", False

        def complete(self, prompt, *, system, timeout_s):
            seen.append(timeout_s)
            clock.advance(timeout_s)
            raise __import__("failover_llm").ProviderFailure("timeout")

    with pytest.raises(DeadlineExceeded):
        make_client(clock, [Slow(), FakeProvider("p2", [Ok()], clock)], deadline_s=12.0).call(
            "q", max_cost_usd=0.0
        )
    assert seen == [12.0] and clock.monotonic() == 12.0


def test_provider_bug_is_a_failover_not_a_crash(clock):
    class Broken:
        name, model, metered = "broken", "m", False

        def complete(self, prompt, *, system, timeout_s):
            raise KeyError("bug")

    r = make_client(clock, [Broken(), FakeProvider("p2", [Ok("two")], clock)]).call(
        "q", max_cost_usd=0.0
    )
    assert r.provider == "p2"


def test_reply_without_text_is_never_returned(clock):
    class NoText:
        name, model, metered = "notext", "m", False

        def complete(self, prompt, *, system, timeout_s):
            return Reply(None, "m", 0.0)  # type: ignore[arg-type]

    r = make_client(clock, [NoText(), FakeProvider("p2", [Ok("two")], clock)]).call(
        "q", max_cost_usd=0.0
    )
    assert r.text == "two"


def test_one_event_per_attempt_with_the_documented_fields(tmp_path, clock):
    log = EventLog(clock, tmp_path / "events.jsonl")
    p1 = FakeProvider("p1", [Http(429, retry_after_s=1.5, cost_usd=0.01)], clock, metered=True)
    p2 = FakeProvider("p2", [Ok("two", cost_usd=0.02)], clock, metered=True)
    b = Budget(tmp_path / "ledger.jsonl", max_calls=10, max_cost_usd=1.0, clock=clock)
    r = make_client(clock, [p1, p2], events=log, budget=b).call("q", max_cost_usd=0.1)
    rows = [json.loads(x) for x in (tmp_path / "events.jsonl").read_text().splitlines()]
    assert [(e["provider"], e["attempt"], e["error_class"], e["outcome"]) for e in rows] == [
        ("p1", 1, "rate_limited", "retry"),
        ("p1", 2, "rate_limited", "retry"),
        ("p1", 3, "rate_limited", "failover"),
        ("p2", 1, "ok", "ok"),
    ]
    for e in rows:
        assert {
            "call_id",
            "provider",
            "attempt",
            "error_class",
            "wait_s",
            "cost_usd",
            "outcome",
        } <= set(e)
    assert [e["wait_s"] for e in rows] == [1.5, 1.5, 0.0, 0.0]
    assert (
        round(sum(e["cost_usd"] for e in rows), 6) == r.cost_usd == b.totals().committed_usd == 0.05
    )


def test_system_prompt_reaches_the_provider(clock):
    got = []

    class Spy:
        name, model, metered = "spy", "m", False

        def complete(self, prompt, *, system, timeout_s):
            got.append((prompt, system))
            return Reply("ok", "m", 0.0)

    make_client(clock, [Spy()]).call("hello", system="be brief", max_cost_usd=0.0)
    assert got == [("hello", "be brief")]


def test_constructor_refuses_empty_or_duplicate_chains(clock):
    with pytest.raises(ValueError):
        make_client(clock, [])
    with pytest.raises(ValueError):
        make_client(clock, [FakeProvider("a", [Ok()], clock), FakeProvider("a", [Ok()], clock)])
