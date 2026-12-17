| Scenario | Outcome per call | Attempts per provider | Waited s | Elapsed s | As expected |
|---|---|---|---|---|---|
| ok-first | answer from p1 | p1 1, p2 0 | 0.0 | 0.0 | yes |
| 429-retry-after | answer from p1 | p1 2, p2 0 | 2.0 | 2.0 | yes |
| 503-retries-then-failover | answer from p2 | p1 3, p2 1 | 0.832458 | 0.832458 | yes |
| 401-fails-over-at-once | answer from p2 | p1 1, p2 1 | 0.0 | 0.0 | yes |
| 400-stops-no-failover | StopError | p1 1, p2 0 | 0.0 | 0.0 | yes |
| truncated-200-one-retry-then-failover | answer from p2 | p1 2, p2 1 | 0.299996 | 0.299996 | yes |
| retry-after-past-deadline | answer from p2 | p1 1, p2 1 | 0.0 | 0.0 | yes |
| timeout-then-ok | answer from p1 | p1 2, p2 0 | 0.267215 | 6.267215 | yes |
| slow-provider-hits-the-deadline | DeadlineExceeded | p1 1, p2 0 | 0.0 | 20.0 | yes |
| circuit-opens-then-half-open-trial | answer from p2; answer from p2; answer from p2; answer from p2 | p1 4, p2 4 | 0.616216 | 31.616216 | yes |
| budget-left-for-one-call | answer from p1; BudgetExceeded | p1 1 | 0.0 | 0.0 | yes |

Scenarios as expected: 11/11
