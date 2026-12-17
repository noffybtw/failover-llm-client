"""Anthropic / OpenAI adapters against fake clients shaped after the SDK source
(tests/fakes/*.meta.json).

The SDKs are not installed; these tests prove the adapters read the documented attributes, not
that they work against the live APIs.
"""

from __future__ import annotations

import json

import httpx
import pytest
import respx
from conftest import ROOT, make_client
from fakes import anthropic_like as A
from fakes import openai_like as O

from failover_llm.providers.anthropic_sdk import AnthropicProvider
from failover_llm.providers.openai_sdk import OpenAIProvider


def test_anthropic_success_passes_model_system_timeout_and_reads_text():
    client = A.FakeAnthropicClient([A.message("hello", model="claude-sonnet-5-5")])
    p = AnthropicProvider(client, "claude-sonnet-5-5", cost_fn=lambda u: u.output_tokens / 1000)
    reply = p.complete("hi", system="short", timeout_s=12.5)
    assert (reply.text, reply.model, reply.cost_usd) == ("hello", "claude-sonnet-5-5", 0.003)
    kw = client.calls[0]
    assert kw["system"] == "short" and kw["timeout"] == 12.5
    assert kw["messages"] == [{"role": "user", "content": "hi"}]


def test_openai_success_puts_system_first_and_has_no_cost_without_cost_fn():
    client = O.FakeOpenAIClient([O.completion("hello")])
    reply = OpenAIProvider(client, "gpt-test-model").complete("hi", system="short", timeout_s=5)
    assert (reply.text, reply.cost_usd) == ("hello", None)
    assert [m["role"] for m in client.calls[0]["messages"]] == ["system", "user"]


@pytest.mark.parametrize("make", [A.FakeAnthropicClient, O.FakeOpenAIClient])
def test_clients_with_their_own_retries_are_refused(make):
    cls = AnthropicProvider if make is A.FakeAnthropicClient else OpenAIProvider
    with pytest.raises(ValueError, match="max_retries"):
        cls(make([], max_retries=2), "m")
    cls(make([], max_retries=2), "m", allow_sdk_retries=True)


@respx.mock(base_url="https://api.example.test")
def test_rate_limit_retry_after_read_from_a_real_httpx_response(respx_mock, clock):
    """respx builds the 429 like a server would; the header is read case-insensitively."""
    respx_mock.post("/v1/messages").mock(
        return_value=httpx.Response(429, headers={"Retry-After": "3"}, json={"error": {}})
    )
    with httpx.Client(base_url="https://api.example.test") as http:
        resp = http.post("/v1/messages", json={})
    err = A.RateLimitError("rate limited", response=resp)
    client = A.FakeAnthropicClient([err, A.message("after the wait")])
    r = make_client(clock, [AnthropicProvider(client, "m")]).call("q", max_cost_usd=0.0)
    assert (r.text, r.attempts, r.waited_s) == ("after the wait", 2, 3.0)


ANTHROPIC = (A.FakeAnthropicClient, AnthropicProvider, A.message)
OPENAI = (O.FakeOpenAIClient, OpenAIProvider, O.completion)


@pytest.mark.parametrize(
    ("sdk", "exc", "attempts"),
    [
        (ANTHROPIC, A.APITimeoutError(), 2),
        (ANTHROPIC, A.APIConnectionError(), 2),
        (ANTHROPIC, A.OverloadedError("overloaded", response=A.response(529)), 2),
        (OPENAI, O.APITimeoutError(), 2),
        (OPENAI, O.InternalServerError("boom", response=A.response(500)), 2),
        (ANTHROPIC, A.AuthenticationError("no", response=A.response(401)), 1),
        (OPENAI, O.AuthenticationError("no", response=A.response(401)), 1),
    ],
    ids=["a-timeout", "a-connection", "a-529", "o-timeout", "o-500", "a-401", "o-401"],
)
def test_sdk_errors_follow_the_table(clock, sdk, exc, attempts):
    make_fake, adapter, ok = sdk
    client = make_fake([exc, ok("ok")])
    second = AnthropicProvider(A.FakeAnthropicClient([A.message("two")]), "m", name="p2")
    r = make_client(clock, [adapter(client, "m", name="p1"), second]).call("q", max_cost_usd=0.0)
    assert len(client.calls) == attempts
    assert r.provider == ("p1" if attempts == 2 else "p2")


def test_fake_meta_files_name_the_sdk_versions_read():
    for name, sdk, version in [
        ("anthropic_like", "anthropic", "2.22.0"),
        ("openai_like", "openai", "3.72.0"),
    ]:
        meta = json.loads((ROOT / "tests" / "fakes" / f"{name}.meta.json").read_text())
        assert (meta["sdk"], meta["version"]) == (sdk, version)
        assert meta["files_read"] and "no SDK code copied" in meta["origin"]


@pytest.mark.parametrize("sdk", ["anthropic", "openai"])
def test_a_failing_cost_fn_keeps_the_paid_answer(tmp_path, clock, sdk):
    from failover_llm import Budget
    from failover_llm.providers.fake import FakeProvider, Ok

    def broken_cost_fn(usage):
        raise AttributeError("usage has no output_tokens")

    if sdk == "anthropic":
        client = A.FakeAnthropicClient([A.message("paid answer")])
        p1 = AnthropicProvider(client, "m", name="p1", cost_fn=broken_cost_fn)
    else:
        client = O.FakeOpenAIClient([O.completion("paid answer")])
        p1 = OpenAIProvider(client, "m", name="p1", cost_fn=broken_cost_fn)
    p2 = FakeProvider("p2", [Ok("second answer", cost_usd=0.02)], clock, metered=True)
    b = Budget(tmp_path / "ledger.jsonl", max_calls=5, max_cost_usd=1.0, clock=clock)
    r = make_client(clock, [p1, p2], budget=b).call("q", max_cost_usd=0.1)
    assert (r.provider, r.text, r.reply_cost_usd, p2.prompts) == ("p1", "paid answer", None, [])
    assert (b.totals().calls, b.totals().committed_usd) == (1, 0.1)  # booked at the estimate
