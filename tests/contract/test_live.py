"""docs/LIVE.md commands run as written against a fake `claude` on PATH (no live call)."""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys

import pytest
from conftest import CAPTURED, ROOT

from failover_llm.events import EMAIL
from failover_llm.live import run_live

RAW_SESSION = "deadbeef-cafe-4bad-8bee-feedfacecafe"
RAW_UUID = "facefeed-bead-4cab-8dab-beadcafefeed"
ADDRESS = "account.owner@example.com"

FAKE_CLAUDE = """#!{python} -I
import json, os, sys
sys.stdin.read()
env = json.load(open(os.environ["FAKE_CLAUDE_ENVELOPE"]))
env["session_id"] = "{session}"
env["uuid"] = "{uuid}"
env["result"] = "OK - signed in as {address}"
with open(os.environ["FAKE_CLAUDE_LOG"], "a") as fh:
    fh.write(" ".join(sys.argv[1:]) + "\\n")
print(json.dumps(env))
"""


def live_md_commands() -> list[str]:
    text = (ROOT / "docs" / "LIVE.md").read_text()
    block = text.split("```bash\n", 1)[1].split("```", 1)[0]
    return [line for line in block.splitlines() if line.startswith("python -m failover_llm")]


@pytest.fixture
def fake_claude(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "claude"
    script.write_text(
        FAKE_CLAUDE.format(
            python=sys.executable, session=RAW_SESSION, uuid=RAW_UUID, address=ADDRESS
        )
    )
    script.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
    env.update(
        PATH=f"{bin_dir}{os.pathsep}{env.get('PATH', '')}",
        FAKE_CLAUDE_ENVELOPE=str(CAPTURED / "claude-cli-success.synthetic.json"),
        FAKE_CLAUDE_LOG=str(tmp_path / "starts.log"),
    )
    return env


def test_live_md_commands_run_as_written_within_the_cap(tmp_path, fake_claude):
    commands = live_md_commands()
    assert len(commands) == 2
    codes = []
    for line in commands:
        argv = [sys.executable, *shlex.split(line)[1:]]
        proc = subprocess.run(argv, cwd=tmp_path, env=fake_claude, capture_output=True, text=True)
        codes.append(proc.returncode)
    assert codes == [0, 1]
    starts = (tmp_path / "starts.log").read_text().splitlines()
    assert len(starts) == 10 and all("--model claude-sonnet-5-5" in s for s in starts)
    out = tmp_path / "results" / "live"
    summary = json.loads((out / "summary.json").read_text())
    assert summary["calls"] == 11 and summary["answered"] == 10
    assert summary["answered_by_claude_cli"] == 10 and summary["refused_by_budget"] == 1
    assert summary["counted_cli_attempts"] == 10 and summary["cli_envelopes"] == 10
    assert summary["ledger_total_usd"] == summary["sum_reported_cost_usd"] == 0.213
    assert summary["ledger_equals_reported"] is True
    assert len(summary["failover_latency_s"]) == 10
    rows = [json.loads(x) for x in (out / "calls.jsonl").read_text().splitlines()]
    assert rows[-1]["answered"] is False and rows[-1]["cli_attempts"] == 0


def test_raw_ids_and_addresses_never_reach_disk(tmp_path, fake_claude):
    line = live_md_commands()[0].replace("--calls 10", "--calls 2")
    argv = [sys.executable, *shlex.split(line)[1:]]
    subprocess.run(argv, cwd=tmp_path, env=fake_claude, check=True, capture_output=True)
    files = list((tmp_path / "results" / "live").iterdir())
    assert {f.name for f in files} >= {
        "calls.jsonl",
        "events.jsonl",
        "ledger.jsonl",
        "envelopes.jsonl",
    }
    for f in files:
        data = f.read_text()
        assert RAW_SESSION not in data and RAW_UUID not in data and ADDRESS not in data, f.name
        assert not EMAIL.search(data), f.name
    rows = [
        json.loads(x)
        for x in (tmp_path / "results" / "live" / "calls.jsonl").read_text().splitlines()
    ]
    assert rows[0]["text"] == "OK - signed in as <email>"


def test_live_run_refuses_an_api_key_and_a_cap_above_ten(tmp_path):
    with pytest.raises(SystemExit, match="ANTHROPIC_API_KEY"):
        run_live(
            tmp_path / "a",
            calls=1,
            budget_calls=1,
            max_cost_usd=0.1,
            budget_usd=1,
            model="m",
            environ={"ANTHROPIC_API_KEY": "x"},
        )
    assert not (tmp_path / "a").exists()
    with pytest.raises(ValueError, match="between 0 and 10"):
        run_live(
            tmp_path / "b",
            calls=1,
            budget_calls=11,
            max_cost_usd=0.1,
            budget_usd=1,
            model="m",
            environ={},
        )


def test_live_md_says_when_it_ran_and_names_the_cap():
    text = (ROOT / "docs" / "LIVE.md").read_text()
    assert text.startswith("# Live run (part two) - run on 2026-12-17\n")
    assert "not run yet" not in text and re.search(r"cap of ten", text)
    assert "## What happened" in text


AUTH_ENVELOPE = (CAPTURED / "claude-cli-error-auth.json").read_text()
SHAPES = {
    "auth error envelope": (lambda: AUTH_ENVELOPE, 1),
    "error envelope status 429": (
        lambda: json.dumps({**json.loads(AUTH_ENVELOPE), "api_error_status": 429}),
        2,
    ),
    "error envelope status 400": (
        lambda: json.dumps({**json.loads(AUTH_ENVELOPE), "api_error_status": 400}),
        1,
    ),
    "missing binary": (lambda: FileNotFoundError("claude"), 1),
}


def live_commands_with_runner(out, runner, clock=None):
    """docs/LIVE.md commands 1 and 2 through run_live, command 2 only when command 1 exited 0."""
    from failover_llm.clock import FakeClock

    codes = []
    for calls in (10, 1):
        if codes and codes[-1] != 0:
            break
        s = run_live(
            out,
            calls=calls,
            budget_calls=10,
            max_cost_usd=0.25,
            budget_usd=2.5,
            model="claude-sonnet-5-5",
            clock=clock or FakeClock(),
            runner=runner,
            environ={},
        )
        codes.append(0 if s["answered"] == s["calls"] else 1)
    return codes


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_the_live_run_stops_at_the_first_unanswered_call(tmp_path, shape):
    make, starts_expected = SHAPES[shape]
    starts = []

    def runner(argv, **kw):
        starts.append(argv[0])
        out = make()
        if isinstance(out, BaseException):
            raise out
        return subprocess.CompletedProcess(argv, 1, out, "")

    codes = live_commands_with_runner(tmp_path / "live", runner)
    # one failed call, then nothing: a 429 is retried once inside that call (retry class)
    assert codes == [1] and len(starts) == starts_expected
    rows = [json.loads(x) for x in (tmp_path / "live" / "calls.jsonl").read_text().splitlines()]
    assert len(rows) == 1 and rows[0]["answered"] is False
    text = (ROOT / "docs" / "LIVE.md").read_text()
    assert "only when the first exited 0" in text


def test_failover_latency_is_the_time_to_the_first_cli_start(tmp_path):
    from failover_llm.clock import FakeClock

    clock = FakeClock()
    ok = json.dumps(
        {
            **json.loads(AUTH_ENVELOPE),
            "is_error": False,
            "result": "OK",
            "total_cost_usd": 0.01,
            "modelUsage": {"claude-sonnet-5-5": {}},
        }
    )

    def runner(argv, **kw):
        clock.sleep(2.0)  # the CLI call itself takes two seconds
        return subprocess.CompletedProcess(argv, 0, ok, "")

    s = run_live(
        tmp_path / "live",
        calls=2,
        budget_calls=10,
        max_cost_usd=0.25,
        budget_usd=2.5,
        model="claude-sonnet-5-5",
        clock=clock,
        runner=runner,
        environ={},
    )
    events = [json.loads(x) for x in (tmp_path / "live" / "events.jsonl").read_text().splitlines()]
    waits = {}
    for e in events:
        if e["provider"] == "always-503":
            waits[e["call_id"]] = waits.get(e["call_id"], 0.0) + e["wait_s"]
    assert s["failover_latency_s"] == [round(w, 6) for w in waits.values()]
    assert all(x < 2.0 for x in s["failover_latency_s"]) and len(waits) == 2


@pytest.mark.parametrize(
    "name",
    [
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "ANTHROPIC_BASE_URL",
        "CLAUDE_CODE_USE_BEDROCK",
        "CLAUDE_CODE_USE_VERTEX",
    ],
)
def test_live_run_refuses_every_paid_auth_variable(tmp_path, name):
    starts = []
    with pytest.raises(SystemExit, match=name):
        run_live(
            tmp_path / "live",
            calls=1,
            budget_calls=10,
            max_cost_usd=0.25,
            budget_usd=2.5,
            model="claude-sonnet-5-5",
            runner=lambda argv, **kw: starts.append(argv),
            environ={name: "1"},
        )
    assert starts == [] and not (tmp_path / "live").exists()
