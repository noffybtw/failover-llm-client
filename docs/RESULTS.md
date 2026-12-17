# Results
Every number in README.md comes from a row below. Raw output of each run is in results/<run-id>/.

| ID | Metric | Value | Unit | Command | Date (UTC) | Environment | Commit | Raw |
|----|--------|-------|------|---------|------------|-------------|--------|-----|
| R1 | tests passed (one skipped: the pin of the scenario raw files, which came in the next commit) | 125 | tests | `pytest -p no:cacheprovider` | 2026-12-17 | E1 | ef9eda1 | results/20261217-tests/pytest.txt |
| R2 | failover scenarios on a fake clock that behave as expected | 11/11 | scenarios | `python -m failover_llm scenarios --out results/20261217-scenarios` | 2026-12-17 | E1 | ef9eda1 | results/20261217-scenarios/summary.json |
| R3 | tests passed after the review fixes (one skipped: the pin of the scenario raw files of this code, which came in the next commit) | 153 | tests | `pytest -p no:cacheprovider` | 2026-12-17 | E1 | 70c40e6 | results/20261217-fix-tests/pytest.txt |
| R4 | failover scenarios on a fake clock that behave as expected, after the review fixes | 11/11 | scenarios | `python -m failover_llm scenarios --out results/20261217-fix-scenarios` | 2026-12-17 | E1 | 70c40e6 | results/20261217-fix-scenarios/summary.json |
| R5 | calls answered, of the ten calls of the first command | 10/10 | calls | `python -m failover_llm live-run --out results/live --calls 10 --budget-calls 10 --max-cost-usd 0.25 --budget-usd 2.5 --model claude-sonnet-5-5` | 2026-12-17 | E2 | 2a54b8f | results/live/summary.json |
| R6 | answered calls that were answered by claude-cli (the fake provider always failed) | 10/10 | calls | `python -m failover_llm live-run --out results/live --calls 10 --budget-calls 10 --max-cost-usd 0.25 --budget-usd 2.5 --model claude-sonnet-5-5` | 2026-12-17 | E2 | 2a54b8f | results/live/summary.json |
| R7 | counted claude-cli attempts, of the cap | 10/10 | attempts | `python -m failover_llm live-run --out results/live --calls 10 --budget-calls 10 --max-cost-usd 0.25 --budget-usd 2.5 --model claude-sonnet-5-5` | 2026-12-17 | E2 | 2a54b8f | results/live/summary.json |
| R8 | calls refused by the budget: the over-the-cap command, refused by the ledger, no claude process started, exit 1 | 1 | calls | `python -m failover_llm live-run --out results/live --calls 1 --budget-calls 10 --max-cost-usd 0.25 --budget-usd 2.5 --model claude-sonnet-5-5` | 2026-12-17 | E2 | 2a54b8f | results/live/summary.json |
| R9 | ledger total equals the sum of the costs the CLI reported in its envelopes | yes | yes/no | `python -m failover_llm live-run --out results/live --calls 10 --budget-calls 10 --max-cost-usd 0.25 --budget-usd 2.5 --model claude-sonnet-5-5` | 2026-12-17 | E2 | 2a54b8f | results/live/summary.json |
| R10 | ledger total, API-equivalent figure reported by the CLI; not money paid | 0.025711 | USD | `python -m failover_llm live-run --out results/live --calls 10 --budget-calls 10 --max-cost-usd 0.25 --budget-usd 2.5 --model claude-sonnet-5-5` | 2026-12-17 | E2 | 2a54b8f | results/live/summary.json |
| R11 | failover latency per call, median: call start to the start of the first claude-cli attempt | 0.004887 | s | `python -m failover_llm live-run --out results/live --calls 10 --budget-calls 10 --max-cost-usd 0.25 --budget-usd 2.5 --model claude-sonnet-5-5` | 2026-12-17 | E2 | 2a54b8f | results/live/summary.json |
| R12 | failover latency per call, maximum (the first call) | 0.436777 | s | `python -m failover_llm live-run --out results/live --calls 10 --budget-calls 10 --max-cost-usd 0.25 --budget-usd 2.5 --model claude-sonnet-5-5` | 2026-12-17 | E2 | 2a54b8f | results/live/summary.json |
| R13 | tests passed on the commit that imported the live run | 159 | tests | `pytest -p no:cacheprovider` | 2026-12-17 | E1 | ed1b001 | results/20261217-live-tests/pytest.txt |

Both rows ran in a fresh `git clone --no-local` of the code commit, as a separate sandbox user, in a venv
installed offline from a local wheel directory. The scenario table is results/20261217-scenarios/scenarios.md.
R3 and R4 ran the same way on the fix commit; its scenario table is results/20261217-fix-scenarios/scenarios.md
(call ids are numbered per scenario since that commit and no longer drawn from the jitter RNG, so the waits differ
from R2's run while every scenario behaves the same).

R5 to R12 are the live run of docs/LIVE.md (part two): one run on 2026-12-17, the code of commit 2a54b8f, in a fresh
`git clone --no-local` of it. The two commands of docs/LIVE.md ran in that clone; its five data files were copied
unchanged into results/live/ (`cp -a`, `cmp` identical), next to results/live/run-log.txt (the command output;
times in it are UTC). The values are copied from results/live/summary.json by a script, which the committed
calls, events, ledger and envelope files reproduce byte for byte (a test checks that). The failover latency rows
are the 10 per-call values of that one run: the first call paid the fake provider's retry
wait, and 8 later attempts on the fake were skipped because its circuit was open. One run, no spread. R1 to R4 are unchanged. R13 ran like R1 and R3, in a fresh `git clone --no-local` of ed1b001 (the commit that imported the live run), offline, in a venv from a local wheel directory.

## Environments
E1: Linux x86_64, 6 vCPU, 11 GB RAM, Python 3.12.3, deps from requirements.lock; no LLM call, no network
E2: same host class as E1, Python 3.12.3, Claude Code CLI 2.1.318, `claude-sonnet-5-5` through the subscription (not the paid API), network on; run on 2026-12-17 from 20:05:20 UTC

## Live-call budget
Cap for this repo: 10 calls (counted claude-cli attempts). Used: 10 of 10 counted claude-cli attempts (run id: results/live, one run on 2026-12-17; each of the ten calls started the CLI once, no retry of a claude-cli attempt); the eleventh call, the over-the-cap command, was refused by the ledger and started no claude process (1 refused). Provider: `claude -p --model claude-sonnet-5-5 --output-format json`, subscription.
Calls that failed or were retried count toward the cap.
