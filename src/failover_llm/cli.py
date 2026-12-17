"""Command line: `python -m failover_llm demo` (offline), `scenarios`, `live-run` (docs/LIVE.md)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .live import HARD_CAP, run_live
from .scenarios import run_all, table


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # one line, exit 2, no usage block
        print(f"failover_llm: {message}", file=sys.stderr)
        raise SystemExit(2)


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(prog="failover_llm")
    sub = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)
    d = sub.add_parser("demo", help="the failover scenarios on a fake clock, offline")
    d.add_argument("--out", type=Path, default=Path("results/tmp/demo"))
    s = sub.add_parser("scenarios", help="same as demo, into a new run directory")
    s.add_argument("--out", type=Path, required=True)
    live = sub.add_parser("live-run", help="calls through [always-failing fake -> claude-cli]")
    live.add_argument("--out", type=Path, required=True)
    live.add_argument("--calls", type=int, required=True)
    live.add_argument(
        "--budget-calls", type=int, default=0, help=f"counted CLI attempts, 0-{HARD_CAP}"
    )
    live.add_argument("--max-cost-usd", type=float, required=True, help="worst case per attempt")
    live.add_argument("--budget-usd", type=float, required=True)
    live.add_argument("--model", default="claude-sonnet-5-5")
    live.add_argument("--base-delay-s", type=float, default=0.5)
    args = parser.parse_args(argv)

    if args.command in ("demo", "scenarios"):
        out = args.out
        if args.command == "demo" and out.exists():
            n = 2
            while out.with_name(f"{out.name}-{n}").exists():
                n += 1
            out = out.with_name(f"{out.name}-{n}")
        try:
            rows = run_all(out)
        except FileExistsError:
            print(f"failover_llm: {out} exists; scenarios write a new directory", file=sys.stderr)
            return 2
        print(table(rows), end="")
        print(f"scenario output written to {out}")
        return 0 if all(r["pass"] for r in rows) else 1

    try:
        summary = run_live(
            args.out,
            calls=args.calls,
            budget_calls=args.budget_calls,
            max_cost_usd=args.max_cost_usd,
            budget_usd=args.budget_usd,
            model=args.model,
            base_delay_s=args.base_delay_s,
        )
    except ValueError as exc:
        print(f"failover_llm: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(summary, indent=2))
    print(f"live output written to {args.out}")
    return 0 if summary["answered"] == summary["calls"] else 1
