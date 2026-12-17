"""Sketch: Anthropic first, OpenAI second, with real SDK clients. NOT run in this repo.

Needs `pip install -e '.[anthropic,openai]'` and the SDKs' own credentials. Both clients are built
with `max_retries=0`: the failover client does the retrying, so every attempt goes through the
budget.
The SDKs report tokens, not cost, so pass a `cost_fn` with your own prices or the ledger books the
worst-case estimate for every attempt.
"""

from pathlib import Path

from failover_llm import Budget, EventLog, FailoverClient, SystemClock
from failover_llm.providers.anthropic_sdk import AnthropicProvider
from failover_llm.providers.openai_sdk import OpenAIProvider


def main() -> None:
    import anthropic  # optional extra
    import openai  # optional extra

    clock = SystemClock()
    client = FailoverClient(
        [
            AnthropicProvider(anthropic.Anthropic(max_retries=0), "claude-sonnet-5-5"),
            OpenAIProvider(openai.OpenAI(max_retries=0), "gpt-model-of-your-choice"),
        ],
        clock=clock,
        budget=Budget(Path("ledger.jsonl"), max_calls=20, max_cost_usd=1.0, clock=clock),
        events=EventLog(clock, Path("events.jsonl")),
        deadline_s=60.0,
    )
    print(client.call("Say hello in one word.", max_cost_usd=0.05).text)


if __name__ == "__main__":
    main()
