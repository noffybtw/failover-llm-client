"""Adapter for an injected OpenAI SDK client (`client.chat.completions.create(...)`); the SDK is not
imported. Errors are read like the Anthropic adapter's (openai 3.72.0 `_exceptions.py`: the same
`status_code`, `response`, APIConnectionError / APITimeoutError / APIResponseValidationError
names). The client's own retries are refused unless allowed, for the same budget reason.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from ..classify import classify_exception
from .anthropic_sdk import refuse_sdk_retries
from .base import ProviderFailure, Reply


class OpenAIProvider:
    def __init__(
        self,
        client: Any,
        model: str,
        *,
        name: str = "openai",
        max_completion_tokens: int | None = None,
        cost_fn: Callable[[Any], float] | None = None,
        metered: bool = True,
        allow_sdk_retries: bool = False,
        wall_now: Callable[[], float] = time.time,
    ):
        refuse_sdk_retries(client, allow_sdk_retries)
        self.client = client
        self.model = model
        self.name = name
        self.max_completion_tokens = max_completion_tokens
        self.cost_fn = cost_fn
        self.metered = metered
        self.wall_now = wall_now

    def complete(self, prompt: str, *, system: str | None, timeout_s: float) -> Reply:
        messages = [{"role": "system", "content": system}] if system is not None else []
        messages.append({"role": "user", "content": prompt})
        kwargs: dict[str, Any] = {"model": self.model, "messages": messages, "timeout": timeout_s}
        if self.max_completion_tokens is not None:
            kwargs["max_completion_tokens"] = self.max_completion_tokens
        try:
            resp = self.client.chat.completions.create(**kwargs)
        except Exception as exc:
            raise classify_exception(exc, self.wall_now) from None
        choices = getattr(resp, "choices", None)
        if isinstance(resp, str) or not isinstance(choices, list) or not choices:
            raise ProviderFailure("bad_response", status=200, detail="reply is not a completion")
        content = getattr(getattr(choices[0], "message", None), "content", None)
        if not isinstance(content, str):
            raise ProviderFailure("bad_response", status=200, detail="completion without text")
        model = getattr(resp, "model", None)
        cost = self.cost_fn(getattr(resp, "usage", None)) if self.cost_fn else None
        return Reply(content, model if isinstance(model, str) else self.model, cost)
