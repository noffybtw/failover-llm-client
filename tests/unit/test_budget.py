from __future__ import annotations

import json

import pytest
from conftest import make_client

from failover_llm import Budget, BudgetExceeded, BudgetLocked
from failover_llm.providers.fake import FakeProvider, Http, Ok


def budget(tmp_path, clock, calls=10, usd=1.0, **kw):
    return Budget(tmp_path / "ledger.jsonl", max_calls=calls, max_cost_usd=usd, clock=clock, **kw)


def test_reserve_then_settle_books_the_actual_cost(tmp_path, clock):
    b = budget(tmp_path, clock)
    t = b.reserve(provider="p", call_id="abc", attempt=1, max_cost_usd=0.2)
    assert b.totals().committed_usd == 0.2 and b.totals().open_reservations == 1
    assert b.settle(t, 0.05) == 0.05
    assert (b.totals().calls, b.totals().committed_usd, b.totals().open_reservations) == (
        1,
        0.05,
        0,
    )


def test_unknown_cost_keeps_the_estimate_and_over_estimate_is_flagged(tmp_path, clock):
    b = budget(tmp_path, clock)
    b.settle(b.reserve(provider="p", call_id="a", attempt=1, max_cost_usd=0.2), None)
    b.settle(b.reserve(provider="p", call_id="b", attempt=1, max_cost_usd=0.1), 0.3)
    rows = [json.loads(x) for x in (tmp_path / "ledger.jsonl").read_text().splitlines()]
    settles = [r for r in rows if r["op"] == "settle"]
    assert [s["cost_usd"] for s in settles] == [0.2, 0.3]
    assert settles[0]["cost_known"] is False and settles[1]["over_estimate"] is True


def test_refused_on_cost_and_on_call_cap(tmp_path, clock):
    b = budget(tmp_path, clock, calls=2, usd=0.3)
    b.settle(b.reserve(provider="p", call_id="a", attempt=1, max_cost_usd=0.1), 0.1)
    with pytest.raises(BudgetExceeded, match="cost limit"):
        b.reserve(provider="p", call_id="b", attempt=1, max_cost_usd=0.25)
    b.reserve(provider="p", call_id="c", attempt=1, max_cost_usd=0.2)  # exactly the limit: allowed
    with pytest.raises(BudgetExceeded, match="call cap"):
        b.reserve(provider="p", call_id="d", attempt=1, max_cost_usd=0.0)


def test_sums_are_exact_in_micro_dollars(tmp_path, clock):
    b = budget(tmp_path, clock, calls=3, usd=0.3)
    for i in range(3):
        b.settle(b.reserve(provider="p", call_id=f"c{i}", attempt=1, max_cost_usd=0.1), 0.1)
    assert b.totals().committed_usd == 0.3  # 0.1 + 0.1 + 0.1 != 0.3 in floats


def test_metered_call_is_refused_before_it_starts(tmp_path, clock):
    p = FakeProvider("paid", [Ok("x", cost_usd=0.01)], clock, metered=True)
    c = make_client(clock, [p], budget=budget(tmp_path, clock, usd=0.05))
    with pytest.raises(BudgetExceeded):
        c.call("q", max_cost_usd=0.06)
    assert p.prompts == []
    assert [(e["provider"], e["outcome"]) for e in c.events.events] == [("paid", "refused")]


def test_every_retry_is_reserved_and_booked(tmp_path, clock):
    p = FakeProvider(
        "paid", [Http(503, cost_usd=0.01), Ok("x", cost_usd=0.02)], clock, metered=True
    )
    b = budget(tmp_path, clock)
    r = make_client(clock, [p], budget=b).call("q", max_cost_usd=0.05)
    assert (r.attempts, r.cost_usd, b.totals().calls, b.totals().committed_usd) == (
        2,
        0.03,
        2,
        0.03,
    )


def test_every_attempt_of_a_call_has_its_own_ledger_row(tmp_path, clock):
    p1 = FakeProvider("p1", [Http(401, cost_usd=0.01)], clock, metered=True)
    p2 = FakeProvider("p2", [Ok("x", cost_usd=0.02)], clock, metered=True)
    b = budget(tmp_path, clock, calls=2)
    make_client(clock, [p1, p2], budget=b).call("q", max_cost_usd=0.05)
    rows = [json.loads(x) for x in (tmp_path / "ledger.jsonl").read_text().splitlines()]
    ids = [r["id"] for r in rows if r["op"] == "reserve"]
    assert len(ids) == len(set(ids)) == 2
    assert (b.totals().calls, b.totals().committed_usd) == (2, 0.03)
    with pytest.raises(BudgetExceeded):  # the cap of two is used up by the two attempts
        make_client(clock, [p2], budget=b).call("q", max_cost_usd=0.05)


def test_unmetered_provider_is_not_counted(tmp_path, clock):
    free = FakeProvider("free", [Http(503)], clock)
    paid = FakeProvider("paid", [Ok("x", cost_usd=0.02)], clock, metered=True)
    b = budget(tmp_path, clock, calls=1)
    make_client(clock, [free, paid], budget=b).call("q", max_cost_usd=0.05)
    assert b.totals().calls == 1 and len(free.prompts) == 3


def test_lock_held_by_another_open_file_times_out_on_the_fake_clock(tmp_path, clock):
    import fcntl

    b = budget(tmp_path, clock, lock_timeout_s=2.0, poll_s=0.5)
    (tmp_path / "ledger.jsonl").touch()
    with (tmp_path / "ledger.jsonl").open("a") as other:
        fcntl.flock(other, fcntl.LOCK_EX)
        with pytest.raises(BudgetLocked):
            b.reserve(provider="p", call_id="a", attempt=1, max_cost_usd=0.1)
        fcntl.flock(other, fcntl.LOCK_UN)
    assert clock.slept == [0.5] * 4
    b.reserve(provider="p", call_id="a", attempt=1, max_cost_usd=0.1)
