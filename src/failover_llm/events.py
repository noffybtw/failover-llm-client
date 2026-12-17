"""Attempt log: one JSON line per attempt (provider, attempt, class, wait, cost, outcome).

Everything this package writes to disk goes through `scrub` first: the CLI's per-call `session_id`
and `uuid` become fixed placeholders and every e-mail address becomes `<email>` (the claude CLI
can pass the account address to the model, and it then shows up in answers).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .clock import Clock, iso

SESSION_PLACEHOLDER = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeee1"
UUID_PLACEHOLDER = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeee2"
EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
EMAIL_PLACEHOLDER = "<email>"


def mask_emails(text: str) -> str:
    return EMAIL.sub(EMAIL_PLACEHOLDER, text)


def scrub(value: Any) -> Any:
    """Copy of value with session_id / uuid replaced and every e-mail masked, at any depth."""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if k == "session_id" and isinstance(v, str):
                out[k] = SESSION_PLACEHOLDER
            elif k == "uuid" and isinstance(v, str):
                out[k] = UUID_PLACEHOLDER
            else:
                out[mask_emails(k) if isinstance(k, str) else k] = scrub(v)
        return out
    if isinstance(value, list | tuple):
        return [scrub(v) for v in value]
    if isinstance(value, str):
        return mask_emails(value)
    if isinstance(value, float):
        return round(value, 6)  # long float tails read like phone numbers to a privacy scan
    return value


def append_jsonl(path: Path, row: dict[str, Any]) -> None:
    """The only way rows reach disk: scrubbed first, one JSON object per line."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(scrub(row), sort_keys=True) + "\n")


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    path = Path(path)
    if not path.is_file():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


class EventLog:
    """Keeps the events in memory and, with a path, appends each one as a JSON line."""

    def __init__(self, clock: Clock, path: Path | None = None):
        self.clock = clock
        self.path = Path(path) if path is not None else None
        self.events: list[dict[str, Any]] = []

    def write(self, **event: Any) -> dict[str, Any]:
        row = scrub({"ts": iso(self.clock.wall()), **event})
        self.events.append(row)
        if self.path is not None:
            append_jsonl(self.path, row)
        return row
