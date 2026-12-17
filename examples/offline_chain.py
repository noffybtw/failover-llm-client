"""Offline example: a chain of two fake providers, a ledger with a cost limit, an attempt log.

Run from a clone: `python examples/offline_chain.py` (no network, no key, no LLM).
"""

import tempfile
from pathlib import Path

from failover_llm import Budget, BudgetExceeded, EventLog, FailoverClient, FakeClock, StopError
from failover_llm.providers.fake import FakeProvider, Http, Ok

work = Path(tempfile.mkdtemp(prefix="flc-example-"))  # left in place
clock = FakeClock()
primary = FakeProvider(
    "primary", [Http(503), Http(429, retry_after_s=2.0), Ok("from primary")], clock
)
backup = FakeProvider("backup", [Ok("from backup", cost_usd=0.002)], clock, metered=True)
client = FailoverClient(
    [primary, backup],
    clock=clock,
    budget=Budget(work / "ledger.jsonl", max_calls=2, max_cost_usd=0.01, clock=clock),
    events=EventLog(clock, work / "events.jsonl"),
)

print("call 1:", client.call("hello", max_cost_usd=0.004).text)  # primary after two retries
primary.script = [Http(400)]
try:
    client.call("a request the provider rejects", max_cost_usd=0.004)
except StopError as exc:
    print("call 2: stopped, backup not asked:", exc)
primary.script = [Http(401)]
for n in (3, 4, 5):
    try:
        print(f"call {n}:", client.call("hello", max_cost_usd=0.004).text)
    except BudgetExceeded as exc:
        print(f"call {n}: refused before it started:", exc)
print("attempt log:", work / "events.jsonl")
