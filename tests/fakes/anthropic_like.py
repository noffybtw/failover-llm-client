"""Stand-ins for the anthropic SDK's exceptions and client (shape: anthropic_like.meta.json).

Names, base classes and attributes follow anthropic 2.22.0 `_exceptions.py`; nothing is imported
from the SDK. `response` is any object with `status_code` and `headers` (tests use httpx objects
made by respx, or a small stand-in).
"""

from __future__ import annotations

from types import SimpleNamespace


class AnthropicError(Exception):
    pass


class APIError(AnthropicError):
    def __init__(self, message: str, request: object = None, *, body: object | None = None):
        super().__init__(message)
        self.message = message
        self.request = request
        self.body = body


class APIStatusError(APIError):
    def __init__(self, message: str, *, response, body: object | None = None):
        super().__init__(message, getattr(response, "request", None), body=body)
        self.response = response
        self.status_code = response.status_code


class APIConnectionError(APIError):
    def __init__(self, *, message: str = "Connection error.", request: object = None):
        super().__init__(message, request, body=None)


class APITimeoutError(APIConnectionError):
    def __init__(self, request: object = None):
        super().__init__(message="Request timed out or interrupted.", request=request)


class APIResponseValidationError(APIError):
    def __init__(self, response, body: object | None = None):
        super().__init__("Data returned by API invalid for expected schema.", None, body=body)
        self.response = response
        self.status_code = response.status_code


class BadRequestError(APIStatusError):
    pass


class AuthenticationError(APIStatusError):
    pass


class PermissionDeniedError(APIStatusError):
    pass


class NotFoundError(APIStatusError):
    pass


class UnprocessableEntityError(APIStatusError):
    pass


class RateLimitError(APIStatusError):
    pass


class InternalServerError(APIStatusError):
    pass


class OverloadedError(InternalServerError):  # 529
    pass


def response(status: int, headers: dict[str, str] | None = None):
    return SimpleNamespace(status_code=status, headers=dict(headers or {}), request=None)


def message(text: str, model: str = "claude-sonnet-5-5"):
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=text)],
        model=model,
        usage=SimpleNamespace(input_tokens=11, output_tokens=3),
    )


class FakeAnthropicClient:
    """`client.messages.create(**kw)` plays a script: an exception is raised, anything else is
    returned."""

    def __init__(self, script, max_retries: int = 0):
        self.script = list(script)
        self.max_retries = max_retries
        self.calls: list[dict] = []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.calls.append(kw)
        item = self.script[min(len(self.calls) - 1, len(self.script) - 1)]
        if isinstance(item, BaseException):
            raise item
        return item
