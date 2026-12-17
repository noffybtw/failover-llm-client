"""The committed live run (results/live): its files, its summary and every number quoted from it."""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import statistics

from conftest import ROOT

from failover_llm.events import EMAIL, SESSION_PLACEHOLDER, UUID_PLACEHOLDER, scrub
from failover_llm.live import summarize

LIVE = ROOT / "results" / "live"
UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
DATA = ("calls.jsonl", "events.jsonl", "ledger.jsonl", "envelopes.jsonl")
_spec = importlib.util.spec_from_file_location(
    "check_results", ROOT / "scripts" / "check_results.py"
)
check_results = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_results)


def rows(name: str) -> list[dict]:
    return [json.loads(x) for x in (LIVE / name).read_text().splitlines()]


def test_fresh_summary_from_the_committed_files_equals_the_committed_summary_json(tmp_path):
    for name in DATA:
        shutil.copy(LIVE / name, tmp_path / name)
    fresh = json.dumps(scrub(summarize(tmp_path)), indent=2) + "\n"
    assert fresh == (LIVE / "summary.json").read_text()  # byte-equal, not field-equal


def test_summary_numbers_equal_a_recount_that_does_not_use_live_py():
    summary = json.loads((LIVE / "summary.json").read_text())
    calls, events, ledger, envelopes = (rows(n) for n in DATA)
    answered = [c for c in calls if c["answered"]]
    reserved = [r for r in ledger if r["op"] == "reserve"]
    settled = {r["id"]: r["cost_usd"] for r in ledger if r["op"] == "settle"}
    latencies = [c["failover_latency_s"] for c in calls if "failover_latency_s" in c]
    reported = [e["envelope"]["total_cost_usd"] for e in envelopes]
    assert summary["calls"] == len(calls) and summary["answered"] == len(answered)
    assert summary["answered_by_claude_cli"] == sum(c["provider"] == "claude-cli" for c in answered)
    assert summary["refused_by_budget"] == sum(c.get("error") == "BudgetExceeded" for c in calls)
    assert summary["counted_cli_attempts"] == len(reserved) == len(settled)
    assert summary["cli_envelopes"] == len(envelopes)
    assert summary["ledger_total_usd"] == round(sum(settled.values()), 6)
    assert summary["sum_reported_cost_usd"] == round(sum(reported), 6)
    equal = summary["ledger_total_usd"] == round(sum(reported), 6)
    assert summary["ledger_equals_reported"] == equal
    assert summary["failover_latency_s"] == latencies
    assert summary["failover_latency_p50_s"] == round(statistics.median(latencies), 6)
    assert summary["failover_latency_max_s"] == max(latencies)
    # the events agree with the calls: one successful claude-cli attempt per answered call
    ok = [e for e in events if e["provider"] == "claude-cli" and e["outcome"] == "ok"]
    assert len(ok) == len(answered) == summary["answered"]
    assert {e["call_id"] for e in ok} == {c["call_id"] for c in answered}


def test_committed_live_files_hold_no_address_no_other_id_and_the_planned_calls():
    names = sorted(p.name for p in LIVE.iterdir())
    assert names == sorted([*DATA, "summary.json", "run-log.txt"])
    ids = set()
    for name in names:
        data = (LIVE / name).read_text()
        assert not EMAIL.search(data), name
        assert "@" not in data, name
        ids.update(UUID.findall(data))
    assert ids == {SESSION_PLACEHOLDER, UUID_PLACEHOLDER}
    calls = rows("calls.jsonl")
    assert len((LIVE / "calls.jsonl").read_text().splitlines()) == 11
    assert [c["n"] for c in calls] == list(range(1, 12))
    assert sum(c["cli_attempts"] for c in calls) == 10  # counted CLI attempts
    assert all(c["cli_attempts"] == 1 and c["answered"] for c in calls[:10])
    refused = [c for c in calls if not c["answered"]]
    assert len(refused) == 1 and refused[0] is calls[-1]
    assert refused[0]["error"] == "BudgetExceeded" and refused[0]["cli_attempts"] == 0
    ledger = rows("ledger.jsonl")
    assert sum(r["op"] == "reserve" and r["provider"] == "claude-cli" for r in ledger) == 10
    assert sum(r["op"] == "settle" for r in ledger) == 10
    assert len(rows("envelopes.jsonl")) == 10


def expected_values() -> dict[str, str]:
    s = json.loads((LIVE / "summary.json").read_text())
    ten = s["calls"] - s["refused_by_budget"]
    return {
        "R5": f"{s['answered']}/{ten}",
        "R6": f"{s['answered_by_claude_cli']}/{s['answered']}",
        "R7": f"{s['counted_cli_attempts']}/10",
        "R8": str(s["refused_by_budget"]),
        "R9": "yes" if s["ledger_equals_reported"] else "no",
        "R10": repr(s["ledger_total_usd"]),
        "R11": repr(s["failover_latency_p50_s"]),
        "R12": repr(s["failover_latency_max_s"]),
    }


def test_every_live_number_in_results_readme_and_live_md_equals_the_summary_file():
    expected = expected_values()
    table, problems = check_results.parse_results((ROOT / "docs" / "RESULTS.md").read_text())
    assert problems == []
    readme = (ROOT / "README.md").read_text()
    live_md = (ROOT / "docs" / "LIVE.md").read_text()
    results = (ROOT / "docs" / "RESULTS.md").read_text()
    for rid, value in expected.items():
        row = table[rid]
        assert row["Value"] == value, rid
        assert row["Commit"] == "2a54b8f" and row["Environment"] == "E2", rid
        assert row["Raw"] == "results/live/summary.json" and (ROOT / row["Raw"]).is_file(), rid
        assert f"({rid}" in live_md or f"{rid})" in live_md or f"{rid}:" in live_md, rid
        if rid == "R9":
            assert f"row R9: {value}" in readme
        else:
            assert re.search(rf"(?<![\w.])({re.escape(value)}) \[{rid}\]", readme), rid
        assert value in live_md, rid
    # the budget block and the reading
    assert re.search(r"Used: 10 of 10 counted claude-cli attempts", results)
    assert "refused by the ledger" in results and "Used: 0" not in results
    summary = json.loads((LIVE / "summary.json").read_text())
    assert f"{summary['cli_envelopes']} envelopes" in live_md
    skipped = sum(e["outcome"] == "skipped" for e in rows("events.jsonl"))
    assert f"{skipped} later attempts on the fake were skipped" in live_md
    assert f"{skipped} later attempts on the fake were skipped" in results
    for text in (readme, live_md, results):
        assert "not run yet" not in text and "part two, not run yet" not in text
    for needle in ("not money paid", "no spread", "only with fakes", "second process", "429"):
        assert needle in readme, needle


def test_readme_limits_say_which_provider_was_real_and_what_did_not_occur_live():
    readme = (ROOT / "README.md").read_text()
    assert "Nothing in this repo has called a real provider" not in readme
    assert "only the claude-cli provider was real" in readme
    assert "did not occur live" in readme
