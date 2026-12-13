"""Voice action mode end-to-end over the real agent/tool pipeline.

A scripted provider proposes a click, the spoken approval gate hears "yes",
and the request executes through ToolService. The desktop tool itself is a
recording double, so no test moves the mouse or captures audio.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from greatsage.chat import ChatSession
from greatsage.core.runtime import Runtime
from tests.integration.test_cli_agent import _RecordingClickTool, write_agent_config


def test_voice_action_approval_executes_through_the_real_pipeline(
    tmp_path: Path,
) -> None:
    runtime = Runtime.create(str(write_agent_config(tmp_path)))
    asyncio.run(runtime.start())
    clicks: list[dict[str, object]] = []
    try:
        registry = runtime.tools.registry()
        assert registry.unregister("gui.click")
        registry.register(_RecordingClickTool(clicks))
        runtime.intelligence.register_mock(
            provider_id="local",
            script=(
                {
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "name": "gui.click",
                            "arguments": {
                                "x": 10,
                                "y": 20,
                                "window": "Chrome",
                            },
                        }
                    ]
                },
                {"content": "Clicked the page."},
            ),
        )
        session = ChatSession(
            runtime.config,
            runtime.intelligence,
            always_on=True,
            agent=runtime.agent,
            action_mode=True,
        )
        spoken: list[str] = []

        answer = session._agent_turn(
            "click the page", speak=spoken.append, listen=lambda: "yes"
        )

        assert answer == "Clicked the page."
        assert clicks == [{"x": 10, "y": 20, "window": "Chrome"}]
        assert any("Approval needed" in line for line in spoken)
    finally:
        asyncio.run(runtime.stop())


def test_voice_action_no_denies_without_executing(tmp_path: Path) -> None:
    runtime = Runtime.create(str(write_agent_config(tmp_path)))
    asyncio.run(runtime.start())
    clicks: list[dict[str, object]] = []
    try:
        registry = runtime.tools.registry()
        assert registry.unregister("gui.click")
        registry.register(_RecordingClickTool(clicks))
        runtime.intelligence.register_mock(
            provider_id="local",
            script=(
                {
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "name": "gui.click",
                            "arguments": {
                                "x": 10,
                                "y": 20,
                                "window": "Chrome",
                            },
                        }
                    ]
                },
                {"content": "I didn't click anything."},
            ),
        )
        session = ChatSession(
            runtime.config,
            runtime.intelligence,
            always_on=True,
            agent=runtime.agent,
            action_mode=True,
        )

        answer = session._agent_turn(
            "click the page", speak=lambda text: None, listen=lambda: "no"
        )

        assert answer == "I didn't click anything."
        assert clicks == []
    finally:
        asyncio.run(runtime.stop())
