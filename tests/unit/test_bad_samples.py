"""The card's three bad samples, each as a named test (tests/bad_samples/README.md)."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest
from conftest import BAD, make_client
from fakes import anthropic_like as A
from fakes import openai_like as O

from failover_llm import Budget, BudgetLocked, StopError
from failover_llm.providers.anthropic_sdk import AnthropicProvider
from failover_llm.providers.claude_cli import ClaudeCliProvider
from failover_llm.providers.fake import Body, FakeProvider, Http, Ok
from failover_llm.providers.openai_sdk import OpenAIProvider

TRUNCATED = (BAD / "truncated_200_body.json").read_text()
CLI_TRUNCATED = (BAD / "claude_cli_truncated.json").read_text()


def cli_runner(stdout: str):
    def run(argv, **kw):
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    return run


def first_provider(kind: str, clock, stdout_or_status):
    if kind == "fake":
        return FakeProvider("p1", [stdout_or_status], clock, metered=True)
    if kind == "claude-cli":
        return ClaudeCliProvider(
            name="p1", runner=cli_runner(stdout_or_status), workdir_factory=lambda: "."
        )
    if kind == "anthropic":
        return AnthropicProvider(A.FakeAnthropicClient([stdout_or_status]), "m", name="p1")
    return OpenAIProvider(O.FakeOpenAIClient([stdout_or_status]), "m", name="p1")


def test_bad_sample_bodies_really_are_broken():
    for raw in (TRUNCATED, CLI_TRUNCATED):
        with pytest.raises(json.JSONDecodeError):
            json.loads(raw)


@pytest.mark.parametrize(
    ("kind", "bad"),
    [
        ("fake", Body(TRUNCATED)),
        ("claude-cli", CLI_TRUNCATED),
        ("anthropic", TRUNCATED),  # non-JSON body with strict validation off: the SDK returns a str
        ("anthropic", json.JSONDecodeError("Unterminated string", TRUNCATED, 10)),
        ("openai", O.APIResponseValidationError(A.response(200), body=TRUNCATED)),
    ],
    ids=["fake", "claude-cli", "anthropic-str", "anthropic-json-error", "openai-validation"],
)
def test_bad_sample_1_truncated_200_is_retried_once_then_failed_over_never_returned(
    clock, kind, bad
):
    p1 = first_provider(kind, clock, bad)
    p2 = FakeProvider("p2", [Ok("answer from two")], clock)
    c = make_client(clock, [p1, p2])
    r = c.call("q", max_cost_usd=0.0)
    assert (r.provider, r.text) == ("p2", "answer from two")
    p1_events = [(e["error_class"], e["outcome"]) for e in c.events.events if e["provider"] == "p1"]
    assert p1_events == [("bad_response", "retry"), ("bad_response", "failover")]
    assert "forty-tw" not in json.dumps(c.events.events)


@pytest.mark.parametrize(
    ("kind", "bad"),
    [
        ("fake", Http(400)),
        ("fake", Http(422)),
        ("claude-cli", json.dumps({"type": "result", "is_error": True, "api_error_status": 400})),
        ("anthropic", A.BadRequestError("invalid", response=A.response(400))),
        ("openai", O.UnprocessableEntityError("invalid", response=A.response(422))),
    ],
    ids=["fake-400", "fake-422", "claude-cli-400", "anthropic-400", "openai-422"],
)
def test_bad_sample_2_invalid_request_never_reaches_the_second_provider(tmp_path, clock, kind, bad):
    p1 = first_provider(kind, clock, bad)
    p2 = FakeProvider("p2", [Ok("billed twice")], clock, metered=True)
    b = Budget(tmp_path / "ledger.jsonl", max_calls=10, max_cost_usd=1.0, clock=clock)
    with pytest.raises(StopError):
        make_client(clock, [p1, p2], budget=b).call("q", max_cost_usd=0.1)
    assert p2.prompts == []
    rows = [json.loads(x) for x in (tmp_path / "ledger.jsonl").read_text().splitlines()]
    assert [r["provider"] for r in rows if r["op"] == "reserve"] == ["p1"]


HOLD = """
import fcntl, sys
with open(sys.argv[1], "a+") as fh:
    fcntl.flock(fh, fcntl.LOCK_EX)
    print("locked", flush=True)
    sys.stdin.readline()
"""


def test_bad_sample_3_lock_held_by_a_child_process_refuses_the_call(tmp_path, clock):
    ledger = tmp_path / "ledger.jsonl"
    child = subprocess.Popen(
        [sys.executable, "-c", HOLD, str(ledger)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert child.stdout.readline().strip() == "locked"
        p = FakeProvider("paid", [Ok("x", cost_usd=0.01)], clock, metered=True)
        b = Budget(ledger, max_calls=1, max_cost_usd=1.0, clock=clock, lock_timeout_s=1.0)
        c = make_client(clock, [p], budget=b)
        with pytest.raises(BudgetLocked):
            c.call("q", max_cost_usd=0.1)
        assert p.prompts == []
    finally:
        child.stdin.write("\n")
        child.stdin.flush()
        child.wait(timeout=30)
    assert c.call("q", max_cost_usd=0.1).text == "x"  # lock free again: the call goes through


def test_bad_sample_3_two_processes_with_budget_for_one_call_exactly_one_proceeds(tmp_path):
    script = Path(__file__).resolve().parents[1] / "helpers" / "race_child.py"
    ledger, go = tmp_path / "ledger.jsonl", tmp_path / "go"
    procs = []
    for i in (1, 2):
        args = [ledger, tmp_path / f"ready{i}", go, tmp_path / f"out{i}"]
        procs.append(
            subprocess.Popen(
                [sys.executable, str(script), *map(str, args)], stderr=subprocess.PIPE, text=True
            )
        )
    end = time.monotonic() + 60
    while not all((tmp_path / f"ready{i}").exists() for i in (1, 2)):
        assert time.monotonic() < end, "children did not start"
        time.sleep(0.01)
    go.touch()
    for p in procs:
        _, err = p.communicate(timeout=60)
        assert p.returncode == 0, err
    outcomes = sorted((tmp_path / f"out{i}").read_text() for i in (1, 2))
    assert outcomes == ["proceeded", "refused"]
    rows = [json.loads(x) for x in ledger.read_text().splitlines()]
    assert [r["op"] for r in rows] == ["reserve", "settle"]
