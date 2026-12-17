# Results
Every number in README.md comes from a row below. Raw output of each run is in results/<run-id>/.

| ID | Metric | Value | Unit | Command | Date (UTC) | Environment | Commit | Raw |
|----|--------|-------|------|---------|------------|-------------|--------|-----|
| R1 | tests passed (one skipped: the pin of the scenario raw files, which came in the next commit) | 125 | tests | `pytest -p no:cacheprovider` | 2026-12-17 | E1 | ef9eda1 | results/20261217-tests/pytest.txt |
| R2 | failover scenarios on a fake clock that behave as expected | 11/11 | scenarios | `python -m failover_llm scenarios --out results/20261217-scenarios` | 2026-12-17 | E1 | ef9eda1 | results/20261217-scenarios/summary.json |

Both rows ran in a fresh `git clone --no-local` of the code commit, as a separate sandbox user, in a venv
installed offline from a local wheel directory. The scenario table is results/20261217-scenarios/scenarios.md.

Live numbers: part two, not run yet (docs/LIVE.md).

## Environments
E1: Linux x86_64, 6 vCPU, 11 GB RAM, Python 3.12.3, deps from requirements.lock; no LLM call, no network

## Live-call budget
Cap for this repo: 10 calls (counted claude-cli attempts). Used: 0 (run ids: none; part two not run yet). Provider: `claude -p --model claude-sonnet-5-5 --output-format json`, subscription.
Calls that failed or were retried count toward the cap.
