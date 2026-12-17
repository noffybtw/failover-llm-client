"""Adapter for an injected Anthropic SDK client (`client.messages.create(...)`); the SDK is not
imported.

Errors are read by `classify.classify_exception` from what the SDK documents: `status_code`, the
`retry-after-ms` / `retry-after` headers of the error's response, and the class names of
connection, timeout and response-validation errors (anthropic 2.22.0 `_exceptions.py`).
The SDK retries on its own (`max_retries`, default two): those retries would be billed without a
budget reservation, so a client with `max_retries` above zero is refused unless allowed.
With a body that is not JSON and strict validation off, the SDK returns the body as a `str`
(`_response.py`); that is a bad_response here, never an answer.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from ..classify import classify_exception
from .base import ProviderFailure, Reply


def refuse_sdk_retries(client: Any, allow: bool) -> None:
    retries = getattr(client, "max_retries", 0)
    if not allow and isinstance(retries, int) and retries > 0:
        raise ValueError(
            f"client has max_retries={retries}: build it with max_retries=0 so every attempt "
            "goes through the budget, or pass allow_sdk_retries=True"
        )


def cost_of(cost_fn: Callable[[Any], float] | None, resp: Any) -> float | None:
    """The answer is already paid for: a cost_fn that fails gives an unknown cost (booked at the
    estimate), never a failover that sends the request to the next provider."""
    if cost_fn is None:
        return None
    try:
        return cost_fn(getattr(resp, "usage", None))
    except Exception:
        return None


class AnthropicProvider:
    def __init__(
        self,
        client: Any,
        model: str,
        *,
        name: str = "anthropic",
        max_tokens: int = 1024,
        cost_fn: Callable[[Any], float] | None = None,
        metered: bool = True,
        allow_sdk_retries: bool = False,
        wall_now: Callable[[], float] = time.time,
    ):
        refuse_sdk_retries(client, allow_sdk_retries)
        self.client = client
        self.model = model
        self.name = name
        self.max_tokens = max_tokens
        self.cost_fn = cost_fn
        self.metered = metered
        self.wall_now = wall_now

    def complete(self, prompt: str, *, system: str | None, timeout_s: float) -> Reply:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "messages": [{"role": "user", "content": prompt}],
            "timeout": timeout_s,
        }
        if system is not None:
            kwargs["system"] = system
        try:
            resp = self.client.messages.create(**kwargs)
        except Exception as exc:
            raise classify_exception(exc, self.wall_now) from None
        blocks = getattr(resp, "content", None)
        if isinstance(resp, str) or not isinstance(blocks, list):
            raise ProviderFailure("bad_response", status=200, detail="reply is not a message")
        texts = [b.text for b in blocks if getattr(b, "type", None) == "text"]
        if not texts or not all(isinstance(t, str) for t in texts):
            raise ProviderFailure("bad_response", status=200, detail="message without text")
        model = getattr(resp, "model", None)
        cost = cost_of(self.cost_fn, resp)
        return Reply("".join(texts), model if isinstance(model, str) else self.model, cost)
