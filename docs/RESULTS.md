# Results
Every number in README.md comes from a row below. Raw output of each run is in results/<run-id>/.

| ID | Metric | Value | Unit | Command | Date (UTC) | Environment | Commit | Raw |
|----|--------|-------|------|---------|------------|-------------|--------|-----|

Live numbers: part two, not run yet (docs/LIVE.md).

## Environments
E1: Linux x86_64, 6 vCPU, 11 GB RAM, Python 3.12.3, deps from requirements.lock; no LLM call, no network

## Live-call budget
Cap for this repo: 10 calls (counted claude-cli attempts). Used: 0 (run ids: none; part two not run yet). Provider: `claude -p --model claude-sonnet-5-5 --output-format json`, subscription.
Calls that failed or were retried count toward the cap.
