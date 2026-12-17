"""Error -> what to do next: retry the same provider, fail over to the next one, or stop the call.

The table lives in one place (ACTIONS) and is pinned by tests and by docs/DECISIONS.md.
A stop-class error means the request itself cannot pass: sending it to another provider would only
be billed again. An HTTP 200 whose body does not parse gets one retry, then failover; it is never
returned as an answer.
"""

from __future__ import annotations

import email.utils
from collections.abc import Callable, Mapping
from enum import StrEnum
from typing import Any

from .providers.base import ProviderFailure


class Action(StrEnum):
    RETRY = "retry"
    FAILOVER = "failover"
    STOP = "stop"
    BAD_RESPONSE = "bad_response"  # one retry on the same provider, then failover


ACTIONS: dict[str, Action] = {
    "rate_limited": Action.RETRY,  # 429
    "server_error": Action.RETRY,  # 500-599 except 529
    "overloaded": Action.RETRY,  # 529
    "request_timeout": Action.RETRY,  # 408
    "conflict": Action.RETRY,  # 409
    "timeout": Action.RETRY,  # no answer in time
    "connection": Action.RETRY,  # connection reset or refused
    "auth": Action.FAILOVER,  # 401, 403
    "payment": Action.FAILOVER,  # 402
    "not_found": Action.FAILOVER,  # 404 (model or route unknown to this provider)
    "provider_down": Action.FAILOVER,  # cannot start, error without a status
    "unknown": Action.FAILOVER,  # any other failure of the provider
    "invalid_request": Action.STOP,  # 400, 413, 422 and other 4xx
    "bad_response": Action.BAD_RESPONSE,  # 200 with a body that does not parse
}


def status_class(status: int) -> str:
    """HTTP status -> error class name (a key of ACTIONS)."""
    if status == 429:
        return "rate_limited"
    if status == 529:
        return "overloaded"
    if 500 <= status <= 599:
        return "server_error"
    if status == 408:
        return "request_timeout"
    if status == 409:
        return "conflict"
    if status in (401, 403):
        return "auth"
    if status == 402:
        return "payment"
    if status == 404:
        return "not_found"
    if 400 <= status <= 499:
        return "invalid_request"
    if 200 <= status <= 299:
        return "bad_response"  # a success status that still raised: the body was not usable
    return "unknown"


def classify(failure: ProviderFailure) -> Action:
    return ACTIONS.get(failure.error_class, Action.FAILOVER)


def parse_retry_after(headers: Any, wall_now: Callable[[], float] | None = None) -> float | None:
    """Seconds to wait from `retry-after-ms`, else `retry-after` (seconds or an HTTP date).

    Same order as the SDKs read them (anthropic 2.22.0 and openai 3.72.0, `_base_client.py`).
    `headers` is any mapping with a case-insensitive or lower-case `get`.
    """
    if headers is None or not hasattr(headers, "get"):
        return None
    ms = _header(headers, "retry-after-ms")
    if ms is not None:
        try:
            value = float(ms) / 1000
            if value >= 0:
                return value
        except ValueError:
            pass
    raw = _header(headers, "retry-after")
    if raw is None:
        return None
    try:
        value = float(raw)
        return value if value >= 0 else None
    except ValueError:
        pass
    parsed = email.utils.parsedate_tz(raw)
    if parsed is None or wall_now is None:
        return None
    return max(0.0, email.utils.mktime_tz(parsed) - wall_now())


def _header(headers: Any, name: str) -> str | None:
    value = headers.get(name)
    if value is None and isinstance(headers, Mapping):
        for k, v in headers.items():
            if isinstance(k, str) and k.lower() == name:
                value = v
                break
    return None if value is None else str(value).strip()


# Class names the SDKs raise for transport failures (anthropic 2.22.0 / openai 3.72.0
# `_exceptions.py`): APITimeoutError is a subclass of APIConnectionError in both.
TIMEOUT_NAMES = {"APITimeoutError", "TimeoutException", "ReadTimeout", "ConnectTimeout"}
CONNECTION_NAMES = {"APIConnectionError", "ConnectError", "RemoteProtocolError", "ConnectionError"}
BAD_BODY_NAMES = {"APIResponseValidationError", "JSONDecodeError"}


def classify_exception(
    exc: BaseException, wall_now: Callable[[], float] | None = None
) -> ProviderFailure:
    """An exception raised by an SDK client call -> ProviderFailure, read from documented attributes
    only (`status_code`, the error's `response.headers`, the class names), so no SDK is imported."""
    names = {c.__name__ for c in type(exc).__mro__}
    detail = type(exc).__name__
    if names & BAD_BODY_NAMES:
        return ProviderFailure("bad_response", status=_status(exc), detail=detail)
    if names & TIMEOUT_NAMES or isinstance(exc, TimeoutError):
        return ProviderFailure("timeout", detail=detail)
    if names & CONNECTION_NAMES or isinstance(exc, ConnectionError):
        return ProviderFailure("connection", detail=detail)
    status = _status(exc)
    if status is not None:
        response = getattr(exc, "response", None)
        retry_after = parse_retry_after(getattr(response, "headers", None), wall_now)
        return ProviderFailure(
            status_class(status), status=status, retry_after_s=retry_after, detail=detail
        )
    return ProviderFailure("unknown", detail=detail)


def _status(exc: BaseException) -> int | None:
    status = getattr(exc, "status_code", None)
    if isinstance(status, int) and not isinstance(status, bool):
        return status
    return None
