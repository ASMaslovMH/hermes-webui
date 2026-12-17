"""Tests: parse_usage exposes per-group model lists as window["models"].

No network, no real agy: only api.antigravity_quota.parse_usage is used.
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

import api.antigravity_quota as aq

FETCHED = datetime(2026, 12, 2, 3, 0, tzinfo=timezone.utc)
PREFIX = "Models within this group:"
BASE_KEYS = {"label", "used_percent", "remaining_percent", "reset_at",
             "detail", "limit_window_seconds"}

GEMINI_DESC = (
    "Models within this group: Gemini 4 Neon, Gemini 4 Carbon, Gemini 4 Hydrogen, "
    "Orchestrator (Neon), Orchestrator (Carbon), Orchestrator (Argon)"
)
GEMINI_MODELS = [
    "Gemini 4 Neon", "Gemini 4 Carbon", "Gemini 4 Hydrogen",
    "Orchestrator (Neon)", "Orchestrator (Carbon)", "Orchestrator (Argon)",
]
CLAUDE_DESC = "Models within this group: Claude Opus 5.5, Claude Sonnet 5.5"
CLAUDE_MODELS = ["Claude Opus 5.5", "Claude Sonnet 5.5"]

_MISSING = object()


def _buckets(prefix="gemini"):
    # weekly deliberately first in source order: 5h must still come first.
    return [
        {"id": f"{prefix}-weekly", "name": "Weekly Limit Remaining", "window": "weekly",
         "remaining_fraction": 0.75, "reset_time": "2026-12-08T17:18:25Z"},
        {"id": f"{prefix}-5h", "name": "Five Hour Limit Remaining", "window": "5h",
         "remaining_fraction": 0.5, "reset_time": "2026-12-02T11:09:27Z"},
    ]


def _group(name, description=_MISSING, prefix="gemini"):
    g = {"name": name, "buckets": _buckets(prefix)}
    if description is not _MISSING:
        g["description"] = description
    return g


def _payload(groups):
    return json.dumps({
        "status": "SUCCESS",
        "command": {"name": "usage", "data": {"groups": groups}},
    })


def _parse(groups):
    return aq.parse_usage(_payload(groups), fetched_at=FETCHED)


def _windows(groups):
    res = _parse(groups)
    assert res["available"] is True, f"unavailable: {res['unavailable_reason']}"
    return res["windows"]


def test_real_gemini_description_gives_six_models_in_both_windows():
    ws = _windows([_group("Gemini Models", GEMINI_DESC)])
    assert len(ws) == 2, f"expected 2 windows, got {len(ws)}"
    for w in ws:
        assert w.get("models") == GEMINI_MODELS, f"bad models for {w['label']}"
        assert len(w["models"]) == 6, "expected 6 gemini models"


def test_real_claude_description_gives_two_models_in_both_windows():
    ws = _windows([_group("Claude and GPT models", CLAUDE_DESC, prefix="claude")])
    assert len(ws) == 2, f"expected 2 windows, got {len(ws)}"
    for w in ws:
        assert w.get("models") == CLAUDE_MODELS, f"bad models for {w['label']}"


def test_window_order_and_label_preserved_with_models():
    ws = _windows([_group("Claude and GPT models", CLAUDE_DESC, prefix="claude")])
    labels = [w["label"] for w in ws]
    assert labels == ["Claude and GPT models · 5 часов",
                      "Claude and GPT models · Неделя"], f"labels/order: {labels}"
    assert [w["limit_window_seconds"] for w in ws] == [18000, 604800], "window order"


def test_other_window_values_unchanged_with_models():
    ws = _windows([_group("Gemini Models", GEMINI_DESC)])
    five, weekly = ws
    assert five["label"] == "Gemini · 5 часов", five["label"]
    assert five["remaining_percent"] == 50.0 and five["used_percent"] == 50.0, "5h percent"
    assert five["reset_at"] == "2026-12-02T11:09:27Z", "5h reset"
    assert five["detail"] is None, "5h detail"
    assert weekly["label"] == "Gemini · Неделя", weekly["label"]
    assert weekly["remaining_percent"] == 75.0 and weekly["used_percent"] == 25.0, "weekly percent"
    assert weekly["reset_at"] == "2026-12-08T17:18:25Z", "weekly reset"


def test_key_set_without_description_is_unchanged():
    for ws in (_windows([_group("Gemini Models")]),
               _windows([_group("Gemini Models", "x")])):
        for w in ws:
            assert set(w) == BASE_KEYS, f"keys: {sorted(w)}"


def test_key_set_with_description_is_base_plus_models():
    for w in _windows([_group("Gemini Models", GEMINI_DESC)]):
        assert set(w) == BASE_KEYS | {"models"}, f"keys: {sorted(w)}"


def test_whitespace_empty_and_duplicates_are_cleaned():
    ws = _windows([_group("G Models", PREFIX + "  A ,, B , A ")])
    for w in ws:
        assert w.get("models") == ["A", "B"], f"models: {w.get('models')}"


def test_duplicates_keep_first_occurrence_order():
    ws = _windows([_group("G Models", PREFIX + " C, B, C, A, B")])
    for w in ws:
        assert w.get("models") == ["C", "B", "A"], f"models: {w.get('models')}"


def test_leading_whitespace_in_description_is_stripped_first():
    ws = _windows([_group("G Models", "   " + PREFIX + " A, B  \n")])
    for w in ws:
        assert w.get("models") == ["A", "B"], f"models: {w.get('models')}"


def test_no_space_after_colon_is_accepted():
    ws = _windows([_group("G Models", PREFIX + "A,B")])
    for w in ws:
        assert w.get("models") == ["A", "B"], f"models: {w.get('models')}"


@pytest.mark.parametrize("desc", [
    PREFIX,
    PREFIX + " ",
    PREFIX + " , ,",
    PREFIX + ",,,",
    "x",
    "",
    "   ",
    5,
    None,
    True,
    ["Models within this group: A"],
    {"d": "Models within this group: A"},
    "models within this group: A",
    "MODELS WITHIN THIS GROUP: A",
    "Models within this group A",
    "Models within the group: A",
    "Note. Models within this group: A",
], ids=repr)
def test_invalid_description_has_no_models_key(desc):
    ws = _windows([_group("Gemini Models", desc)])
    assert len(ws) == 2, f"expected 2 windows, got {len(ws)}"
    for w in ws:
        assert "models" not in w, "models key must be absent"
        assert set(w) == BASE_KEYS, f"keys: {sorted(w)}"


def test_missing_description_has_no_models_key():
    for w in _windows([_group("Gemini Models")]):
        assert "models" not in w, "models key must be absent"


def test_mixed_groups_models_only_in_described_group():
    ws = _windows([
        _group("Gemini Models", GEMINI_DESC),
        _group("Plain Models", "x", prefix="plain"),
        _group("Nodesc Models", prefix="nodesc"),
        _group("Claude and GPT models", CLAUDE_DESC, prefix="claude"),
    ])
    assert len(ws) == 8, f"expected 8 windows, got {len(ws)}"
    gem, plain, nodesc, claude = ws[0:2], ws[2:4], ws[4:6], ws[6:8]
    for w in gem:
        assert w.get("models") == GEMINI_MODELS, f"gemini models for {w['label']}"
    for w in plain + nodesc:
        assert "models" not in w, f"unexpected models in {w['label']}"
    for w in claude:
        assert w.get("models") == CLAUDE_MODELS, f"claude models for {w['label']}"
    assert [w["label"] for w in ws] == [
        "Gemini · 5 часов", "Gemini · Неделя",
        "Plain · 5 часов", "Plain · Неделя",
        "Nodesc · 5 часов", "Nodesc · Неделя",
        "Claude and GPT models · 5 часов", "Claude and GPT models · Неделя",
    ], "label order"


def test_windows_get_independent_model_lists():
    five, weekly = _windows([_group("Gemini Models", GEMINI_DESC)])
    assert five["models"] is not weekly["models"], "lists must be separate objects"
    five["models"].append("MUTATED")
    five["models"][0] = "CHANGED"
    assert weekly["models"] == GEMINI_MODELS, "mutating one window changed the other"


def test_models_are_plain_strings():
    for w in _windows([_group("Gemini Models", GEMINI_DESC)]):
        assert isinstance(w["models"], list), "models must be a list"
        assert all(type(m) is str and m == m.strip() and m for m in w["models"]), "bad item"


def test_group_without_valid_buckets_is_still_skipped():
    bad = {"name": "Bad Models", "description": CLAUDE_DESC,
           "buckets": [{"window": "monthly", "remaining_fraction": 1,
                        "reset_time": "2026-12-02T11:09:27Z"}]}
    ws = _windows([bad, _group("Gemini Models", GEMINI_DESC)])
    assert len(ws) == 2, f"expected 2 windows, got {len(ws)}"
    assert all(w["label"].startswith("Gemini") for w in ws), "bad group must yield nothing"
    only_bad = _parse([bad])
    assert only_bad["available"] is False, "expected unavailable"
    assert only_bad["unavailable_reason"] == "no_usage_windows", only_bad["unavailable_reason"]


def test_models_do_not_leak_into_result_top_level():
    res = _parse([_group("Gemini Models", GEMINI_DESC)])
    assert "models" not in res, "top-level models key must not exist"
    assert res["details"] == [], "details must stay empty"
