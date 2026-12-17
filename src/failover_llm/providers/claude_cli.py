"""claude-cli provider: one `claude -p` process per attempt (CONVENTIONS 5.1 flag set).

Flags as confirmed with `claude --help` (claude CLI 2.1.299): no tools, no MCP servers, no settings
files, no CLAUDE.md / skills / plugins / hooks, no slash commands, no session file. The prompt goes
on stdin and every attempt runs in a fresh empty temp directory (left in place).

The JSON envelope is mapped onto the same classification as HTTP providers: stdout that does not
parse is a bad_response (an "HTTP 200" with a broken body); `is_error: true` with an
`api_error_status` is classified by that status; `is_error: true` without one (for example a
failed login) is provider_down. The model comes from `modelUsage`, the cost from `total_cost_usd`.
"""

from __future__ import annotations

import subprocess
import tempfile
from collections.abc import Callable
from typing import Any

from ..classify import status_class
from .base import ProviderFailure, Reply, parse_json_body

MODEL = "claude-sonnet-5-5"
BASE_ARGS = (
    "-p",
    "--output-format",
    "json",
    "--tools",
    "",
    "--strict-mcp-config",
    "--mcp-config",
    '{"mcpServers":{}}',
    "--restricted",
    "--safe-mode",
    "--disable-slash-commands",
    "--no-session-persistence",
)


def _cost(envelope: dict[str, Any]) -> float | None:
    cost = envelope.get("total_cost_usd")
    if isinstance(cost, int | float) and not isinstance(cost, bool) and cost >= 0:
        return float(cost)
    return None


def reported_model(envelope: dict[str, Any], requested: str) -> str:
    """The model that answered, from the keys of `modelUsage` (empty on a failed call)."""
    usage = envelope.get("modelUsage")
    if not isinstance(usage, dict) or not usage or requested in usage:
        return requested
    return ",".join(sorted(str(k) for k in usage))


def read_envelope(stdout: str, requested: str) -> Reply:
    env = parse_json_body(stdout)
    if env.get("type") != "result" or not isinstance(env.get("is_error"), bool):
        raise ProviderFailure("bad_response", status=200, detail="not a claude CLI result envelope")
    if env["is_error"]:
        status = env.get("api_error_status")
        if isinstance(status, int) and not isinstance(status, bool):
            raise ProviderFailure(
                status_class(status), status=status, cost_usd=_cost(env), detail="error envelope"
            )
        raise ProviderFailure("provider_down", cost_usd=_cost(env), detail="error envelope")
    if not isinstance(env.get("result"), str):
        raise ProviderFailure("bad_response", status=200, detail="envelope without result text")
    return Reply(env["result"], reported_model(env, requested), _cost(env), raw=env)


class ClaudeCliProvider:
    def __init__(
        self,
        model: str = MODEL,
        *,
        name: str = "claude-cli",
        timeout_s: float = 180.0,
        executable: str = "claude",
        runner: Callable[..., Any] = subprocess.run,
        workdir_factory: Callable[[], str] = lambda: tempfile.mkdtemp(prefix="flc-cli-"),
        metered: bool = True,
    ):
        self.name = name
        self.model = model
        self.timeout_s = timeout_s
        self.executable = executable
        self.runner = runner
        self.workdir_factory = workdir_factory
        self.metered = metered

    def argv(self, system: str | None = None) -> list[str]:
        args = [self.executable, *BASE_ARGS, "--model", self.model]
        if system is not None:
            args += ["--system-prompt", system]
        return args

    def complete(self, prompt: str, *, system: str | None, timeout_s: float) -> Reply:
        try:
            proc = self.runner(
                self.argv(system),
                input=prompt,
                capture_output=True,
                text=True,
                timeout=max(0.001, min(self.timeout_s, timeout_s)),
                cwd=self.workdir_factory(),
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise ProviderFailure("timeout", detail="claude CLI did not finish in time") from None
        except OSError as exc:
            # counted as an attempt (it was reserved), but no process ran: booked at zero
            raise ProviderFailure(
                "provider_down", cost_usd=0.0, detail=f"cannot start: {type(exc).__name__}"
            ) from None
        return read_envelope(proc.stdout or "", self.model)
