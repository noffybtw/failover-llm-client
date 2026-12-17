from __future__ import annotations

import json

from failover_llm.events import (
    EMAIL,
    EMAIL_PLACEHOLDER,
    SESSION_PLACEHOLDER,
    UUID_PLACEHOLDER,
    EventLog,
    append_jsonl,
    scrub,
)

ADDRESS = "someone.private@example.com"


def test_scrub_masks_addresses_and_ids_at_any_depth_without_mutating():
    raw = {
        "session_id": "cafebabe-dead-4bee-8fed-facefeedbead",
        "uuid": "beadfeed-face-4fed-8bee-deadbeefcafe",
        "result": f"Your login is {ADDRESS}.",
        "nested": [{"k": ADDRESS}, (ADDRESS,)],
        f"key {ADDRESS}": 1,
        "cost": 0.1 + 0.2,
    }
    before = json.dumps(raw, sort_keys=True)
    out = scrub(raw)
    assert json.dumps(raw, sort_keys=True) == before
    text = json.dumps(out)
    assert ADDRESS not in text and "cafebabe" not in text and "beadfeed" not in text
    assert out["session_id"] == SESSION_PLACEHOLDER and out["uuid"] == UUID_PLACEHOLDER
    assert out["result"] == f"Your login is {EMAIL_PLACEHOLDER}."
    assert out["cost"] == 0.3
    assert not EMAIL.search(EMAIL_PLACEHOLDER)


def test_masking_happens_at_write_time_for_events_and_rows(tmp_path, clock):
    log = EventLog(clock, tmp_path / "events.jsonl")
    log.write(call_id="c", provider="p", detail=f"error for {ADDRESS}", session_id="raw-session")
    append_jsonl(tmp_path / "rows.jsonl", {"text": ADDRESS, "uuid": "raw-uuid"})
    for name in ("events.jsonl", "rows.jsonl"):
        data = (tmp_path / name).read_text()
        assert ADDRESS not in data and "raw-session" not in data and "raw-uuid" not in data
        assert not EMAIL.search(data)
    assert log.events[0]["detail"] == f"error for {EMAIL_PLACEHOLDER}"
