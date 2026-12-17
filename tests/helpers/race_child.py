"""One side of the two-process budget race: argv = ledger, ready file, go file, out file.

The budget's read step is slowed down (a real half-second sleep while holding the lock), so a
missing lock would let both processes read an empty ledger. With the lock the result does not
depend on timing: the second process waits, then sees the first reservation and is refused.
"""

import sys
import time
from pathlib import Path

from failover_llm import Budget, BudgetExceeded, FailoverClient, SystemClock
from failover_llm.providers.fake import FakeProvider, Ok

ledger, ready, go, out = (Path(a) for a in sys.argv[1:5])


class SlowBudget(Budget):
    def _read_entries(self, fh):
        entries = super()._read_entries(fh)
        time.sleep(0.5)
        return entries


clock = SystemClock()
provider = FakeProvider("paid", [Ok("answer", cost_usd=0.03)], clock, metered=True)
budget = SlowBudget(ledger, max_calls=10, max_cost_usd=0.05, clock=clock, lock_timeout_s=30.0)
client = FailoverClient([provider], clock=clock, budget=budget)
ready.touch()
end = time.monotonic() + 60
while not go.exists() and time.monotonic() < end:
    time.sleep(0.005)
try:
    client.call("q", max_cost_usd=0.04)
    out.write_text("proceeded")
except BudgetExceeded:
    out.write_text("refused")
