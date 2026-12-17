from __future__ import annotations

import json

import pytest
from conftest import make_client

from failover_llm import AllProvidersFailed, Budget, BudgetExceeded, BudgetLocked
from failover_llm.budget import LedgerError
from failover_llm.providers.base import Reply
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


def test_a_seeded_rng_in_every_run_still_gets_new_ledger_ids(tmp_path, clock):
    import random

    from failover_llm import FailoverClient

    p = FakeProvider("paid", [Ok("x", cost_usd=0.05)], clock, metered=True)
    outcomes = []
    for _ in range(5):  # five runs (or workers) with the same seed on one ledger
        b = budget(tmp_path, clock, calls=2, usd=0.10)
        c = FailoverClient([p], clock=clock, budget=b, rng=random.Random(7))
        try:
            c.call("q", max_cost_usd=0.05)
            outcomes.append("answered")
        except BudgetExceeded:
            outcomes.append("refused")
    assert outcomes == ["answered"] * 2 + ["refused"] * 3
    assert len(p.prompts) == 2 and sum(p.spent_usd) <= 0.10
    assert (b.totals().calls, b.totals().committed_usd) == (2, 0.1)


def test_an_id_already_in_the_ledger_is_refused(tmp_path, clock):
    b = budget(tmp_path, clock)
    b.reserve(provider="p", call_id="same", attempt=1, max_cost_usd=0.1)
    with pytest.raises(LedgerError, match="already there"):
        b.reserve(provider="p", call_id="same", attempt=1, max_cost_usd=0.1)
    assert b.totals().calls == 1
    assert len((tmp_path / "ledger.jsonl").read_text().splitlines()) == 1


@pytest.mark.parametrize(
    "row", ['{"op": "reser', '{"op": "reserve"}', '["reserve"]', '{"op": "settle", "id": 1}']
)
def test_a_malformed_ledger_row_is_a_one_line_error_at_the_cli(tmp_path, monkeypatch, capsys, row):
    from failover_llm.cli import main
    from failover_llm.live import PAID_AUTH_VARS

    for name in PAID_AUTH_VARS:
        monkeypatch.delenv(name, raising=False)
    out = tmp_path / "live"
    out.mkdir()
    (out / "ledger.jsonl").write_text(row + "\n")
    argv = ["live-run", "--out", str(out), "--calls", "1", "--budget-calls", "1"]
    argv += ["--max-cost-usd", "0.1", "--budget-usd", "1", "--base-delay-s", "0"]
    argv += ["--model", "m"]
    monkeypatch.setenv("PATH", str(tmp_path / "no-bin"))  # no `claude` could start anyway
    assert main(argv) == 2
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "ledger row 1" in err and "Traceback" not in err


def test_a_binary_that_cannot_start_is_counted_but_booked_at_zero(tmp_path, clock):
    from failover_llm.providers.claude_cli import ClaudeCliProvider

    def runner(argv, **kw):
        raise FileNotFoundError(argv[0])

    cli = ClaudeCliProvider(runner=runner, workdir_factory=lambda: str(tmp_path))
    b = budget(tmp_path, clock)
    with pytest.raises(AllProvidersFailed):
        make_client(clock, [cli], budget=b).call("q", max_cost_usd=0.25)
    assert (b.totals().calls, b.totals().committed_usd, b.totals().open_reservations) == (1, 0, 0)


def test_a_busy_lock_at_settle_keeps_the_paid_answer_and_logs_it(tmp_path, clock):
    import fcntl

    ledger = tmp_path / "ledger.jsonl"
    held = []

    class Paid:
        name, model, metered = "paid", "m", True

        def complete(self, prompt, *, system, timeout_s):
            fh = ledger.open("a")
            fcntl.flock(fh, fcntl.LOCK_EX)  # another worker takes the lock while the call runs
            held.append(fh)
            return Reply("paid answer", "m", 0.01)

    b = budget(tmp_path, clock, lock_timeout_s=1.0)
    c = make_client(clock, [Paid()], budget=b)
    r = c.call("q", max_cost_usd=0.1)
    fcntl.flock(held[0], fcntl.LOCK_UN)
    held[0].close()
    assert (r.text, r.cost_usd) == ("paid answer", 0.1)  # booked at the estimate
    assert [(e["outcome"], e.get("settle_locked")) for e in c.events.events] == [("ok", True)]
    t = b.totals()
    assert (t.calls, t.committed_usd, t.open_reservations) == (1, 0.1, 1)
