"""Real todo tool aliases must produce the same live/cold snapshot."""
import json

import pytest

from api.todo_state import EVENT_NAME, derive_todo_state, emit_todo_state


@pytest.mark.parametrize("name", ["todo", "todo_list"])
def test_actual_todo_names_emit_the_same_snapshot_as_cold_load(name):
    result = json.dumps({
        "todos": [{"id": "state-live-ui", "content": "Verify live checklist", "status": "in_progress"}],
        "revision": 3,
        "summary": {"total": 1, "pending": 0, "in_progress": 1, "completed": 0, "cancelled": 0},
    })
    events = []
    emitted = emit_todo_state(
        lambda event, data: events.append((event, data)),
        name=name,
        function_result=result,
        session_id="synthetic-alias-session",
        stream_id="synthetic-alias-run",
    )
    assert emitted is True
    assert len(events) == 1
    event, data = events[0]
    assert event == EVENT_NAME
    assert data["session_id"] == "synthetic-alias-session"
    assert data["stream_id"] == "synthetic-alias-run"
    cold = derive_todo_state([{"role": "tool", "name": name, "content": result}])
    assert cold is not None
    assert data["todos"] == cold["todos"]
    assert data["summary"] == cold["summary"]
    assert data["version"] == cold["version"]
