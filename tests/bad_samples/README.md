# Bad samples

Deliberately broken inputs; each one must make a named test fail if the code accepts it.

| File or case | Must be caught by |
|---|---|
| truncated_200_body.json (an HTTP 200 body cut off mid-string), fake provider and the Anthropic / OpenAI adapters | tests/unit/test_bad_samples.py::test_bad_sample_1_truncated_200_is_retried_once_then_failed_over_never_returned |
| claude_cli_truncated.json (CLI stdout cut off) | tests/unit/test_bad_samples.py::test_bad_sample_1_truncated_200_is_retried_once_then_failed_over_never_returned[claude-cli] |
| an HTTP 400 / 422 (and a CLI error envelope with status 400) from provider 1 | tests/unit/test_bad_samples.py::test_bad_sample_2_invalid_request_never_reaches_the_second_provider |
| two processes, budget left for one call (lock held by a child; a two-process race with a start barrier) | tests/unit/test_bad_samples.py::test_bad_sample_3_lock_held_by_a_child_process_refuses_the_call, ::test_bad_sample_3_two_processes_with_budget_for_one_call_exactly_one_proceeds |
| readme_unmarked_metric.md | tests/unit/test_check_results.py::test_bad_sample_unmarked_metric_fails |
| readme_wrong_value.md | tests/unit/test_check_results.py::test_bad_sample_wrong_value_fails |
| readme_missing_row.md | tests/unit/test_check_results.py::test_bad_sample_number_missing_from_results_fails |
| readme_unbacked_numbers.md | tests/unit/test_check_results.py::test_bad_sample_unbacked_numbers_fail |
