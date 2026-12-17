"""Stand-ins for the openai SDK's exceptions and client (shape: openai_like.meta.json).

Names, base classes and attributes follow openai 3.72.0 `_exceptions.py`; nothing is imported from
the SDK.
"""

from __future__ import annotations

from types import SimpleNamespace


class OpenAIError(Exception):
    pass


class APIError(OpenAIError):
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
        super().__init__(message="Request timed out.", request=request)


class APIResponseValidationError(APIError):
    def __init__(self, response, body: object | None = None):
        super().__init__("Data returned by API invalid for expected schema.", None, body=body)
        self.response = response
        self.status_code = response.status_code


class BadRequestError(APIStatusError):
    pass


class AuthenticationError(APIStatusError):
    pass


class UnprocessableEntityError(APIStatusError):
    pass


class RateLimitError(APIStatusError):
    pass


class InternalServerError(APIStatusError):
    pass


def completion(text: str, model: str = "gpt-test-model"):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(role="assistant", content=text))],
        model=model,
        usage=SimpleNamespace(prompt_tokens=11, completion_tokens=3),
    )


class FakeOpenAIClient:
    """`client.chat.completions.create(**kw)` plays a script like FakeAnthropicClient."""

    def __init__(self, script, max_retries: int = 0):
        self.script = list(script)
        self.max_retries = max_retries
        self.calls: list[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.calls.append(kw)
        item = self.script[min(len(self.calls) - 1, len(self.script) - 1)]
        if isinstance(item, BaseException):
            raise item
        return item
