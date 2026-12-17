"""claude-cli provider against an injected runner: the synthetic and the captured envelopes."""

from __future__ import annotations

import json
import subprocess

import pytest
from conftest import CAPTURED, load_captured, make_client

from failover_llm.classify import Action, classify
from failover_llm.providers.base import ProviderFailure
from failover_llm.providers.claude_cli import ClaudeCliProvider
from failover_llm.providers.fake import FakeProvider, Ok

SUCCESS = "claude-cli-success.synthetic.json"


class Runner:
    def __init__(self, *outputs):
        self.outputs = list(outputs)
        self.calls = []

    def __call__(self, argv, **kw):
        self.calls.append((argv, kw))
        out = self.outputs.pop(0)
        if out is TimeoutError:
            raise subprocess.TimeoutExpired(argv, kw["timeout"])
        if out is FileNotFoundError:
            raise FileNotFoundError(argv[0])
        return subprocess.CompletedProcess(argv, 0, out, "")


def provider(runner, tmp_path):
    dirs = iter(str(tmp_path / f"cwd{i}") for i in range(20))
    return ClaudeCliProvider(runner=runner, workdir_factory=lambda: next(dirs), timeout_s=180)


def envelope(**changes):
    env = load_captured(SUCCESS)
    env.update(changes)
    return json.dumps(env)


def test_argv_disables_tools_mcp_settings_and_persistence(tmp_path):
    argv = provider(Runner(), tmp_path).argv()
    assert argv[:2] == ["claude", "-p"]
    assert argv[argv.index("--model") + 1] == "claude-sonnet-5-5"
    assert argv[argv.index("--output-format") + 1] == "json"
    assert argv[argv.index("--tools") + 1] == ""
    assert argv[argv.index("--mcp-config") + 1] == '{"mcpServers":{}}'
    for flag in (
        "--strict-mcp-config",
        "--restricted",
        "--safe-mode",
        "--disable-slash-commands",
        "--no-session-persistence",
    ):
        assert flag in argv
    assert not [a for a in argv if "dangerously" in a or "bypass" in a]


def test_success_prompt_on_stdin_model_from_model_usage_cost_from_total(tmp_path):
    runner = Runner((CAPTURED / SUCCESS).read_text())
    reply = provider(runner, tmp_path).complete("secret prompt", system=None, timeout_s=30.0)
    argv, kw = runner.calls[0]
    assert kw["input"] == "secret prompt" and "secret prompt" not in argv
    assert kw["cwd"] == str(tmp_path / "cwd0") and kw["timeout"] == 30.0
    assert (reply.text, reply.model) == ("OK", "claude-sonnet-5-5")
    assert reply.cost_usd == pytest.approx(0.0213)


def test_model_usage_names_another_model(tmp_path):
    env = load_captured(SUCCESS)
    env["modelUsage"] = {"claude-opus-5-5": env["modelUsage"]["claude-sonnet-5-5"]}
    reply = provider(Runner(json.dumps(env)), tmp_path).complete("q", system=None, timeout_s=9)
    assert reply.model == "claude-opus-5-5"


def test_captured_auth_failure_is_provider_down_and_fails_over(tmp_path):
    raw = (CAPTURED / "claude-cli-error-auth.json").read_text()
    with pytest.raises(ProviderFailure) as e:
        provider(Runner(raw), tmp_path).complete("q", system=None, timeout_s=9)
    assert e.value.error_class == "provider_down" and classify(e.value) is Action.FAILOVER


@pytest.mark.parametrize(
    ("status", "action"),
    [
        (429, Action.RETRY),
        (529, Action.RETRY),
        (500, Action.RETRY),
        (401, Action.FAILOVER),
        (400, Action.STOP),
    ],
)
def test_error_envelope_status_uses_the_same_table(tmp_path, status, action):
    out = envelope(is_error=True, api_error_status=status, result="error", total_cost_usd=0)
    with pytest.raises(ProviderFailure) as e:
        provider(Runner(out), tmp_path).complete("q", system=None, timeout_s=9)
    assert e.value.status == status and classify(e.value) is action


def test_timeout_is_retried_and_missing_binary_fails_over(tmp_path, clock):
    p = provider(Runner(TimeoutError, (CAPTURED / SUCCESS).read_text()), tmp_path)
    r = make_client(clock, [p]).call("q", max_cost_usd=0.0)
    assert (r.text, r.attempts) == ("OK", 2)
    gone = provider(Runner(FileNotFoundError), tmp_path)
    r2 = make_client(clock, [gone, FakeProvider("p2", [Ok("two")], clock)]).call(
        "q", max_cost_usd=0.0
    )
    assert r2.provider == "p2" and len(gone.runner.calls) == 1


def test_synthetic_fixture_holds_no_real_ids():
    env = load_captured(SUCCESS)
    meta = json.loads((CAPTURED / "claude-cli-success.synthetic.meta.json").read_text())
    assert "invented" in meta["origin"] and meta["tool_version"] == "claude CLI 2.1.318"
    assert list(env["modelUsage"]) == ["claude-sonnet-5-5"]
    assert env["session_id"].startswith("cafebabe") and env["uuid"].startswith("beadfeed")
