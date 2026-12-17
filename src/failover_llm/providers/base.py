"""What a provider returns (Reply) or raises (ProviderFailure), and the one JSON body parser."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class Reply:
    text: str
    model: str
    # None: the provider does not report a cost; the ledger then keeps the estimate
    cost_usd: float | None
    raw: dict[str, Any] = field(default_factory=dict)


class ProviderFailure(Exception):
    """One attempt failed. `error_class` is a key of classify.ACTIONS."""

    def __init__(
        self,
        error_class: str,
        *,
        status: int | None = None,
        retry_after_s: float | None = None,
        cost_usd: float | None = None,
        detail: str = "",
    ):
        super().__init__(
            f"{error_class}{f' {status}' if status is not None else ''} {detail}".strip()
        )
        self.error_class = error_class
        self.status = status
        self.retry_after_s = retry_after_s
        self.cost_usd = cost_usd
        self.detail = detail


class Provider(Protocol):
    name: str
    model: str
    metered: bool  # True: every attempt is counted and priced in the budget ledger

    def complete(self, prompt: str, *, system: str | None, timeout_s: float) -> Reply: ...


def parse_json_body(raw: str) -> dict[str, Any]:
    """A response body that must be one JSON object; anything else (cut off, empty, a list) is a
    bad_response failure, so it can never be handed back as an answer."""
    try:
        data = json.loads(raw)
    except (ValueError, TypeError, RecursionError):
        raise ProviderFailure("bad_response", status=200, detail="body is not JSON") from None
    if not isinstance(data, dict):
        raise ProviderFailure("bad_response", status=200, detail="body is not a JSON object")
    return data
