"""Draft skill proposals from advisory agent-run trace hints."""

from __future__ import annotations

from typing import Any

from greatsage.skills.models import Skill
from greatsage.skills.promotion import draft_from_sequence, propose_from_suggestions
from greatsage.tools.defaults import register_default_tools
from greatsage.tools.registry import ToolRegistry


def _registry() -> ToolRegistry:
    registry = ToolRegistry()
    register_default_tools(registry)
    return registry


def _skill_suggestion(tool_ids: list[str], runs: int = 3) -> dict[str, Any]:
    return {
        "kind": "skill",
        "action": "save_skill",
        "tool_ids": tool_ids,
        "runs": runs,
        "message": "consider saving it as a skill",
    }


def test_propose_builds_validated_typed_draft_deterministically() -> None:
    registry = _registry()
    suggestions = [
        {"kind": "routing", "action": "prefer_provider", "provider": "nim"},
        _skill_suggestion(["filesystem.list", "filesystem.read"], runs=4),
    ]
    proposals, skipped = propose_from_suggestions(suggestions, registry)
    assert skipped == []
    assert len(proposals) == 1
    draft = proposals[0]
    assert draft["id"].startswith("skill_")
    assert draft["max_risk"] == "low"
    assert draft["metadata"] == {
        "draft": True,
        "source": "agent_run_traces",
        "supporting_runs": 4,
        "tool_ids": ["filesystem.list", "filesystem.read"],
        "generator": "skills_propose_v1",
    }
    params = {p["name"]: p for p in draft["parameters"]}
    assert set(params) == {"s1_path", "s2_path"}
    assert params["s1_path"]["type"] == "string"
    assert params["s1_path"]["required"] is True
    assert params["s2_path"]["type"] == "string"
    assert [s["tool_id"] for s in draft["steps"]] == [
        "filesystem.list",
        "filesystem.read",
    ]
    assert draft["steps"][0]["arguments"] == {"path": "{{s1_path}}"}
    assert draft["steps"][1]["arguments"] == {"path": "{{s2_path}}"}
    # The draft is a valid Skill definition and nothing is saved by proposing.
    Skill.from_dict(draft).validate()
    assert set(draft) == {
        "id",
        "name",
        "description",
        "parameters",
        "steps",
        "max_risk",
        "metadata",
    }
    again, _ = propose_from_suggestions(suggestions, registry)
    assert again == proposals


def test_propose_maps_integer_arguments_and_deduplicates() -> None:
    registry = _registry()
    suggestion = _skill_suggestion(["process.info", "filesystem.list"], runs=2)
    proposals, skipped = propose_from_suggestions(
        [suggestion, suggestion, {"kind": "reliability", "action": "review_provider"}],
        registry,
    )
    assert skipped == []
    assert len(proposals) == 1
    params = {p["name"]: p["type"] for p in proposals[0]["parameters"]}
    assert params == {"s1_pid": "integer", "s2_path": "string"}
    assert proposals[0]["steps"][0]["arguments"] == {"pid": "{{s1_pid}}"}


def test_propose_skips_unrepresentable_or_invalid_sequences_honestly() -> None:
    registry = _registry()
    suggestions = [
        _skill_suggestion(["filesystem.list"], runs=1),
        _skill_suggestion(["filesystem.delete", "system.info"], runs=2),
        _skill_suggestion(["shell.execute", "system.info"], runs=2),
        _skill_suggestion(["filesystem.list", "system.info"], runs=2),
    ]
    proposals, skipped = propose_from_suggestions(suggestions, registry, max_steps=1)
    assert proposals == []
    reasons = {tuple(item["tool_ids"]): item["reason"] for item in skipped}
    assert "fewer than 2" in reasons[("filesystem.list",)]
    assert "unknown tool" in reasons[("filesystem.delete", "system.info")]
    assert "cannot represent" in reasons[("shell.execute", "system.info")]
    assert "max_steps" in reasons[("filesystem.list", "system.info")]

    # Without the step cap the representable sequence becomes a draft while
    # array-argument tools are still refused instead of guessing a shape.
    proposals, skipped = propose_from_suggestions(suggestions, registry, max_steps=12)
    assert [p["metadata"]["tool_ids"] for p in proposals] == [
        ["filesystem.list", "system.info"]
    ]
    assert all(item["reason"] for item in skipped)


def test_draft_refuses_short_and_critical_sequences() -> None:
    registry = _registry()
    draft, reason = draft_from_sequence(["system.info"], 2, registry)
    assert draft is None and reason is not None and "at least 2" in reason
