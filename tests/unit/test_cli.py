from __future__ import annotations

import os
import subprocess
import sys

import pytest
from conftest import BAD, ROOT

from failover_llm.cli import main
from failover_llm.scenarios import SCENARIOS, TRUNCATED_BODY, run_all


def test_every_scenario_behaves_as_expected(tmp_path):
    rows = run_all(tmp_path / "s")
    assert len(SCENARIOS) == len(rows) == 11
    assert [r["scenario"] for r in rows if not r["pass"]] == []
    text = (tmp_path / "s" / "scenarios.md").read_text()
    assert "Scenarios as expected: 11/11" in text


def test_scenario_constant_is_the_bad_sample_file():
    assert (BAD / "truncated_200_body.json").read_text() == TRUNCATED_BODY


def test_scenario_output_is_identical_across_interpreters(tmp_path):
    outs = []
    for seed in ("1", "2"):
        out = tmp_path / f"run{seed}"
        env = {**os.environ, "PYTHONHASHSEED": seed}
        subprocess.run(
            [sys.executable, "-m", "failover_llm", "scenarios", "--out", str(out)],
            env=env,
            check=True,
            capture_output=True,
        )
        outs.append(
            {p.relative_to(out): p.read_bytes() for p in sorted(out.rglob("*")) if p.is_file()}
        )
    assert outs[0] == outs[1] and len(outs[0]) == 5  # four files + one ledger


# Runs of an older code commit (RESULTS names it): kept as they were, not pinned to this code.
SUPERSEDED = {"20261217-scenarios"}  # ef9eda1: call ids still came from the jitter rng


def test_committed_scenario_raw_files_equal_a_fresh_run(tmp_path):
    committed = sorted(
        d for d in (ROOT / "results").glob("*-scenarios") if d.name not in SUPERSEDED
    )
    if not committed:
        pytest.skip("no committed scenario run of this code yet (added in the results commit)")
    fresh = tmp_path / "fresh"
    run_all(fresh)
    for name in ("scenarios.jsonl", "scenarios.md", "summary.json", "events.jsonl"):
        assert (committed[-1] / name).read_bytes() == (fresh / name).read_bytes(), name


def test_demo_prints_the_table_and_where_the_output_went(tmp_path, capsys):
    out = tmp_path / "demo"
    assert main(["demo", "--out", str(out)]) == 0
    assert main(["demo", "--out", str(out)]) == 0  # second run goes to a new directory
    printed = capsys.readouterr().out
    assert "| 400-stops-no-failover | StopError | p1 1, p2 0 |" in printed
    assert f"scenario output written to {out}-2" in printed


def test_usage_errors_are_one_line_exit_2(tmp_path, capsys):
    with pytest.raises(SystemExit) as e:
        main(["live-run"])
    assert e.value.code == 2
    err = capsys.readouterr().err
    assert err.startswith("failover_llm:") and len(err.strip().splitlines()) == 1
    (tmp_path / "x").mkdir()
    assert main(["scenarios", "--out", str(tmp_path / "x")]) == 2


def test_demo_svg_is_a_fresh_scenario_run(tmp_path):
    from failover_llm.scenarios import svg

    assert (ROOT / "docs" / "demo.svg").read_text() == svg(run_all(tmp_path / "s"))


def test_offline_example_runs(tmp_path):
    proc = subprocess.run(
        [sys.executable, str(ROOT / "examples" / "offline_chain.py")],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "TMPDIR": str(tmp_path)},
    )
    lines = proc.stdout.splitlines()
    assert lines[0] == "call 1: from primary"
    assert lines[1].startswith("call 2: stopped, backup not asked")
    assert lines[2:4] == ["call 3: from backup", "call 4: from backup"]
    assert lines[4].startswith("call 5: refused before it started: call cap 2")
