"""The card's three properties, for any sequence of provider outcomes (hypothesis)."""

from __future__ import annotations

import contextlib
import random

from conftest import make_client
from hypothesis import given
from hypothesis import strategies as st

from failover_llm import Budget, BudgetExceeded, EventLog, FailoverError, FakeClock
from failover_llm.providers.fake import Body, FakeProvider, Http, Ok, Reset, Timeout

ESTIMATE = 0.05
STATUSES = [429, 500, 503, 529, 408, 401, 403, 404, 400, 422]

cost = st.integers(0, 50).map(lambda c: c / 1000)  # never above the caller's estimate
outcome = st.one_of(
    st.builds(Ok, text=st.just("ok"), cost_usd=cost, duration_s=st.floats(0, 40)),
    st.builds(
        Http,
        status=st.sampled_from(STATUSES),
        retry_after_s=st.one_of(st.none(), st.floats(0, 200)),
        cost_usd=cost,
        duration_s=st.floats(0, 5),
    ),
    st.builds(Body, raw=st.just('{"text": "cut'), cost_usd=cost),
    st.builds(Timeout, duration_s=st.floats(0, 100)),
    st.builds(Reset),
)
chains = st.lists(st.lists(outcome, min_size=1, max_size=6), min_size=1, max_size=3)


def run(tmp_path, chain, calls, limit_usd, max_calls, deadline_s, seed):
    clock = FakeClock()
    providers = [
        FakeProvider(f"p{i}", script, clock, metered=True) for i, script in enumerate(chain)
    ]
    budget = Budget(
        tmp_path / "ledger.jsonl", max_calls=max_calls, max_cost_usd=limit_usd, clock=clock
    )
    client = make_client(
        clock,
        providers,
        budget=budget,
        events=EventLog(clock),
        deadline_s=deadline_s,
        rng=random.Random(seed),
    )
    spans = []
    for _ in range(calls):
        start = clock.monotonic()
        before = {p.name: len(p.started) for p in providers}
        with contextlib.suppress(FailoverError, BudgetExceeded):
            client.call("q", max_cost_usd=ESTIMATE)
        spans.append(clock.monotonic() - start)
        late = [
            t for p in providers for t in p.started[before[p.name] :] if t >= start + deadline_s
        ]
        assert late == [], "an attempt started at or after the deadline"
    return providers, budget, client.events.events, spans


@given(
    chain=chains,
    calls=st.integers(1, 4),
    limit=st.integers(0, 400).map(lambda c: c / 1000),
    max_calls=st.integers(0, 12),
    seed=st.integers(0, 9),
)
def test_property_total_spend_never_passes_the_limit(
    tmp_path_factory, chain, calls, limit, max_calls, seed
):
    tmp = tmp_path_factory.mktemp("spend")
    providers, budget, _, _ = run(tmp, chain, calls, limit, max_calls, 60.0, seed)
    spent = sum(sum(p.spent_usd) for p in providers)
    assert spent <= limit + 1e-9
    assert budget.totals().committed_usd <= limit
    assert sum(len(p.prompts) for p in providers) <= max_calls
    assert budget.totals().calls <= max_calls


@given(chain=chains, calls=st.integers(1, 3), deadline=st.floats(1, 120), seed=st.integers(0, 9))
def test_property_waits_never_exceed_the_deadline(tmp_path_factory, chain, calls, deadline, seed):
    tmp = tmp_path_factory.mktemp("wait")
    _, _, events, spans = run(tmp, chain, calls, 100.0, 1000, deadline, seed)
    waits: dict[str, float] = {}
    for e in events:
        waits[e["call_id"]] = waits.get(e["call_id"], 0.0) + e["wait_s"]
    assert all(w <= deadline for w in waits.values())
    assert all(s <= deadline + 1e-6 for s in spans)


@given(chain=chains, calls=st.integers(1, 3), seed=st.integers(0, 9))
def test_property_a_stop_class_error_is_never_sent_to_a_second_provider(
    tmp_path_factory, chain, calls, seed
):
    tmp = tmp_path_factory.mktemp("stop")
    _, _, events, _ = run(tmp, chain, calls, 100.0, 1000, 60.0, seed)
    by_call: dict[str, list[dict]] = {}
    for e in events:
        by_call.setdefault(e["call_id"], []).append(e)
    for rows in by_call.values():
        stops = [i for i, e in enumerate(rows) if e["error_class"] == "invalid_request"]
        if stops:
            assert stops == [len(rows) - 1], [(e["provider"], e["error_class"]) for e in rows]
            assert rows[-1]["outcome"] == "stop"
