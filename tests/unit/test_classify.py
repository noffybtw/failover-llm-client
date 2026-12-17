from __future__ import annotations

import re

import pytest
from conftest import ROOT

from failover_llm.classify import (
    ACTIONS,
    Action,
    classify,
    classify_exception,
    parse_retry_after,
    status_class,
)
from failover_llm.clock import FAKE_WALL_START
from failover_llm.providers.base import ProviderFailure

TABLE = {
    429: ("rate_limited", Action.RETRY),
    500: ("server_error", Action.RETRY),
    503: ("server_error", Action.RETRY),
    529: ("overloaded", Action.RETRY),
    408: ("request_timeout", Action.RETRY),
    409: ("conflict", Action.RETRY),
    401: ("auth", Action.FAILOVER),
    403: ("auth", Action.FAILOVER),
    402: ("payment", Action.FAILOVER),
    404: ("not_found", Action.FAILOVER),
    400: ("invalid_request", Action.STOP),
    413: ("invalid_request", Action.STOP),
    422: ("invalid_request", Action.STOP),
    200: ("bad_response", Action.BAD_RESPONSE),
}


@pytest.mark.parametrize("status", sorted(TABLE))
def test_status_table(status):
    cls, action = TABLE[status]
    assert status_class(status) == cls
    assert classify(ProviderFailure(cls, status=status)) is action


def test_decisions_doc_table_equals_the_code():
    text = (ROOT / "docs" / "DECISIONS.md").read_text()
    block = text.split("<!-- classification table -->", 2)[1]
    rows = re.findall(r"^\| `(\w+)` \| [^|]+ \| (\w+) \|", block, re.M)
    assert dict(rows) == {k: v.value for k, v in ACTIONS.items()}


def test_retry_after_ms_wins_then_seconds_then_date():
    assert parse_retry_after({"retry-after-ms": "1500", "retry-after": "9"}) == 1.5
    assert parse_retry_after({"Retry-After": "7"}) == 7.0
    date = {"retry-after": "Tue, 01 Dec 2026 00:00:30 GMT"}
    assert parse_retry_after(date, wall_now=lambda: FAKE_WALL_START) == 30.0
    assert parse_retry_after(date) is None  # a date needs the wall clock
    assert parse_retry_after({"retry-after": "soon"}) is None
    assert parse_retry_after({"retry-after": "-3"}) is None
    assert parse_retry_after(None) is None


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("APITimeoutError", "timeout"),
        ("APIConnectionError", "connection"),
        ("APIResponseValidationError", "bad_response"),
        ("SomethingElse", "unknown"),
    ],
)
def test_exception_class_names(name, expected):
    exc = type(name, (Exception,), {})()
    assert classify_exception(exc).error_class == expected


def test_status_code_attribute_and_retry_after_header():
    exc = type("RateLimitError", (Exception,), {})()
    exc.status_code = 429
    exc.response = type("R", (), {"headers": {"retry-after": "4"}})()
    f = classify_exception(exc)
    assert (f.error_class, f.status, f.retry_after_s) == ("rate_limited", 429, 4.0)


def test_an_sdk_429_with_an_http_date_retry_after_uses_the_wall_clock():
    from email.utils import formatdate
    from types import SimpleNamespace

    class RateLimitError(Exception):
        status_code = 429
        response = SimpleNamespace(
            headers={"retry-after": formatdate(FAKE_WALL_START + 30, usegmt=True)}
        )

    f = classify_exception(RateLimitError(), lambda: FAKE_WALL_START)
    assert (f.error_class, f.retry_after_s) == ("rate_limited", 30.0)
