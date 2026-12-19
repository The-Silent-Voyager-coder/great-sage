"""Great Sage command-line interface.

Commands:

    greatsage config validate [--config PATH]    validate configuration
    greatsage health [--config PATH]             boot the runtime and report health
    greatsage doctor [--probe] [--config PATH]   read-only installation diagnostics
    greatsage ai health [--config PATH]          AI provider health table
    greatsage ai providers [--config PATH]       list registered AI providers
    greatsage ai benchmark [--config PATH]       read-only hardware benchmark
    greatsage memory health [--config PATH]      memory database health
    greatsage memory add --text "…" [--config PATH]
            save one memory (deliberate, auditable; never automatic)
    greatsage memory list [--config PATH]        list memories (filters + ranking)
    greatsage memory get <id> [--config PATH]    show one memory
    greatsage memory delete <id> [--config PATH] delete a memory (auditable)
    greatsage memory stats [--config PATH]       counts by type + subsystem state
    greatsage memory search <query> [--config PATH]
    greatsage memory ingest <path> [--recursive] [--replace] [--config PATH]
            chunk local text documents into semantic memories (explicit only)
    greatsage tools list [--config PATH]         list registered tools
    greatsage tools info <tool> [--config PATH]  tool metadata + schemas
    greatsage tools health [--config PATH]       tool subsystem health
    greatsage tools execute <tool> NAME=VALUE …  run a tool through the security
            pipeline (denied by default; --approve opts into approvals)
    greatsage mcp tools [--config PATH]          show the MCP-exposed tool allowlist
    greatsage mcp serve --stdio [--config PATH]  local MCP server for OpenCode
    greatsage agent health [--config PATH]        agent subsystem health
    greatsage agent run --prompt "…" [--interactive | --control-window TITLE]
            [--control-minutes N] [--control-actions N] [--config PATH]
            run a bounded agent task through the same security pipeline
            (max steps, approvals, limits; --interactive prompts for ASK calls;
            --control-window grants bounded GUI control of one window)
    greatsage delegation health [--config PATH]   delegation subsystem health
    greatsage delegation list [--config PATH]     running tasks then recent results
    greatsage delegation get <task_id> [--config PATH]  snapshot of one task
    greatsage delegation cancel <task_id> [--config PATH]  cancel a running task
    greatsage planning create --goal TEXT [--workspace PATH]  deterministic plan
    greatsage planning get <plan_id> [--config PATH]  show one plan
    greatsage planning list [--config PATH]  list stored plans
    greatsage planning verify <plan_id> [--config PATH]  static check, no execution
    greatsage planning approve <plan_id> [--config PATH]  human gate: draft→ready
    greatsage planning health [--config PATH]  planning subsystem health
    greatsage task run PLAN [--approve] [--verify-only]  bounded plan execution
            (verification first via verify-only; approval recorded, never assumed)
    greatsage hud|status|dashboard [--config PATH]  read-only HUD (local-first,
            zero-cost status/dashboard over health, memory, agent,
            delegation, workspace, planning, task)
    greatsage briefing [--days N] [--config PATH]  deterministic daily brief
    greatsage schedule add|list|remove|tick [--config PATH]  recurring local jobs
            (bounded ticks; no daemon)
    greatsage skills create --file PATH [--config PATH]  save a compiled procedure
    greatsage skills list|get|remove|health [--config PATH]  manage procedures
    greatsage skills run <skill_id> [--param KEY=VALUE ...] [--approve]
            [--params JSON] [--config PATH] [--json]  run bounded steps through
            the tool pipeline (approval never assumed)
    greatsage skills propose [--out DIR] [--config PATH] [--json]
            draft skills from repeated agent-run tool sequences (read-only)
    greatsage skills evaluate <skill_id> [--param KEY=VALUE ...] [--params JSON]
            [--approve]  run one evaluation and record TaskReport evidence
    greatsage skills evaluations|versions <skill_id>  stored evidence / versions
    greatsage skills update <skill_id> --file PATH [--note TEXT]  new version
    greatsage skills rollback <skill_id> --to N    restore a prior version as new
    greatsage telegram health|listen [--config PATH]  remote chat bridge (allowlist)
    greatsage vision health [--config PATH]           vision subsystem health
    greatsage vision capture [--width N] [--height N] [--monitor primary|all|N] [--out PATH]
            capture a bounded local frame (metadata only, never pixels)
    greatsage vision describe [--capture-id ID]       OCR-free stub description
    greatsage voice health [--config PATH]            voice subsystem health
    greatsage voice warmup [--config PATH]            load/cache the configured STT model
    greatsage voice listen (--text TEXT | --audio-path PATH) [--session-id ID]
            transcribe one bounded turn
    greatsage voice speak --text TEXT [--out PATH] [--session-id ID]
            synthesize one bounded utterance (local TTS, WAV)
    greatsage voice shortcut [--name NAME] [--remove] [--act] [--config PATH]
            install/remove a Desktop launcher for hands-free voice
    greatsage chat [--config PATH] [--text] [--always-on] [--act] [--barge-in]
            [--resume [ID]]   conversation loop
            (voice: mic -> transcribe -> generate -> speak -> repeat)
            (always-on: wake-word gated loop; --barge-in needs headphones)
            (--act: spoken requests run through the agent; ASK tools ask
             aloud for an explicit yes/no; requires --always-on)
            (text: type -> generate -> print -> repeat)
            (transcripts persist locally; --history/--show/--forget/
             --clear-history manage them, --no-history keeps a run RAM-only)
    greatsage serve [--background|status|stop] [--config PATH]
            loopback dashboard (foreground by default; status/stop manage a
            detached background process)
    greatsage code [--workspace PATH] [--provider NAME] [--model SELECTOR]
            [--resume SESSION_ID] [--no-color] [--plain] [--config PATH]
            interactive coding terminal: a full-screen native Textual app that
            delegates prompts to OpenCode under Great Sage policy with modal
            one-shot approvals and local saved sessions (--plain line mode)
    greatsage audit tail [--lines N] [--config PATH] [--json]
            read-only view of the newest append-only audit entries
    greatsage audit search QUERY [--limit N] [--config PATH] [--json]
            read-only audit search (newest matches first)
    greatsage agent history [--limit N] [--config PATH] [--json]
            recent terminal agent runs (metadata only; no prompts/model text)
    greatsage traces summary|suggest [--config PATH] [--json]
            zero-cost token/latency/outcome summary and advisory suggestions
            from retained run metadata (no model calls, no automatic changes)

Exit codes: 0 success, 1 general failure, 2 invalid configuration/input.
Memory content is never printed unless --content is passed.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import threading
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

from greatsage import __version__
from greatsage.agent.approval_broker import ApprovalBroker, PendingApproval
from greatsage.agent.models import AgentResult, AgentState
from greatsage.configuration.loader import load_config
from greatsage.core.health import HealthStatus
from greatsage.core.runtime import Runtime
from greatsage.exceptions import (
    AgentUnavailableError,
    AgentValidationError,
    ChatHistoryError,
    ConfigurationError,
    DelegationUnavailableError,
    DelegationValidationError,
    HudValidationError,
    MemoryError,
    MemoryNotFoundError,
    MemoryUnavailableError,
    MemoryValidationError,
    PlanningUnavailableError,
    PlanningValidationError,
    ProviderCapabilityError,
    SageError,
    SchedulerUnavailableError,
    SchedulerValidationError,
    SkillUnavailableError,
    SkillValidationError,
    TaskUnavailableError,
    TaskValidationError,
    ToolNotFoundError,
    ToolPermissionDeniedError,
    ToolUnavailableError,
    ToolValidationError,
    VisionError,
    VisionUnavailableError,
    VisionValidationError,
    VoiceError,
    VoiceUnavailableError,
    VoiceValidationError,
    WorkspaceUnavailableError,
    WorkspaceValidationError,
)
from greatsage.intelligence.benchmark import format_benchmark, run_benchmark
from greatsage.interface.formatting import format_dashboard, format_status
from greatsage.interface.models import MAX_LIMIT, VALID_SECTIONS
from greatsage.interface.service import HudService
from greatsage.memory.models import MemoryType
from greatsage.task.models import TaskState
from greatsage.tools.approval import DeterministicApprovalProvider
from greatsage.tools.control_session import (
    DEFAULT_MAX_ACTIONS,
    DEFAULT_MINUTES,
    ControlSession,
    ScopedControlApprovalProvider,
)
from greatsage.tools.models import ApprovalOutcome, ToolRequest
from greatsage.vision.limits import DEFAULT_HEIGHT as DEFAULT_VISION_HEIGHT
from greatsage.vision.limits import DEFAULT_WIDTH as DEFAULT_VISION_WIDTH
from greatsage.vision.service import VisionService
from greatsage.voice.service import VoiceService

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_INVALID = 2

COMPONENT_LABELS: dict[str, str] = {
    "core": "Core",
    "configuration": "Configuration",
    "event_bus": "Event Bus",
    "service_registry": "Service Registry",
    "storage": "Storage",
    "intelligence": "Intelligence",
    "memory": "Memory",
    "tools": "Tools",
    "agent": "Agent",
    "delegation": "Delegation",
    "workspace": "Workspace",
    "planning": "Planning",
    "task": "Task",
    "skills": "Skills",
    "scheduler": "Scheduler",
    "telegram": "Telegram",
}


def _installed_version() -> str:
    try:
        return version("great-sage")
    except PackageNotFoundError:
        return __version__


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="greatsage",
        description="Great Sage (Wise One) — state your query",
    )
    parser.add_argument("--version", action="version", version=f"greatsage {_installed_version()}")
    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND")

    validate_parser = subparsers.add_parser("config", help="configuration commands")
    validate_sub = validate_parser.add_subparsers(dest="config_command", metavar="SUBCOMMAND")
    validate_cmd = validate_sub.add_parser("validate", help="validate the configuration")
    validate_cmd.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to validate"
    )

    health_parser = subparsers.add_parser("health", help="report runtime component health")
    health_parser.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )

    doctor_parser = subparsers.add_parser(
        "doctor", help="read-only installation diagnostics (no files changed)"
    )
    doctor_parser.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to check"
    )
    doctor_parser.add_argument("--json", action="store_true", help="machine-readable output")
    doctor_parser.add_argument(
        "--probe",
        action="store_true",
        help="also probe the configured local Ollama endpoint (loopback GET)",
    )

    briefing_parser = subparsers.add_parser(
        "briefing", help="deterministic daily brief: health, episodes, tasks, plans"
    )
    briefing_parser.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    briefing_parser.add_argument("--json", action="store_true", help="machine-readable output")
    briefing_parser.add_argument(
        "--content", action="store_true", help="include memory content"
    )
    briefing_parser.add_argument(
        "--days",
        metavar="N",
        type=int,
        default=1,
        help="episodic look-back in days (must be >= 1; default 1)",
    )

    serve_parser = subparsers.add_parser(
        "serve",
        help="local control plane (loopback dashboard + human approvals)",
    )
    serve_parser.add_argument(
        "serve_command",
        nargs="?",
        choices=("status", "stop"),
        default=None,
        help="status or stop the background control plane",
    )
    serve_parser.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    serve_parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="loopback host (default: 127.0.0.1; localhost accepted)",
    )
    serve_parser.add_argument(
        "--port", type=int, default=8765, help="local port (default: 8765)"
    )
    serve_parser.add_argument(
        "--background",
        action="store_true",
        help="start a detached background server and return",
    )

    code_parser = subparsers.add_parser(
        "code",
        help="interactive coding terminal (delegated to OpenCode, modal one-shot approvals)",
    )
    code_parser.add_argument(
        "--workspace",
        metavar="PATH",
        default=None,
        help="working directory for delegated coding tasks (default: current directory)",
    )
    code_parser.add_argument(
        "--provider",
        metavar="NAME",
        default=None,
        help="delegation provider id (default: delegation.default_provider)",
    )
    code_parser.add_argument(
        "--model",
        metavar="SELECTOR",
        default=None,
        help="model selector for delegated sessions (provider/model#variant)",
    )
    code_parser.add_argument(
        "--resume",
        metavar="SESSION_ID",
        default=None,
        help="resume a saved local code session",
    )
    code_parser.add_argument(
        "--no-color",
        action="store_true",
        help="disable colors and use plain line-oriented output",
    )
    code_parser.add_argument(
        "--plain",
        action="store_true",
        help="use plain scrollable line-oriented output instead of the full-screen TUI",
    )
    code_parser.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )

    audit_parser = subparsers.add_parser(
        "audit", help="read-only audit log inspection"
    )
    audit_sub = audit_parser.add_subparsers(dest="audit_command", metavar="SUBCOMMAND")
    audit_tail = audit_sub.add_parser("tail", help="show the newest audit entries")
    audit_tail.add_argument(
        "--lines", type=int, default=20, metavar="N", help="number of entries (default 20)"
    )
    audit_tail.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    audit_tail.add_argument("--json", action="store_true", help="machine-readable output")
    audit_search = audit_sub.add_parser("search", help="search audit entries (newest first)")
    audit_search.add_argument("query", metavar="QUERY", help="case-insensitive text to find")
    audit_search.add_argument(
        "--limit", type=int, default=50, metavar="N", help="maximum matches (default 50)"
    )
    audit_search.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    audit_search.add_argument("--json", action="store_true", help="machine-readable output")

    chat_parser = subparsers.add_parser("chat", help="conversation loop (voice or text)")
    chat_parser.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    chat_parser.add_argument(
        "--text", action="store_true", help="text mode: type input instead of voice"
    )
    chat_parser.add_argument(
        "--device", type=int, default=None,
        help="microphone device index (run with --list-devices to see options)",
    )
    chat_parser.add_argument(
        "--list-devices", action="store_true",
        help="list available audio devices and exit",
    )
    chat_parser.add_argument(
        "--test-mic", action="store_true",
        help="show live mic levels for 5s (speak to test) and exit",
    )
    chat_parser.add_argument(
        "--provider", metavar="NAME", default=None,
        help="AI provider override (e.g. 'opencode' to route via OpenCode)",
    )
    chat_parser.add_argument(
        "--always-on", action="store_true",
        help="wake-gated always-on voice loop (say the wake word)",
    )
    chat_parser.add_argument(
        "--act", action="store_true",
        help="action mode: route voice requests through the bounded agent; "
        "every ASK tool asks aloud for yes/no (requires --always-on)",
    )
    chat_parser.add_argument(
        "--barge-in", action="store_true",
        help="stop a reply when you talk over it (headphones; off by default "
        "because speakers feed the voice back into the mic)",
    )
    chat_parser.add_argument(
        "--resume", nargs="?", const="latest", default=None, metavar="SESSION_ID",
        help="resume a stored conversation (default: the most recent session)",
    )
    chat_parser.add_argument(
        "--no-history", action="store_true",
        help="do not save this conversation to local chat history",
    )
    chat_parser.add_argument(
        "--history", action="store_true",
        help="list stored chat sessions and exit",
    )
    chat_parser.add_argument(
        "--show", metavar="SESSION_ID", default=None,
        help="print one stored conversation and exit",
    )
    chat_parser.add_argument(
        "--forget", metavar="SESSION_ID", default=None,
        help="delete one stored conversation and exit",
    )
    chat_parser.add_argument(
        "--clear-history", action="store_true",
        help="delete all stored conversations (requires --yes)",
    )
    chat_parser.add_argument(
        "--yes", action="store_true",
        help="confirm an explicit destructive history action",
    )
    chat_parser.add_argument(
        "--json", action="store_true",
        help="machine-readable output for --history or --show",
    )

    ai_parser = subparsers.add_parser("ai", help="AI provider commands")
    ai_sub = ai_parser.add_subparsers(dest="ai_command", metavar="SUBCOMMAND")

    ai_health = ai_sub.add_parser("health", help="report AI provider health")
    ai_health.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    ai_health.add_argument("--json", action="store_true", help="machine-readable output")

    ai_providers = ai_sub.add_parser("providers", help="list registered AI providers")
    ai_providers.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    ai_providers.add_argument("--json", action="store_true", help="machine-readable output")

    ai_benchmark = ai_sub.add_parser("benchmark", help="read-only hardware benchmark")
    ai_benchmark.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    ai_benchmark.add_argument("--json", action="store_true", help="machine-readable output")

    memory_parser = subparsers.add_parser("memory", help="memory commands")
    memory_sub = memory_parser.add_subparsers(dest="memory_command", metavar="SUBCOMMAND")

    mem_health = memory_sub.add_parser("health", help="report memory subsystem health")
    mem_health.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    mem_health.add_argument("--json", action="store_true", help="machine-readable output")

    mem_add = memory_sub.add_parser("add", help="save one memory (deliberate, auditable)")
    mem_add.add_argument(
        "--text", metavar="TEXT", required=True,
        help="memory text to save (writes are deliberate, never automatic)",
    )
    mem_add.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    mem_add.add_argument("--json", action="store_true", help="machine-readable output")
    mem_add.add_argument(
        "--show-content", action="store_true",
        help="include the saved content in the output (hidden by default)",
    )
    mem_add.add_argument(
        "--type", metavar="TYPE", default="long_term",
        help=f"memory type in {sorted(t.value for t in MemoryType)} (default long_term)",
    )
    mem_add.add_argument("--source", metavar="SOURCE", default="user", help="source label")
    mem_add.add_argument(
        "--provenance", metavar="KIND", default="user_explicit", help="provenance kind"
    )
    mem_add.add_argument(
        "--confidence", metavar="VALUE", type=float, default=None,
        help="confidence 0.0..1.0 (default: memory.default_confidence)",
    )
    mem_add.add_argument("--session", metavar="ID", default=None, help="session isolation context")
    mem_add.add_argument(
        "--expires-at", metavar="ISO8601", default=None,
        help="future expiry with a timezone offset (e.g. 2027-01-01T00:00:00+00:00)",
    )

    mem_list = memory_sub.add_parser("list", help="list memories (ranked)")
    mem_list.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    mem_list.add_argument("--json", action="store_true", help="machine-readable output")
    mem_list.add_argument("--content", action="store_true", help="include memory content")
    _add_memory_filter_args(mem_list)

    mem_get = memory_sub.add_parser("get", help="show one memory by id")
    mem_get.add_argument("memory_id", metavar="ID", help="memory id")
    mem_get.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    mem_get.add_argument("--json", action="store_true", help="machine-readable output")
    mem_get.add_argument("--content", action="store_true", help="include memory content")
    mem_get.add_argument("--include-expired", action="store_true", help="allow expired memories")
    mem_get.add_argument("--include-deleted", action="store_true", help="allow deleted memories")

    mem_delete = memory_sub.add_parser("delete", help="delete memory(ies) — auditable")
    mem_delete.add_argument("memory_id", metavar="ID", nargs="?", help="memory id to delete")
    mem_delete.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    mem_delete.add_argument("--json", action="store_true", help="machine-readable output")
    _add_memory_filter_args(mem_delete)
    mem_delete.add_argument(
        "--yes",
        action="store_true",
        help="confirm bulk deletion by filters (required for bulk deletes)",
    )

    mem_stats = memory_sub.add_parser("stats", help="memory counts and subsystem state")
    mem_stats.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    mem_stats.add_argument("--json", action="store_true", help="machine-readable output")

    mem_search = memory_sub.add_parser("search", help="full-text search (FTS5 or LIKE)")
    mem_search.add_argument("query", metavar="QUERY", help="search text")
    mem_search.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    mem_search.add_argument("--json", action="store_true", help="machine-readable output")
    mem_search.add_argument("--content", action="store_true", help="include memory content")
    mem_search.add_argument("--semantic", action="store_true", help="rank by embedding similarity (needs memory.embeddings_enabled)")  # noqa: E501
    _add_memory_filter_args(mem_search)

    mem_digest = memory_sub.add_parser(
        "digest", help="daily rollup of episodic memories (deterministic, no AI)"
    )
    mem_digest.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    mem_digest.add_argument("--json", action="store_true", help="machine-readable output")
    mem_digest.add_argument("--content", action="store_true", help="include memory content")
    mem_digest.add_argument(
        "--session", metavar="ID", default=None, help="only episodes from this session"
    )
    mem_digest.add_argument(
        "--days",
        metavar="N",
        type=int,
        default=7,
        help="look back N days (must be >= 1; default 7)",
    )

    mem_reindex = memory_sub.add_parser(
        "reindex", help="backfill embedding vectors for memories missing them"
    )
    mem_reindex.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    mem_reindex.add_argument("--json", action="store_true", help="machine-readable output")
    mem_reindex.add_argument(
        "--limit", metavar="N", type=int, default=500, help="max memories to embed (default 500)"
    )

    mem_ingest = memory_sub.add_parser(
        "ingest", help="ingest local text documents into semantic memory chunks"
    )
    mem_ingest.add_argument(
        "path", metavar="PATH", help="file or directory inside configured allowed roots"
    )
    mem_ingest.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    mem_ingest.add_argument("--json", action="store_true", help="machine-readable output")
    mem_ingest.add_argument(
        "--recursive", action="store_true", help="descend into subdirectories"
    )
    mem_ingest.add_argument(
        "--replace",
        action="store_true",
        help="remove that document's existing chunks before adding new ones",
    )
    mem_ingest.add_argument(
        "--max-files", metavar="N", type=int, default=50,
        help="maximum files to examine (default 50, max 200)",
    )
    mem_ingest.add_argument(
        "--max-file-bytes", metavar="N", type=int, default=524288,
        help="skip files larger than this (default 524288, max 2097152)",
    )
    mem_ingest.add_argument(
        "--chunk-chars", metavar="N", type=int, default=1200,
        help="maximum characters per chunk (default 1200, range 200..4000)",
    )
    mem_ingest.add_argument(
        "--max-chunks", metavar="N", type=int, default=500,
        help="maximum new chunks per run (default 500, max 2000)",
    )
    mem_ingest.add_argument(
        "--confidence", metavar="VALUE", type=float, default=None,
        help="confidence for ingested chunks (default: memory.default_confidence)",
    )

    tools_parser = subparsers.add_parser("tools", help="tool commands")
    tools_sub = tools_parser.add_subparsers(dest="tools_command", metavar="SUBCOMMAND")

    tools_list = tools_sub.add_parser("list", help="list registered tools")
    tools_list.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    tools_list.add_argument("--json", action="store_true", help="machine-readable output")

    tools_info = tools_sub.add_parser("info", help="tool metadata and schemas")
    tools_info.add_argument("tool_id", metavar="TOOL", help="tool id")
    tools_info.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    tools_info.add_argument("--json", action="store_true", help="machine-readable output")

    tools_health = tools_sub.add_parser("health", help="report tool subsystem health")
    tools_health.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    tools_health.add_argument("--json", action="store_true", help="machine-readable output")

    tools_execute = tools_sub.add_parser(
        "execute",
        help="run a tool through the security pipeline (denied unless --approve)",
    )
    tools_execute.add_argument("tool_id", metavar="TOOL", help="tool id")
    tools_execute.add_argument(
        "assignments", metavar="NAME=VALUE", nargs="*", help="arguments (JSON values)"
    )
    tools_execute.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    tools_execute.add_argument("--json", action="store_true", help="machine-readable output")
    tools_execute.add_argument(
        "--approve",
        action="store_true",
        help="use an approving approval provider (default: denials)",
    )
    tools_execute.add_argument("--session-id", default=None, help="session isolation context")

    mcp_parser = subparsers.add_parser(
        "mcp", help="local MCP server for OpenCode and other MCP clients"
    )
    mcp_sub = mcp_parser.add_subparsers(dest="mcp_command", metavar="SUBCOMMAND")
    mcp_serve = mcp_sub.add_parser(
        "serve", help="serve the configured tool allowlist over stdio"
    )
    mcp_serve.add_argument(
        "--stdio",
        action="store_true",
        help="use JSON-RPC over stdin/stdout (currently the only transport)",
    )
    mcp_serve.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    mcp_tools = mcp_sub.add_parser("tools", help="show the MCP-exposed tools")
    mcp_tools.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    mcp_tools.add_argument("--json", action="store_true", help="machine-readable output")

    agent_parser = subparsers.add_parser("agent", help="agent commands")
    agent_sub = agent_parser.add_subparsers(dest="agent_command", metavar="SUBCOMMAND")

    agent_health = agent_sub.add_parser("health", help="report agent subsystem health")
    agent_health.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    agent_health.add_argument("--json", action="store_true", help="machine-readable output")

    agent_run = agent_sub.add_parser(
        "run",
        help="run a bounded agent task through the security pipeline",
    )
    agent_run.add_argument(
        "--prompt", metavar="TEXT", required=True, help="task prompt for the agent"
    )
    agent_run.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    agent_run.add_argument("--json", action="store_true", help="machine-readable output")
    agent_run.add_argument(
        "--session-id", default=None, help="session isolation context (default: new)"
    )
    agent_run.add_argument("--provider", default=None, help="provider to use (default: auto)")
    agent_run.add_argument("--model", default=None, help="model name override")
    agent_run.add_argument(
        "--max-steps", type=int, default=None, help="override the step limit (bounded)"
    )
    agent_run.add_argument(
        "--interactive",
        action="store_true",
        help="prompt on stdin for each ASK-level tool call (deny on EOF/timeout)",
    )
    agent_run.add_argument(
        "--control-window",
        metavar="TITLE",
        default=None,
        help="scoped desktop-control grant: auto-approve clicks/types that "
        "exactly name this foreground window, within time/action limits",
    )
    agent_run.add_argument(
        "--control-minutes",
        type=float,
        default=DEFAULT_MINUTES,
        help=f"control-session lifetime in minutes (default {DEFAULT_MINUTES:g}, max 15)",
    )
    agent_run.add_argument(
        "--control-actions",
        type=int,
        default=DEFAULT_MAX_ACTIONS,
        help=f"control-session action cap (default {DEFAULT_MAX_ACTIONS}, max 100)",
    )

    agent_history = agent_sub.add_parser(
        "history", help="recent terminal agent runs (metadata only)"
    )
    agent_history.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    agent_history.add_argument("--json", action="store_true", help="machine-readable output")
    agent_history.add_argument(
        "--limit", type=int, default=20, metavar="N", help="maximum entries (default 20)"
    )

    traces_parser = subparsers.add_parser(
        "traces", help="agent trace summaries and advisory suggestions"
    )
    traces_sub = traces_parser.add_subparsers(dest="traces_command", metavar="SUBCOMMAND")
    traces_summary = traces_sub.add_parser(
        "summary", help="token, latency, and outcome summary from run history"
    )
    traces_summary.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    traces_summary.add_argument("--json", action="store_true", help="machine-readable output")
    traces_suggest = traces_sub.add_parser(
        "suggest", help="deterministic routing/skill suggestions (advisory only)"
    )
    traces_suggest.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    traces_suggest.add_argument("--json", action="store_true", help="machine-readable output")

    delegation_parser = subparsers.add_parser("delegation", help="delegation commands")
    delegation_sub = delegation_parser.add_subparsers(
        dest="delegation_command", metavar="SUBCOMMAND"
    )

    delegation_health = delegation_sub.add_parser(
        "health", help="report delegation subsystem health"
    )
    delegation_health.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    delegation_health.add_argument(
        "--json", action="store_true", help="machine-readable output"
    )

    delegation_list = delegation_sub.add_parser(
        "list", help="running tasks then recent results"
    )
    delegation_list.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    delegation_list.add_argument(
        "--json", action="store_true", help="machine-readable output"
    )
    delegation_list.add_argument(
        "--limit", type=int, default=50, help="maximum entries (default: 50)"
    )

    delegation_get = delegation_sub.add_parser(
        "get", help="snapshot of one delegation task"
    )
    delegation_get.add_argument("task_id", metavar="TASK_ID", help="delegation task id")
    delegation_get.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    delegation_get.add_argument(
        "--json", action="store_true", help="machine-readable output"
    )

    delegation_cancel = delegation_sub.add_parser(
        "cancel", help="cancel a running delegation (best-effort)"
    )
    delegation_cancel.add_argument(
        "task_id", metavar="TASK_ID", help="delegation task id"
    )
    delegation_cancel.add_argument(
        "--config", metavar="PATH", default=None, help="configuration file to use"
    )
    delegation_cancel.add_argument(
        "--json", action="store_true", help="machine-readable output"
    )

    workspace_parser = subparsers.add_parser("workspace", help="workspace commands")
    workspace_sub = workspace_parser.add_subparsers(dest="workspace_command", metavar="SUBCOMMAND")

    workspace_scan = workspace_sub.add_parser("scan", help="scan a workspace directory")
    workspace_scan.add_argument("path", nargs="?", default=None, help="workspace path (default: configured working_directory)")  # noqa: E501
    workspace_scan.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    workspace_scan.add_argument("--json", action="store_true", help="machine-readable output")

    workspace_info = workspace_sub.add_parser("info", help="show latest workspace info")
    workspace_info.add_argument("--id", dest="workspace_id", default=None, help="workspace id")
    workspace_info.add_argument("--path", dest="workspace_path", default=None, help="workspace root path")  # noqa: E501
    workspace_info.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    workspace_info.add_argument("--json", action="store_true", help="machine-readable output")

    workspace_health = workspace_sub.add_parser("health", help="workspace subsystem health")
    workspace_health.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    workspace_health.add_argument("--json", action="store_true", help="machine-readable output")

    task_parser = subparsers.add_parser("task", help="task commands")
    task_sub = task_parser.add_subparsers(dest="task_command", metavar="SUBCOMMAND")

    task_run = task_sub.add_parser("run", help="run a plan file (bounded execution)")
    task_run.add_argument("plan", metavar="PLAN", help="plan file (.yaml/.json) or plan_id")
    task_run.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    task_run.add_argument("--json", action="store_true", help="machine-readable output")
    task_run.add_argument("--approve", action="store_true", help="record explicit human approval for this run (required before high-risk steps are trusted; never assumed)")  # noqa: E501
    task_run.add_argument("--verify-only", action="store_true", help="statically verify the plan and exit without executing any tool")  # noqa: E501

    task_resume = task_sub.add_parser("resume", help="resume a paused task")
    task_resume.add_argument("task_id", metavar="TASK_ID", help="task id to resume")
    task_resume.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    task_resume.add_argument("--json", action="store_true", help="machine-readable output")
    task_resume.add_argument("--approve", action="store_true", help="record explicit human approval for this resume (never assumed)")  # noqa: E501

    task_list = task_sub.add_parser("list", help="list tasks")
    task_list.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    task_list.add_argument("--json", action="store_true", help="machine-readable output")
    task_list.add_argument("--limit", type=int, default=50, help="max entries (default: 50)")

    task_get = task_sub.add_parser("get", help="get a task by id")
    task_get.add_argument("task_id", metavar="TASK_ID", help="task id")
    task_get.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    task_get.add_argument("--json", action="store_true", help="machine-readable output")

    task_cancel = task_sub.add_parser("cancel", help="cancel a task")
    task_cancel.add_argument("task_id", metavar="TASK_ID", help="task id")
    task_cancel.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    task_cancel.add_argument("--json", action="store_true", help="machine-readable output")

    task_health = task_sub.add_parser("health", help="task subsystem health")
    task_health.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    task_health.add_argument("--json", action="store_true", help="machine-readable output")

    planning_parser = subparsers.add_parser("planning", help="planning commands")
    planning_sub = planning_parser.add_subparsers(dest="planning_command", metavar="SUBCOMMAND")  # noqa: E501

    planning_create = planning_sub.add_parser("create", help="create a deterministic plan from a goal")  # noqa: E501
    planning_create.add_argument("--goal", metavar="TEXT", required=True, help="goal to decompose into steps")  # noqa: E501
    planning_create.add_argument("--workspace", metavar="PATH", default=None, help="workspace root for file-targeted steps")  # noqa: E501
    planning_create.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    planning_create.add_argument("--json", action="store_true", help="machine-readable output")

    planning_get = planning_sub.add_parser("get", help="get a plan by id")
    planning_get.add_argument("plan_id", metavar="PLAN_ID", help="plan id")
    planning_get.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    planning_get.add_argument("--json", action="store_true", help="machine-readable output")

    planning_list = planning_sub.add_parser("list", help="list stored plans")
    planning_list.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    planning_list.add_argument("--json", action="store_true", help="machine-readable output")

    planning_verify = planning_sub.add_parser("verify", help="statically verify a plan (no tool execution)")  # noqa: E501
    planning_verify.add_argument("plan_id", metavar="PLAN_ID", help="plan id")
    planning_verify.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    planning_verify.add_argument("--json", action="store_true", help="machine-readable output")

    planning_approve = planning_sub.add_parser("approve", help="human gate: verify then move a draft plan to ready")  # noqa: E501
    planning_approve.add_argument("plan_id", metavar="PLAN_ID", help="plan id")
    planning_approve.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    planning_approve.add_argument("--json", action="store_true", help="machine-readable output")

    planning_health = planning_sub.add_parser("health", help="planning subsystem health")
    planning_health.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    planning_health.add_argument("--json", action="store_true", help="machine-readable output")

    schedule_parser = subparsers.add_parser("schedule", help="recurring local jobs (bounded ticks)")
    schedule_sub = schedule_parser.add_subparsers(dest="schedule_command", metavar="SUBCOMMAND")

    schedule_add = schedule_sub.add_parser("add", help="add a recurring schedule")
    schedule_add.add_argument("--name", metavar="NAME", required=True, help="schedule name")
    schedule_add.add_argument("--kind", metavar="KIND", required=True, help="briefing | tool | skill | agent")  # noqa: E501
    schedule_add.add_argument("--every", metavar="SECONDS", type=int, required=True, help="interval in seconds (>= 60)")  # noqa: E501
    schedule_add.add_argument("--days", metavar="N", type=int, default=1, help="briefing look-back days (briefing kind)")  # noqa: E501
    schedule_add.add_argument("--out", metavar="PATH", default=None, help="briefing JSON output path (inside allowed roots)")  # noqa: E501
    schedule_add.add_argument("--tool", metavar="TOOL_ID", default=None, help="tool id (tool kind)")  # noqa: E501
    schedule_add.add_argument("--args", metavar="JSON", default="{}", help="tool arguments as JSON (tool kind)")  # noqa: E501
    schedule_add.add_argument("--skill", metavar="SKILL_ID", default=None, help="skill id (skill kind)")  # noqa: E501
    schedule_add.add_argument("--params", metavar="JSON", default=None, help="skill params as JSON (skill kind)")  # noqa: E501
    schedule_add.add_argument("--prompt", metavar="TEXT", default=None, help="bounded prompt (agent kind)")  # noqa: E501
    schedule_add.add_argument("--provider", metavar="NAME", default=None, help="provider hint (agent kind)")  # noqa: E501
    schedule_add.add_argument("--model", metavar="NAME", default=None, help="model hint (agent kind)")  # noqa: E501
    schedule_add.add_argument("--max-steps", metavar="N", type=int, default=None, help="step limit 1..25 (agent kind)")  # noqa: E501
    schedule_add.add_argument("--allowed-tools", metavar="LIST", default=None, help="comma-separated tool allowlist (tightens only)")  # noqa: E501
    schedule_add.add_argument("--quiet-hours", metavar="START-END", default=None, help="local quiet window HH:MM-HH:MM (ticks skipped)")  # noqa: E501
    schedule_add.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    schedule_add.add_argument("--json", action="store_true", help="machine-readable output")

    schedule_list = schedule_sub.add_parser("list", help="list schedules")
    schedule_list.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    schedule_list.add_argument("--json", action="store_true", help="machine-readable output")

    schedule_remove = schedule_sub.add_parser("remove", help="remove a schedule by id")
    schedule_remove.add_argument("schedule_id", metavar="ID", help="schedule id")
    schedule_remove.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    schedule_remove.add_argument("--json", action="store_true", help="machine-readable output")

    schedule_tick = schedule_sub.add_parser("tick", help="run due schedules once (no daemon)")
    schedule_tick.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    schedule_tick.add_argument("--json", action="store_true", help="machine-readable output")

    schedule_health = schedule_sub.add_parser("health", help="scheduler subsystem health")
    schedule_health.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    schedule_health.add_argument("--json", action="store_true", help="machine-readable output")

    skills_parser = subparsers.add_parser("skills", help="compiled procedures (skills)")  # noqa: E501
    skills_sub = skills_parser.add_subparsers(dest="skills_command", metavar="SUBCOMMAND")  # noqa: E501
    skills_create = skills_sub.add_parser("create", help="save a skill from a YAML/JSON definition file")  # noqa: E501
    skills_create.add_argument("--file", metavar="PATH", required=True, help="skill definition file")  # noqa: E501
    skills_create.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    skills_create.add_argument("--json", action="store_true", help="machine-readable output")  # noqa: E501
    skills_list = skills_sub.add_parser("list", help="list saved skills")
    skills_list.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    skills_list.add_argument("--json", action="store_true", help="machine-readable output")  # noqa: E501
    skills_get = skills_sub.add_parser("get", help="show one skill definition")
    skills_get.add_argument("skill_id", metavar="SKILL_ID", help="skill id or exact name")  # noqa: E501
    skills_get.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    skills_get.add_argument("--json", action="store_true", help="machine-readable output")  # noqa: E501
    skills_remove = skills_sub.add_parser("remove", help="remove a skill from the catalog")
    skills_remove.add_argument("skill_id", metavar="SKILL_ID", help="skill id")
    skills_remove.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    skills_remove.add_argument("--json", action="store_true", help="machine-readable output")  # noqa: E501
    skills_run = skills_sub.add_parser("run", help="run a skill through the secure task pipeline")  # noqa: E501
    skills_run.add_argument("skill_id", metavar="SKILL_ID", help="skill id")
    skills_run.add_argument("--param", metavar="KEY=VALUE", action="append", default=None, help="parameter value (repeatable; coerced by declared type)")  # noqa: E501
    skills_run.add_argument("--params", metavar="JSON", default=None, help="parameters as a JSON object (typed)")  # noqa: E501
    skills_run.add_argument("--approve", action="store_true", help="explicit approval for this run only (critical tools remain denied)")  # noqa: E501
    skills_run.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    skills_run.add_argument("--json", action="store_true", help="machine-readable output")  # noqa: E501
    skills_health = skills_sub.add_parser("health", help="skills subsystem health")
    skills_health.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    skills_health.add_argument("--json", action="store_true", help="machine-readable output")  # noqa: E501
    skills_propose = skills_sub.add_parser(
        "propose", help="draft skills from repeated agent-run tool sequences (read-only)"
    )
    skills_propose.add_argument("--out", metavar="DIR", default=None, help="write one YAML draft per proposal into DIR (never overwrites)")  # noqa: E501
    skills_propose.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    skills_propose.add_argument("--json", action="store_true", help="machine-readable output")  # noqa: E501
    skills_evaluate = skills_sub.add_parser(
        "evaluate", help="run one compiled evaluation and record TaskReport evidence"
    )
    skills_evaluate.add_argument("skill_id", metavar="SKILL_ID", help="skill id or exact name")  # noqa: E501
    skills_evaluate.add_argument("--param", metavar="KEY=VALUE", action="append", default=None, help="parameter value (repeatable; coerced by declared type)")  # noqa: E501
    skills_evaluate.add_argument("--params", metavar="JSON", default=None, help="parameters as a JSON object (typed)")  # noqa: E501
    skills_evaluate.add_argument("--approve", action="store_true", help="explicit approval for this evaluation run only (critical tools remain denied)")  # noqa: E501
    skills_evaluate.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    skills_evaluate.add_argument("--json", action="store_true", help="machine-readable output")  # noqa: E501
    skills_evaluations = skills_sub.add_parser(
        "evaluations", help="list stored evaluation evidence for a skill"
    )
    skills_evaluations.add_argument("skill_id", metavar="SKILL_ID", help="skill id or exact name")  # noqa: E501
    skills_evaluations.add_argument("--limit", type=int, default=20, metavar="N", help="maximum entries (default 20)")  # noqa: E501
    skills_evaluations.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    skills_evaluations.add_argument("--json", action="store_true", help="machine-readable output")  # noqa: E501
    skills_versions = skills_sub.add_parser(
        "versions", help="list saved definition versions for a skill"
    )
    skills_versions.add_argument("skill_id", metavar="SKILL_ID", help="skill id or exact name")  # noqa: E501
    skills_versions.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    skills_versions.add_argument("--json", action="store_true", help="machine-readable output")  # noqa: E501
    skills_update = skills_sub.add_parser(
        "update", help="replace a skill definition (creates a new stored version)"
    )
    skills_update.add_argument("skill_id", metavar="SKILL_ID", help="skill id or exact name")  # noqa: E501
    skills_update.add_argument("--file", metavar="PATH", required=True, help="updated skill definition file")  # noqa: E501
    skills_update.add_argument("--note", metavar="TEXT", default="", help="short version note (redacted, bounded)")  # noqa: E501
    skills_update.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    skills_update.add_argument("--json", action="store_true", help="machine-readable output")  # noqa: E501
    skills_rollback = skills_sub.add_parser(
        "rollback", help="restore a prior skill definition version as a new version"
    )
    skills_rollback.add_argument("skill_id", metavar="SKILL_ID", help="skill id or exact name")  # noqa: E501
    skills_rollback.add_argument("--to", type=int, required=True, metavar="N", help="version number to restore")  # noqa: E501
    skills_rollback.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    skills_rollback.add_argument("--json", action="store_true", help="machine-readable output")  # noqa: E501

    telegram_parser = subparsers.add_parser("telegram", help="remote chat bridge commands")
    telegram_sub = telegram_parser.add_subparsers(dest="telegram_command", metavar="SUBCOMMAND")

    telegram_health = telegram_sub.add_parser("health", help="telegram bridge health")
    telegram_health.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    telegram_health.add_argument("--json", action="store_true", help="machine-readable output")

    telegram_listen = telegram_sub.add_parser("listen", help="poll Telegram and answer allowlisted chats (bounded)")  # noqa: E501
    telegram_listen.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    telegram_listen.add_argument("--json", action="store_true", help="machine-readable output")
    telegram_listen.add_argument("--content", action="store_true", help="include memory content in /briefing replies")  # noqa: E501
    telegram_listen.add_argument("--once", action="store_true", help="single poll round then exit")
    telegram_listen.add_argument("--for", metavar="SECONDS", dest="for_seconds", type=float, default=300.0, help="listen budget in seconds")  # noqa: E501

    for hud_command, hud_help in (
        ("hud", "read-only HUD dashboard (all sections)"),
        ("status", "read-only HUD status (compact health summary)"),
        ("dashboard", "read-only HUD dashboard (all sections)"),
    ):
        hud_parser = subparsers.add_parser(hud_command, help=hud_help)
        hud_parser.add_argument(
            "--config", metavar="PATH", default=None, help="configuration file to use"
        )
        hud_parser.add_argument("--json", action="store_true", help="machine-readable output")
        hud_parser.add_argument(
            "--limit", type=int, default=5, help=f"max list entries per section (1..{MAX_LIMIT})"
        )
        hud_parser.add_argument(
            "--section",
            metavar="SECTION",
            action="append",
            default=None,
            dest="sections",
            help=f"restrict to section(s) in {list(VALID_SECTIONS)} (repeatable)",
        )
    vision_parser = subparsers.add_parser("vision", help="vision commands")
    vision_sub = vision_parser.add_subparsers(dest="vision_command", metavar="SUBCOMMAND")

    vision_health = vision_sub.add_parser("health", help="vision subsystem health")
    vision_health.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    vision_health.add_argument("--json", action="store_true", help="machine-readable output")

    vision_capture = vision_sub.add_parser("capture", help="capture a bounded local frame")
    vision_capture.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    vision_capture.add_argument("--json", action="store_true", help="machine-readable output")
    vision_capture.add_argument("--width", type=int, default=None, help="frame width (bounded)")
    vision_capture.add_argument("--height", type=int, default=None, help="frame height (bounded)")
    vision_capture.add_argument(
        "--monitor", default="primary",
        help="primary, all, or a 1-based monitor number (default: primary)",
    )
    vision_capture.add_argument("--out", metavar="PATH", default=None, help="extra .bmp copy (must be inside allowed roots)")  # noqa: E501
    vision_capture.add_argument("--session-id", default=None, help="session capture-budget context")  # noqa: E501

    vision_describe = vision_sub.add_parser("describe", help="stub description of a capture")  # noqa: E501
    vision_describe.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    vision_describe.add_argument("--json", action="store_true", help="machine-readable output")
    vision_describe.add_argument("--capture-id", default=None, help="capture id (default: latest)")
    vision_describe.add_argument("--max-regions", type=int, default=None, help="region cap (bounded)")  # noqa: E501
    vision_describe.add_argument("--session-id", default=None, help="session isolation context")

    voice_parser = subparsers.add_parser("voice", help="voice commands")
    voice_sub = voice_parser.add_subparsers(dest="voice_command", metavar="SUBCOMMAND")

    voice_health = voice_sub.add_parser("health", help="voice subsystem health")
    voice_health.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    voice_health.add_argument("--json", action="store_true", help="machine-readable output")

    voice_warmup = voice_sub.add_parser("warmup", help="load/cache the configured STT model")  # noqa: E501
    voice_warmup.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    voice_warmup.add_argument("--json", action="store_true", help="machine-readable output")

    voice_listen = voice_sub.add_parser("listen", help="transcribe one bounded turn")  # noqa: E501
    voice_listen.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    voice_listen.add_argument("--json", action="store_true", help="machine-readable output")
    voice_listen.add_argument("--text", default=None, help="text to transcribe (dictation stub)")  # noqa: E501
    voice_listen.add_argument("--audio-path", default=None, help="WAV file to transcribe")  # noqa: E501
    voice_listen.add_argument("--session-id", default=None, help="session turn-budget context")  # noqa: E501

    voice_speak = voice_sub.add_parser("speak", help="synthesize one bounded utterance")  # noqa: E501
    voice_speak.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    voice_speak.add_argument("--json", action="store_true", help="machine-readable output")
    voice_speak.add_argument("--text", required=True, help="text to synthesize (bounded)")  # noqa: E501
    voice_speak.add_argument("--out", metavar="PATH", default=None, help="extra .wav copy (must be inside allowed roots)")  # noqa: E501
    voice_speak.add_argument("--session-id", default=None, help="session turn-budget context")  # noqa: E501

    voice_shortcut = voice_sub.add_parser(
        "shortcut", help="install/remove a Desktop launcher for hands-free voice"
    )
    voice_shortcut.add_argument("--config", metavar="PATH", default=None, help="configuration file to use")  # noqa: E501
    voice_shortcut.add_argument("--json", action="store_true", help="machine-readable output")  # noqa: E501
    voice_shortcut.add_argument("--name", default=None, help="shortcut name (default: Great Sage Voice; Great Sage Actions with --act)")  # noqa: E501
    voice_shortcut.add_argument("--remove", action="store_true", help="remove the shortcut instead of installing it")  # noqa: E501
    voice_shortcut.add_argument("--desktop", metavar="PATH", default=None, help="override the Desktop directory (testing/portable use)")  # noqa: E501
    voice_shortcut.add_argument("--act", action="store_true", help="install the action-mode launcher (spoken requests + spoken approvals)")  # noqa: E501

    return parser


def _add_memory_filter_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--type", metavar="TYPE", default=None,
        help=f"memory type in {sorted(t.value for t in MemoryType)}",
    )
    parser.add_argument("--source", metavar="SOURCE", default=None, help="source filter")
    parser.add_argument(
        "--provenance", metavar="PROVENANCE", default=None, help="provenance filter"
    )
    parser.add_argument("--min-confidence", metavar="VALUE", type=float, default=None,
                        help="minimum confidence 0.0..1.0")
    parser.add_argument("--session", metavar="ID", default=None, help="session isolation context")
    parser.add_argument("--limit", metavar="N", type=int, default=50, help="max results")
    parser.add_argument("--offset", metavar="N", type=int, default=0, help="skip N results")
    parser.add_argument("--include-expired", action="store_true", help="include expired memories")
    parser.add_argument("--include-deleted", action="store_true", help="include deleted memories")


def _cmd_config_validate(args: argparse.Namespace) -> int:
    try:
        loaded = load_config(args.config)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    print("Configuration valid.")
    print(f"Source: {loaded.source}")
    return EXIT_OK


def _cmd_doctor(args: argparse.Namespace) -> int:
    from greatsage.interface.doctor import format_doctor_report, run_doctor

    report = run_doctor(args.config, probe_local=bool(args.probe))
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(format_doctor_report(report))
    return EXIT_OK if report.get("ok") else EXIT_FAILURE


def _cmd_ai_health(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        registry_health = runtime.intelligence.health()
    except SageError as exc:
        print(f"greatsage ai health: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())

    failed = any(not health.ok for health in registry_health.values())
    if args.json:
        print(json.dumps(
            {name: health.to_dict() for name, health in registry_health.items()},
            indent=2,
        ))
        return EXIT_FAILURE if failed else EXIT_OK

    if not registry_health:
        print("No AI providers configured.")
        return EXIT_OK
    print("Great Sage AI Provider Health")
    for provider_id, health in sorted(registry_health.items()):
        state = health.state.value
        print(f"  {provider_id:<12} {state:<14} {health.detail or ''}")
    return EXIT_FAILURE if failed else EXIT_OK


def _cmd_ai_providers(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        snapshot = runtime.intelligence.registry.snapshot()
    finally:
        asyncio.run(runtime.stop())

    if args.json:
        print(json.dumps(snapshot, indent=2))
        return EXIT_OK

    if not snapshot:
        print("No AI providers configured.")
        return EXIT_OK
    print("Great Sage AI Providers")
    for provider_id, info in sorted(snapshot.items()):
        caps = ", ".join(info["capabilities"])
        print(f"  {provider_id:<12} state={info['state']:<14} caps=[{caps}]")
    return EXIT_OK


def _cmd_ai_benchmark(args: argparse.Namespace) -> int:
    try:
        result = run_benchmark()
    except Exception as exc:
        print(f"greatsage ai benchmark: {exc}", file=sys.stderr)
        return EXIT_FAILURE

    if args.json:
        print(json.dumps(result.to_dict(), indent=2))
        return EXIT_OK
    print(format_benchmark(result))
    return EXIT_OK


# --- memory --------------------------------------------------------------


def _memory_runtime(args: argparse.Namespace) -> Runtime:
    runtime = Runtime.create(args.config)
    asyncio.run(runtime.start())
    return runtime


def _memory_type_from_args(value: str | None) -> MemoryType | None:
    if value is None:
        return None
    try:
        return MemoryType(value)
    except ValueError as exc:
        raise MemoryValidationError(
            f"invalid memory type: {value!r} (expected one of "
            f"{sorted(t.value for t in MemoryType)})"
        ) from exc


def _memory_filter_kwargs(args: argparse.Namespace) -> dict:
    kwargs: dict = {
        "memory_type": _memory_type_from_args(getattr(args, "type", None)),
        "source": getattr(args, "source", None),
        "provenance": getattr(args, "provenance", None),
        "session_id": getattr(args, "session", None),
        "include_expired": getattr(args, "include_expired", False),
        "include_deleted": getattr(args, "include_deleted", False),
    }
    if getattr(args, "min_confidence", None) is not None:
        kwargs["minimum_confidence"] = args.min_confidence
    return {k: v for k, v in kwargs.items() if v is not None}


def _print_memories(
    items: list,
    total: int,
    *,
    include_content: bool,
    json_mode: bool,
    header: str,
) -> None:
    if json_mode:
        print(json.dumps(
            {"items": [item.to_dict(include_content=include_content) for item in items],
             "total": total},
            indent=2,
        ))
        return
    print(header)
    if not items:
        print("  (none)")
        return
    for item in items:
        memory = item.memory
        row = (
            f"  {memory.id[:24]:<24} {memory.memory_type.value:<10} "
            f"conf={memory.confidence:.2f} "
            f"expires={memory.expires_at.strftime('%Y-%m-%d') if memory.expires_at else '-'} "
            f"({item.match_reason})"
        )
        print(row)
        if include_content:
            text = memory.content if isinstance(memory.content, str) else json.dumps(memory.content)
            print(f"    content: {text[:80]}")
    if total > len(items):
        print(f"  … {total - len(items)} more (total {total}; use --offset/--limit)")


def _cmd_memory_health(args: argparse.Namespace) -> int:
    try:
        runtime = _memory_runtime(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        data = runtime.memory.health()
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(data, indent=2))
    else:
        print("Great Sage Memory Health")
        print(f"  status       {data.get('status', 'unknown')}")
        print(f"  detail       {data.get('detail') or ''}")
        for key in (
            "accessible", "schema_valid", "migrations_current",
            "writable", "fts_enabled", "schema_version",
        ):
            if key in data:
                print(f"  {key:<13} {data[key]}")
        print(f"  database     {data.get('database_path', '')}")
    return EXIT_OK if data.get("available", False) else EXIT_FAILURE


def _parse_memory_expires_at(value: str | None) -> datetime | None:
    if value is None:
        return None
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise MemoryValidationError(
            f"invalid --expires-at: {value!r} "
            "(expected ISO-8601, e.g. 2027-01-01T00:00:00+00:00)"
        ) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise MemoryValidationError(
            "--expires-at must include a timezone offset "
            "(e.g. 2027-01-01T00:00:00+00:00)"
        )
    parsed = parsed.astimezone(UTC)
    if parsed <= datetime.now(UTC):
        raise MemoryValidationError("--expires-at must be in the future")
    return parsed


def _cmd_memory_add(args: argparse.Namespace) -> int:
    try:
        memory_type = _memory_type_from_args(args.type) or MemoryType.LONG_TERM
        expires_at = _parse_memory_expires_at(args.expires_at)
    except MemoryValidationError as exc:
        print(f"greatsage memory add: {exc}", file=sys.stderr)
        return EXIT_INVALID
    try:
        runtime = _memory_runtime(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        memory = runtime.memory.remember(
            args.text,
            memory_type=memory_type,
            source=args.source,
            provenance=args.provenance,
            confidence=args.confidence,
            expires_at=expires_at,
            session_id=args.session,
        )
    except MemoryValidationError as exc:
        print(f"greatsage memory add: {exc}", file=sys.stderr)
        return EXIT_INVALID
    except MemoryError as exc:
        print(f"greatsage memory add: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(memory.to_dict(include_content=args.show_content), indent=2))
        return EXIT_OK
    print("Saved memory.")
    print(f"  id           {memory.id}")
    print(f"  type         {memory.memory_type.value}")
    print(f"  source       {memory.source}")
    print(f"  provenance   {memory.provenance}")
    print(f"  confidence   {memory.confidence:.2f}")
    print(f"  expires_at   {memory.expires_at.isoformat() if memory.expires_at else '-'}")
    print(f"  session_id   {memory.session_id or '-'}")
    if args.show_content:
        text = (
            memory.content
            if isinstance(memory.content, str)
            else json.dumps(memory.content)
        )
        print(f"  content      {text}")
    return EXIT_OK


def _cmd_memory_list(args: argparse.Namespace) -> int:
    try:
        runtime = _memory_runtime(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        result = runtime.memory.retrieve(
            **{
                **_memory_filter_kwargs(args),
                "limit": args.limit,
                "offset": args.offset,
            }
        )
    except MemoryError as exc:
        print(f"greatsage memory list: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    _print_memories(
        result.items, result.total,
        include_content=args.content, json_mode=args.json,
        header="Great Sage Memory",
    )
    return EXIT_OK


def _cmd_memory_get(args: argparse.Namespace) -> int:
    try:
        runtime = _memory_runtime(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        memory = runtime.memory.get(
            args.memory_id,
            include_expired=args.include_expired,
            include_deleted=args.include_deleted,
        )
    except MemoryError as exc:
        print(f"greatsage memory get: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if memory is None:
        print(f"greatsage memory get: memory not found: {args.memory_id}", file=sys.stderr)
        return EXIT_FAILURE
    if args.json:
        print(json.dumps(memory.to_dict(include_content=args.content), indent=2))
        return EXIT_OK
    print("Great Sage Memory")
    print(f"  id           {memory.id}")
    print(f"  type         {memory.memory_type.value}")
    print(f"  source       {memory.source}")
    print(f"  provenance   {memory.provenance}")
    print(f"  confidence   {memory.confidence:.2f}")
    print(f"  created_at   {memory.created_at.isoformat()}")
    print(f"  updated_at   {memory.updated_at.isoformat()}")
    print(f"  expires_at   {memory.expires_at.isoformat() if memory.expires_at else '-'}")
    print(f"  session_id   {memory.session_id or '-'}")
    if args.content:
        text = (
            memory.content
            if isinstance(memory.content, str)
            else json.dumps(memory.content)
        )
        print(f"  content      {text}")
    else:
        print("  content      (hidden; pass --content to show)")
    return EXIT_OK


def _cmd_memory_delete(args: argparse.Namespace) -> int:
    try:
        runtime = _memory_runtime(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        if args.memory_id:
            runtime.memory.forget(args.memory_id)
            deleted = [args.memory_id]
        else:
            filters = _memory_filter_kwargs(args)
            if not any(k in filters for k in ("memory_type", "source", "provenance", "session_id")):
                print(
                    "greatsage memory delete: provide a memory id or at least one filter "
                    "(--type/--source/--provenance)",
                    file=sys.stderr,
                )
                return EXIT_INVALID
            if not args.yes:
                print(
                    "greatsage memory delete: bulk deletion requires --yes confirmation",
                    file=sys.stderr,
                )
                return EXIT_INVALID
            result = runtime.memory.retrieve(limit=None, **filters)
            deleted = [item.memory.id for item in result.items]
            for memory_id in deleted:
                runtime.memory.forget(memory_id)
    except MemoryNotFoundError as exc:
        print(f"greatsage memory delete: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    except MemoryError as exc:
        print(f"greatsage memory delete: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps({"deleted": deleted, "deleted_count": len(deleted)}, indent=2))
    else:
        print(f"Deleted {len(deleted)} memory(ies).")
    return EXIT_OK


def _cmd_memory_stats(args: argparse.Namespace) -> int:
    try:
        runtime = _memory_runtime(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        stats = runtime.memory.stats()
    except MemoryError as exc:
        print(f"greatsage memory stats: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(stats, indent=2))
        return EXIT_OK
    print("Great Sage Memory Stats")
    for memory_type in MemoryType:
        count = stats["by_type"].get(memory_type.value, 0)
        print(f"  {memory_type.value:<12} {count}")
    print(f"  {'expired':<12} {stats.get('expired', 0)}")
    print(f"  {'deleted':<12} {stats.get('deleted', 0)}")
    print(f"  {'total':<12} {stats.get('total', 0)}")
    print(f"  fts          {'enabled' if stats.get('fts_enabled') else 'fallback (LIKE)'}")
    print(f"  schema       v{stats.get('schema_version', 0)}")
    print(f"  database     {stats.get('database_path', '')}")
    return EXIT_OK


def _cmd_memory_search(args: argparse.Namespace) -> int:
    try:
        runtime = _memory_runtime(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        result = runtime.memory.retrieve(
            query=args.query,
            **{
                **_memory_filter_kwargs(args),
                "limit": args.limit,
                "offset": args.offset,
                "semantic": args.semantic,
            },
        )
    except MemoryError as exc:
        print(f"greatsage memory search: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    _print_memories(
        result.items, result.total,
        include_content=args.content, json_mode=args.json,
        header=f"Great Sage Memory Search: {args.query!r}",
    )
    return EXIT_OK


def _cmd_memory_reindex(args: argparse.Namespace) -> int:
    if args.limit is None or args.limit < 1:
        print("greatsage memory reindex: --limit must be an integer >= 1", file=sys.stderr)
        return EXIT_INVALID
    try:
        runtime = _memory_runtime(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            data = runtime.memory.reindex_embeddings(limit=args.limit)
        except (MemoryValidationError, MemoryUnavailableError) as exc:
            print(f"greatsage memory reindex: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK
    print(
        f"Reindexed {data.get('embedded', 0)} memories "
        f"({data.get('failed', 0)} failed) with model {data.get('model', '-')}."
    )
    return EXIT_OK


def _cmd_memory_ingest(args: argparse.Namespace) -> int:
    from greatsage.memory.ingest import DocumentIngester

    try:
        runtime = _memory_runtime(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        report = DocumentIngester(runtime.memory, runtime.config).ingest(
            args.path,
            recursive=args.recursive,
            replace=args.replace,
            max_files=args.max_files,
            max_file_bytes=args.max_file_bytes,
            chunk_chars=args.chunk_chars,
            max_chunks=args.max_chunks,
            confidence=args.confidence,
        )
    except MemoryValidationError as exc:
        print(f"greatsage memory ingest: {exc}", file=sys.stderr)
        return EXIT_INVALID
    except MemoryError as exc:
        print(f"greatsage memory ingest: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    data = report.to_dict()
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK
    print("Great Sage Memory Ingest")
    print(f"  path        {data['path']}")
    print(
        f"  files       scanned {data['files_scanned']}, "
        f"ingested {data['files_ingested']}, skipped {data['files_skipped']}"
    )
    print(
        f"  chunks      added {data['chunks_added']}, "
        f"skipped {data['chunks_skipped']}, removed {data['chunks_removed']}"
    )
    print(f"  truncated   {data['truncated']}")
    if data["skipped_reasons"]:
        reasons = ", ".join(
            f"{name}={count}" for name, count in data["skipped_reasons"].items()
        )
        print(f"  skipped     {reasons}")
    if data["errors"]:
        print(f"  errors      {len(data['errors'])} (see --json for details)")
    return EXIT_OK


def _cmd_memory_digest(args: argparse.Namespace) -> int:
    days = args.days
    if days is None or days < 1:
        print(
            "greatsage memory digest: --days must be an integer >= 1",
            file=sys.stderr,
        )
        return EXIT_INVALID
    try:
        runtime = _memory_runtime(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        cutoff = datetime.now(UTC) - timedelta(days=days)
        result = runtime.memory.retrieve(
            memory_type=MemoryType.EPISODIC,
            session_id=getattr(args, "session", None),
            created_after=cutoff,
            limit=None,
        )
    except MemoryError as exc:
        print(f"greatsage memory digest: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    days_out: list[dict] = []
    by_date: dict[str, list] = {}
    for item in result.items:
        by_date.setdefault(item.memory.created_at.date().isoformat(), []).append(item)
    for date in sorted(by_date, reverse=True):
        items = by_date[date]
        days_out.append(
            {
                "date": date,
                "count": len(items),
                "items": [
                    item.to_dict(include_content=args.content) for item in items
                ],
            }
        )
    if args.json:
        print(json.dumps({"days": days_out, "total": result.total}, indent=2))
        return EXIT_OK
    scope = f"session {args.session} " if getattr(args, "session", None) else ""
    print(f"Great Sage Memory Digest ({scope}last {days} day(s))")
    if not days_out:
        print("  (none)")
        return EXIT_OK
    for day in days_out:
        print(f"  {day['date']}  {day['count']} episodic")
        if args.content:
            for item in day["items"]:
                content = item.get("content", "")
                text = content if isinstance(content, str) else json.dumps(content)
                print(f"    - {' '.join(text.split())[:80]}")
    return EXIT_OK


# --- tools ---------------------------------------------------------------


def _parse_tool_arguments(assignments: Sequence[str]) -> dict:
    arguments: dict = {}
    for item in assignments:
        if "=" not in item or item.startswith("="):
            raise ToolValidationError(
                f"invalid argument {item!r} (expected NAME=VALUE with a JSON value)"
            )
        name, raw = item.split("=", 1)
        if not name:
            raise ToolValidationError(
                f"invalid argument {item!r} (empty name)"
            )
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            value = raw
        arguments[name] = value
    return arguments


def _cmd_tools_list(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        registry = runtime.tools.registry()
        descriptions = [
            registry.describe(tool_id)
            for tool_id in registry.list_ids()
        ]
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps({"tools": descriptions}, indent=2))
        return EXIT_OK
    print("Great Sage Tools")
    for info in descriptions:
        print(
            f"  {info['id']:<22} {info['risk_level']:<9} "
            f"{info['category']:<10} {info['name']}"
        )
    return EXIT_OK


def _cmd_tools_info(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        info = runtime.tools.registry().describe(args.tool_id)
    except ToolNotFoundError as exc:
        print(f"greatsage tools info: {exc}", file=sys.stderr)
        return EXIT_INVALID
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(info, indent=2))
        return EXIT_OK
    print(f"Tool: {info['id']}")
    print(f"  name         {info['name']}")
    print(f"  description  {info['description']}")
    print(f"  version      {info['version']}")
    print(f"  risk_level   {info['risk_level']}")
    print(f"  category     {info['category']}")
    print(f"  capabilities {', '.join(info['capabilities']) or '-'}")
    print(f"  input_schema {json.dumps(info['input_schema'])}")
    print(f"  output_schema {json.dumps(info['output_schema'])}")
    return EXIT_OK


def _cmd_tools_health(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        data = runtime.tools.health()
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(data, indent=2))
    else:
        print("Great Sage Tool Health")
        print(f"  status    {data.get('status', 'unknown')}")
        print(f"  mode      {data.get('mode', '-')}")
        print(f"  detail    {data.get('detail') or ''}")
        if "tool_count" in data:
            print(f"  tools     {data['tool_count']} — {', '.join(data.get('tools', []))}")
    return EXIT_OK if data.get("available", False) else EXIT_FAILURE


def _cmd_tools_execute(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            arguments = _parse_tool_arguments(args.assignments)
        except ToolValidationError as exc:
            print(f"greatsage tools execute: {exc}", file=sys.stderr)
            return EXIT_INVALID
        if args.approve:
            runtime.tools.approval = DeterministicApprovalProvider(
                ApprovalOutcome.APPROVED
            )
        request = ToolRequest(
            request_id=uuid.uuid4().hex,
            tool_id=args.tool_id,
            arguments=arguments,
            source="cli",
            session_id=args.session_id,
        )
        result = runtime.tools.execute(request)
    except (ToolNotFoundError, ToolValidationError) as exc:
        print(f"greatsage tools execute: {exc}", file=sys.stderr)
        return EXIT_INVALID
    except (ToolPermissionDeniedError, ToolUnavailableError) as exc:
        print(f"greatsage tools execute: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(
            {
                "request_id": result.request_id,
                "tool_id": result.tool_id,
                "success": result.success,
                "output": result.output,
                "error": result.error,
                "duration_ms": result.duration_ms,
            },
            indent=2,
        ))
        return EXIT_OK if result.success else EXIT_FAILURE
    print(f"Tool: {result.tool_id}")
    if result.success:
        print(f"Result: success ({result.duration_ms} ms)")
    else:
        print(f"Result: failed ({result.duration_ms} ms)")
        print(f"Error: {result.error}")
    if result.output is not None:
        print(json.dumps(result.output, indent=2))
    return EXIT_OK if result.success else EXIT_FAILURE


# --- mcp -----------------------------------------------------------------


def _cmd_mcp_tools(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        if not runtime.config.mcp.enabled:
            print("greatsage mcp: MCP server is disabled", file=sys.stderr)
            return EXIT_FAILURE
        from greatsage.mcp import McpToolServer

        server = McpToolServer(
            runtime.tools, runtime.config.mcp.allowed_tools
        )
        try:
            tools = server.describe()
        except SageError as exc:
            print(f"greatsage mcp tools: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps({"tools": tools}, indent=2))
        return EXIT_OK
    print("Great Sage MCP Tools")
    if not tools:
        print("  (none)")
    for tool in tools:
        print(f"  {tool['name']:<32} {tool['description']}")
    return EXIT_OK


def _cmd_mcp_serve(args: argparse.Namespace) -> int:
    if not args.stdio:
        print(
            "greatsage mcp serve: only --stdio is supported",
            file=sys.stderr,
        )
        return EXIT_INVALID
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        if not runtime.config.mcp.enabled:
            print("greatsage mcp serve: MCP server is disabled", file=sys.stderr)
            return EXIT_FAILURE
        from greatsage.mcp import McpToolServer, serve_stdio

        server = McpToolServer(runtime.tools, runtime.config.mcp.allowed_tools)
        return serve_stdio(server)
    finally:
        asyncio.run(runtime.stop())


# --- agent ---------------------------------------------------------------


def _cmd_agent_health(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        data = runtime.agent.health()
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK if data.get("available", False) else EXIT_FAILURE
    print("Great Sage Agent Health")
    print(f"  status    {data.get('status', 'unknown')}")
    print(f"  available {data.get('available', False)}")
    print(f"  enabled   {data.get('enabled', '-')}")
    print(f"  detail    {data.get('detail') or ''}")
    history = data.get("history") or {}
    if history:
        print(
            f"  history   available={history.get('available', False)} "
            f"runs={history.get('runs', 0)}"
        )
        if history.get("detail"):
            print(f"            {history['detail']}")
    current = data.get("current") or {}
    if current:
        print(f"  current   state={current.get('state')} steps={current.get('steps')} "
              f"tool_calls={current.get('tool_calls')} elapsed_ms={current.get('elapsed_ms')}")
        if current.get("provider"):
            print(f"            provider={current['provider']} model={current['model']}")
        if current.get("error"):
            print(f"            error={current['error']}")
    return EXIT_OK if data.get("available", False) else EXIT_FAILURE


_AGENT_APPROVAL_WAIT_SECONDS = 300.0


def _format_pending_approval(pending: PendingApproval) -> str:
    lines = [
        "Approval required",
        f"  tool       {pending.tool_id}",
        f"  name       {pending.tool_name}",
    ]
    if pending.description:
        lines.append(f"  request    {pending.description}")
    lines.extend(
        [
            f"  risk       {pending.risk_level}",
            f"  reason     {pending.reason or '-'}",
        ]
    )
    if pending.arguments_preview:
        lines.append(f"  arguments  {pending.arguments_preview}")
    return "\n".join(lines)


def _ask_agent_approval(pending: PendingApproval) -> bool:
    """Ask on stdin; EOF/OSError denies, Ctrl+C is handled by the caller."""
    print(_format_pending_approval(pending), file=sys.stderr)
    print("Approve? [y/N] ", end="", file=sys.stderr, flush=True)
    try:
        answer = input()
    except (EOFError, OSError):
        print("(no input; denied)", file=sys.stderr)
        return False
    approved = answer.strip().lower() in {"y", "yes"}
    print("approved" if approved else "denied", file=sys.stderr)
    return approved


def _run_agent_interactive(
    runtime: Runtime,
    *,
    prompt: str,
    session_id: str | None,
    provider: str | None,
    model: str | None,
    max_steps: int | None,
) -> AgentResult:
    """Run the agent in a worker while this thread answers approvals."""
    broker = ApprovalBroker(
        wait_seconds=min(
            _AGENT_APPROVAL_WAIT_SECONDS,
            runtime.config.agent.max_wall_time_seconds,
        )
    )
    outcomes: list[AgentResult] = []
    failures: list[BaseException] = []

    def worker() -> None:
        try:
            outcomes.append(
                runtime.agent.run(
                    prompt=prompt,
                    session_id=session_id,
                    provider=provider,
                    model=model,
                    max_steps=max_steps,
                    approval=broker,
                    source="cli",
                )
            )
        except BaseException as exc:  # re-raised on the CLI thread below
            failures.append(exc)

    thread = threading.Thread(
        target=worker, name="greatsage-agent-run", daemon=True
    )
    thread.start()
    try:
        while thread.is_alive():
            pending = broker.wait_for_pending(timeout=0.1)
            if pending is None:
                continue
            if _ask_agent_approval(pending):
                if not broker.approve(pending.request_id):
                    print("(request already expired)", file=sys.stderr)
            else:
                if not broker.reject(pending.request_id):
                    print("(request already expired)", file=sys.stderr)
    except KeyboardInterrupt:
        broker.reject_all()
        runtime.agent.cancel()
        print("\nagent run cancelled", file=sys.stderr)
    finally:
        thread.join()

    if failures:
        raise failures[0]
    if not outcomes:
        raise AgentValidationError("agent run ended without a result")
    return outcomes[0]


def _control_note(window: str, minutes: float, max_actions: int) -> str:
    """System note for an explicit, bounded desktop-control session."""
    return (
        "Desktop control session active. "
        f"The operator granted control of the window titled {window!r} for "
        f"{minutes:g} minutes and at most {max_actions} screen/control actions. "
        "For every gui.click or gui.type call, set window to exactly that title. "
        "Use gui.screenshot, vision.capture, or vision.locate only without saving "
        "pixels. Never type passwords, payment details, credentials, or change "
        "system settings. If the requested window is not in front, stop and "
        "report it instead of guessing."
    )


def _cmd_agent_run(args: argparse.Namespace) -> int:
    prompt = args.prompt.strip()
    if not prompt:
        print("greatsage agent run: prompt must not be empty", file=sys.stderr)
        return EXIT_INVALID
    control_window = (getattr(args, "control_window", None) or "").strip()
    if control_window and getattr(args, "interactive", False):
        print(
            "greatsage agent run: choose either --interactive or --control-window",
            file=sys.stderr,
        )
        return EXIT_INVALID
    session: ControlSession | None = None
    if control_window:
        try:
            session = ControlSession(
                window=control_window,
                minutes=args.control_minutes,
                max_actions=args.control_actions,
            )
        except ToolValidationError as exc:
            print(f"greatsage agent run: {exc}", file=sys.stderr)
            return EXIT_INVALID
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    if session is not None:
        print(
            f"control session: {session.window!r} | {session.minutes:g} min | "
            f"{session.max_actions} actions | Ctrl+C stops",
            file=sys.stderr,
        )
    try:
        if getattr(args, "interactive", False):
            result = _run_agent_interactive(
                runtime,
                prompt=prompt,
                session_id=args.session_id,
                provider=args.provider,
                model=args.model,
                max_steps=args.max_steps,
            )
        else:
            result = runtime.agent.run(
                prompt=prompt,
                session_id=args.session_id,
                provider=args.provider,
                model=args.model,
                max_steps=args.max_steps,
                approval=(
                    ScopedControlApprovalProvider(session)
                    if session is not None
                    else None
                ),
                system_note=(
                    _control_note(
                        session.window, session.minutes, session.max_actions
                    )
                    if session is not None
                    else None
                ),
                source="cli",
            )
    except KeyboardInterrupt:
        runtime.agent.cancel()
        if session is not None:
            print(
                "\ncontrol session interrupted; cancellation requested",
                file=sys.stderr,
            )
        else:
            print("\nagent run interrupted; cancellation requested", file=sys.stderr)
        return EXIT_FAILURE
    except (AgentUnavailableError, ProviderCapabilityError) as exc:
        print(f"greatsage agent run: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    except AgentValidationError as exc:
        print(f"greatsage agent run: {exc}", file=sys.stderr)
        return EXIT_INVALID
    except SageError as exc:
        print(f"greatsage agent run: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if session is not None:
        print(
            f"control session ended: {session.actions_used()}/"
            f"{session.max_actions} actions used",
            file=sys.stderr,
        )

    completed = result.state is AgentState.COMPLETED
    if args.json:
        print(json.dumps(result.to_dict(), indent=2))
        return EXIT_OK if completed else EXIT_FAILURE
    print("Great Sage Agent Run")
    print(f"  task_id      {result.task_id}")
    print(f"  state        {result.state.value}")
    print(f"  steps        {len(result.steps)}")
    print(f"  tool_calls   {result.tool_calls}")
    print(f"  failed_tools {result.failed_tool_calls}")
    print(f"  duration_ms  {result.duration_ms:.0f}")
    print(f"  provider     {result.provider or '-'}")
    print(f"  model        {result.model or '-'}")
    if result.error:
        print(f"  error        {result.error}")
    if result.reason:
        print(f"  reason       {result.reason}")
    print("  final text")
    for line in (result.final_text or "(none)").splitlines():
        print(f"    {line}")
    return EXIT_OK if completed else EXIT_FAILURE


def _cmd_agent_history(args: argparse.Namespace) -> int:
    if args.limit < 1 or args.limit > 200:
        print("greatsage agent history: --limit must be 1..200", file=sys.stderr)
        return EXIT_INVALID
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        entries = runtime.agent.history(limit=args.limit)
        history_health = runtime.agent.history_health()
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(entries, indent=2))
    elif not entries:
        print("No agent runs recorded.")
    else:
        print("Great Sage Agent History")
        for entry in entries:
            print(
                f"  {entry.get('finished_at', '-')}  "
                f"{entry.get('state', '-')}  "
                f"source={entry.get('source', '-')}  "
                f"task={entry.get('task_id', '-')}"
            )
            print(
                f"    steps={entry.get('steps', 0)} "
                f"tools={entry.get('tool_calls', 0)} "
                f"failed_tools={entry.get('failed_tool_calls', 0)} "
                f"duration_ms={float(entry.get('duration_ms') or 0):.0f} "
                f"provider={entry.get('provider') or '-'} "
                f"model={entry.get('model') or '-'}"
            )
            if entry.get("error"):
                print(f"    error={entry['error']}")
            if entry.get("reason"):
                print(f"    reason={entry['reason']}")
    if not history_health.get("available") and not entries:
        detail = history_health.get("detail") or "history unavailable"
        print(f"greatsage agent history: {detail}", file=sys.stderr)
        return EXIT_FAILURE
    return EXIT_OK


def _cmd_traces_summary(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        data = runtime.agent.trace_summary()
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(data, indent=2))
    else:
        tokens = data.get("tokens", {})
        duration = data.get("duration_ms", {})
        print("Great Sage Traces (zero-cost; estimated cost $0.00)")
        if not data.get("runs"):
            print("  no agent runs recorded yet")
        else:
            print(
                f"  runs          {data.get('runs', 0)} "
                f"(completed {data.get('completed', 0)}, "
                f"success {float(data.get('success_rate') or 0) * 100:.1f}%)"
            )
            print(
                f"  duration      total {float(duration.get('total') or 0):.0f} ms, "
                f"avg {float(duration.get('average') or 0):.1f} ms"
            )
            print(
                f"  tokens        prompt {tokens.get('prompt', 0)}, "
                f"completion {tokens.get('completion', 0)}, "
                f"total {tokens.get('total', 0)} "
                f"(avg {float(tokens.get('average_per_run') or 0):.1f}/run)"
            )
            print(
                f"  tool calls    {data.get('tool_calls', 0)} "
                f"(failed {data.get('failed_tool_calls', 0)})"
            )
            tools = data.get("tools") or {}
            if tools:
                summary = ", ".join(f"{name}={count}" for name, count in tools.items())
                print(f"  tools         {summary}")
            providers = data.get("providers") or {}
            if providers:
                print("  providers")
                for name, stats in providers.items():
                    print(
                        f"    {name:<12} runs={stats.get('runs', 0)} "
                        f"completed={stats.get('completed', 0)} "
                        f"success={float(stats.get('success_rate') or 0) * 100:.1f}% "
                        f"avg_ms={float(stats.get('avg_duration_ms') or 0):.1f} "
                        f"avg_tokens={float(stats.get('avg_tokens') or 0):.1f}"
                    )
    if not data.get("available"):
        detail = data.get("detail") or "agent trace history unavailable"
        print(f"greatsage traces summary: {detail}", file=sys.stderr)
        return EXIT_FAILURE
    return EXIT_OK


def _cmd_traces_suggest(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        data = runtime.agent.trace_suggestions()
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(data, indent=2))
    else:
        print("Great Sage Trace Suggestions (advisory; nothing changes automatically)")
        suggestions = data.get("suggestions") or []
        if not suggestions:
            print(
                "  no suggestions yet (needs at least 2 runs per provider or "
                "2 completed runs sharing a tool sequence)"
            )
        for index, item in enumerate(suggestions, start=1):
            kind = item.get("kind", "suggestion")
            print(f"  {index}. [{kind}] {item.get('message', '')}")
    if not data.get("available"):
        detail = data.get("detail") or "agent trace history unavailable"
        print(f"greatsage traces suggest: {detail}", file=sys.stderr)
        return EXIT_FAILURE
    return EXIT_OK


def _runtime_from_args(args: argparse.Namespace) -> Runtime:
    runtime = Runtime.create(args.config)
    asyncio.run(runtime.start())
    return runtime


# --- delegation -----------------------------------------------------------


def _cmd_delegation_health(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        data = runtime.delegation.health()
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK if data.get("available", False) else EXIT_FAILURE
    print("Great Sage Delegation Health")
    print(f"  status          {data.get('status', 'unknown')}")
    print(f"  available       {data.get('available', False)}")
    print(f"  enabled         {data.get('enabled', '-')}")
    print(f"  detail          {data.get('detail') or ''}")
    if "default_provider" in data:
        print(f"  provider        {data['default_provider']}")
        print(f"  provider_state  {data.get('provider_state') or '-'}")
        print(f"  provider_ready  {data.get('provider_ready', False)}")
    if "active_tasks" in data:
        print(f"  active_tasks    {data['active_tasks']}")
    limits = data.get("limits")
    if limits:
        print("  limits")
        for name, value in limits.items():
            print(f"    {name:<28} {value}")
    return EXIT_OK if data.get("available", False) else EXIT_FAILURE


def _cmd_delegation_list(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            tasks = runtime.delegation.list_tasks(args.limit)
        except DelegationUnavailableError as exc:
            print(f"greatsage delegation list: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(tasks, indent=2))
        return EXIT_OK
    print("Great Sage Delegation Tasks")
    if not tasks:
        print("  (no tasks)")
    for task in tasks:
        print(f"  {task.get('task_id', '-'):<40} "
              f"{task.get('state', 'unknown'):<12} "
              f"{task.get('provider', '-'):<12} "
              f"elapsed_ms={task.get('elapsed_ms', 0):.0f}")
        if task.get("reason"):
            print(f"    reason: {task['reason']}")
        if task.get("error"):
            print(f"    error: {task['error']}")
    return EXIT_OK


def _cmd_delegation_get(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            data = runtime.delegation.get(args.task_id)
        except DelegationValidationError as exc:
            print(f"greatsage delegation get: {exc}", file=sys.stderr)
            return EXIT_INVALID
        except DelegationUnavailableError as exc:
            print(f"greatsage delegation get: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK
    print("Great Sage Delegation Task")
    for name, value in data.items():
        if name == "diff" and value:
            print(f"  {name}")
            for line in value.splitlines()[:40]:
                print(f"    {line}")
            if len(value.splitlines()) > 40:
                print(f"    … ({len(value.splitlines()) - 40} more lines)")
        else:
            print(f"  {name:<24} {value}")
    return EXIT_OK


def _cmd_delegation_cancel(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            data = runtime.delegation.cancel(args.task_id)
        except DelegationValidationError as exc:
            print(f"greatsage delegation cancel: {exc}", file=sys.stderr)
            return EXIT_INVALID
        except DelegationUnavailableError as exc:
            print(f"greatsage delegation cancel: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK
    print("Great Sage Delegation Cancel")
    print(f"  task_id    {data.get('task_id', '-')}")
    print(f"  state      {data.get('state', 'unknown')}")
    print(f"  cancelling {data.get('cancelling', False)}")
    return EXIT_OK


# --- workspace -----------------------------------------------------------


def _cmd_workspace_scan(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            data = runtime.workspace.scan(args.path)
        except WorkspaceValidationError as exc:
            print(f"greatsage workspace scan: {exc}", file=sys.stderr)
            return EXIT_INVALID
        except WorkspaceUnavailableError as exc:
            print(f"greatsage workspace scan: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK
    print("Great Sage Workspace Scan")
    print(f"  id           {data.get('id', '-')}")
    print(f"  root         {data.get('root', '-')}")
    print(f"  project_type {data.get('project_type', '-')}")
    print(f"  name         {data.get('name', '-')}")
    eps = data.get("entry_points", [])
    print(f"  entry_points {len(eps)}")
    for ep in eps[:5]:
        print(f"    {ep.get('path', '-')} ({ep.get('kind', '-')})")
    struct = data.get("structure") or {}
    print(f"  structure    files={struct.get('total_files', 0)} dirs={struct.get('total_dirs', 0)}")
    return EXIT_OK


def _cmd_workspace_info(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            if args.workspace_id or args.workspace_path:
                data = runtime.workspace.info(workspace_id=args.workspace_id, root=args.workspace_path)  # noqa: E501
            else:
                data = runtime.workspace.info()
            if data is None:
                print("greatsage workspace info: not found", file=sys.stderr)
                return EXIT_FAILURE
        except WorkspaceValidationError as exc:
            print(f"greatsage workspace info: {exc}", file=sys.stderr)
            return EXIT_INVALID
        except WorkspaceUnavailableError as exc:
            print(f"greatsage workspace info: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK
    print("Great Sage Workspace Info")
    for k, v in data.items():
        if k == "entry_points":
            print(f"  {k:<14} {len(v)} entries")
        elif k == "structure" and isinstance(v, dict):
            print(f"  {k:<14} files={v.get('total_files',0)} dirs={v.get('total_dirs',0)}")
        else:
            print(f"  {k:<14} {v}")
    return EXIT_OK


def _cmd_workspace_health(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        data = runtime.workspace.health()
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK if data.get("available", False) else EXIT_FAILURE
    print("Great Sage Workspace Health")
    print(f"  status    {data.get('status', 'unknown')}")
    print(f"  available {data.get('available', False)}")
    print(f"  enabled   {data.get('enabled', '-')}")
    print(f"  detail    {data.get('detail') or ''}")
    return EXIT_OK if data.get("available", False) else EXIT_FAILURE


# --- task ----------------------------------------------------------------


def _cmd_task_run(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            if args.verify_only:
                data = runtime.task.verify_plan(args.plan)
                ok = bool(data.get("ok", False))
                if args.json:
                    print(json.dumps(data, indent=2))
                    return EXIT_OK if ok else EXIT_FAILURE
                print("Great Sage Task Verify")
                print(f"  plan_id  {data.get('plan_id', '-')}")
                print(f"  ok       {ok}")
                for err in data.get("errors", []):
                    print(f"  error    {err}")
                for warn in data.get("warnings", []):
                    print(f"  warning  {warn}")
                if data.get("requires_approval"):
                    print(f"  approval {', '.join(data['requires_approval'])}")
                return EXIT_OK if ok else EXIT_FAILURE
            report = runtime.task.run(args.plan, approved=args.approve)
        except TaskValidationError as exc:
            print(f"greatsage task run: {exc}", file=sys.stderr)
            return EXIT_INVALID
        except TaskUnavailableError as exc:
            print(f"greatsage task run: {exc}", file=sys.stderr)
            return EXIT_FAILURE
        except SageError as exc:
            print(f"greatsage task run: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    success = report.state == TaskState.COMPLETED
    data = report.to_dict()
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK if success else EXIT_FAILURE
    print("Great Sage Task Run")
    print(f"  task_id  {data.get('task_id', '-')}")
    print(f"  plan_id  {data.get('plan_id', '-')}")
    print(f"  state    {data.get('state', '-')}")
    print(f"  steps    {data.get('completed_steps',0)}/{data.get('total_steps',0)}")
    if data.get("summary"):
        print(f"  summary  {data['summary']}")
    return EXIT_OK if success else EXIT_FAILURE


def _cmd_task_resume(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            report = runtime.task.resume(args.task_id, approved=args.approve)
        except TaskValidationError as exc:
            print(f"greatsage task resume: {exc}", file=sys.stderr)
            return EXIT_INVALID
        except TaskUnavailableError as exc:
            print(f"greatsage task resume: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    success = report.state == TaskState.COMPLETED
    data = report.to_dict()
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK if success else EXIT_FAILURE
    print("Great Sage Task Resume")
    print(f"  task_id  {data.get('task_id', '-')}")
    print(f"  state    {data.get('state', '-')}")
    return EXIT_OK if success else EXIT_FAILURE


def _cmd_task_list(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            items = runtime.task.list(limit=args.limit)
        except TaskUnavailableError as exc:
            print(f"greatsage task list: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(items, indent=2))
        return EXIT_OK
    print("Great Sage Tasks")
    if not items:
        print("  (none)")
    for it in items:
        print(f"  {it.get('id','-'):<36} {it.get('state','-'):<12} {it.get('current_step',0)}/{it.get('total_steps',0)} {it.get('goal','')[:40]}")  # noqa: E501
    return EXIT_OK


def _cmd_task_get(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            data = runtime.task.get(args.task_id)
        except TaskValidationError as exc:
            print(f"greatsage task get: {exc}", file=sys.stderr)
            return EXIT_INVALID
        except TaskUnavailableError as exc:
            print(f"greatsage task get: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK
    print("Great Sage Task")
    for k, v in data.items():
        if k == "step_results":
            print(f"  {k}: {len(v)} steps")
            for sr in v[:5]:
                print(f"    {sr.get('sequence', '-')}: {sr.get('tool_id','-')} success={sr.get('success', False)}")  # noqa: E501
        else:
            print(f"  {k:<14} {v}")
    return EXIT_OK


def _cmd_task_cancel(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            data = runtime.task.cancel(args.task_id)
        except TaskValidationError as exc:
            print(f"greatsage task cancel: {exc}", file=sys.stderr)
            return EXIT_INVALID
        except TaskUnavailableError as exc:
            print(f"greatsage task cancel: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK
    print("Great Sage Task Cancel")
    print(f"  task_id    {data.get('task_id','-')}")
    print(f"  cancelling {data.get('cancelling', False)}")
    return EXIT_OK


def _cmd_task_health(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        data = runtime.task.health()
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK if data.get("available", False) else EXIT_FAILURE
    print("Great Sage Task Health")
    print(f"  status    {data.get('status','unknown')}")
    print(f"  available {data.get('available', False)}")
    print(f"  enabled   {data.get('enabled','-')}")
    print(f"  detail    {data.get('detail') or ''}")
    return EXIT_OK if data.get("available", False) else EXIT_FAILURE


# --- planning --------------------------------------------------------------


def _cmd_planning_create(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            workspace = {"root": args.workspace} if args.workspace else None
            data = runtime.planning.create_plan(args.goal, workspace)
        except PlanningValidationError as exc:
            print(f"greatsage planning create: {exc}", file=sys.stderr)
            return EXIT_INVALID
        except PlanningUnavailableError as exc:
            print(f"greatsage planning create: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK
    print("Great Sage Plan")
    print(f"  plan_id  {data.get('id', '-')}")
    print(f"  goal     {data.get('goal', '-')}")
    print(f"  status   {data.get('status', '-')}")
    for step in data.get("steps", []):
        print(f"    {step.get('sequence', '-')}: {step.get('tool_id', '-')} {step.get('description', '')[:60]}")  # noqa: E501
    return EXIT_OK


def _cmd_planning_get(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            data = runtime.planning.get(args.plan_id)
        except PlanningUnavailableError as exc:
            print(f"greatsage planning get: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if data is None:
        print(f"greatsage planning get: plan not found: {args.plan_id}", file=sys.stderr)
        return EXIT_INVALID
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK
    print("Great Sage Plan")
    for key, value in data.items():
        if key == "steps":
            print(f"  steps: {len(value)} step(s)")
            for step in value[:10]:
                print(f"    {step.get('sequence', '-')}: {step.get('tool_id', '-')} {step.get('description', '')[:60]}")  # noqa: E501
        else:
            print(f"  {key:<14} {value}")
    return EXIT_OK


def _cmd_planning_list(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            items = runtime.planning.list()
        except PlanningUnavailableError as exc:
            print(f"greatsage planning list: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(items, indent=2))
        return EXIT_OK
    print("Great Sage Plans")
    if not items:
        print("  (none)")
    for item in items:
        print(f"  {item.get('id', '-'):<36} {item.get('status', '-'):<12} {len(item.get('steps', [])):>3} steps {item.get('goal', '')[:40]}")  # noqa: E501
    return EXIT_OK


def _cmd_planning_verify(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            data = runtime.planning.verify(args.plan_id)
        except PlanningValidationError as exc:
            print(f"greatsage planning verify: {exc}", file=sys.stderr)
            return EXIT_INVALID
        except PlanningUnavailableError as exc:
            print(f"greatsage planning verify: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    ok = bool(data.get("ok", False))
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK if ok else EXIT_FAILURE
    print("Great Sage Plan Verify")
    print(f"  plan_id  {data.get('plan_id', '-')}")
    print(f"  ok       {ok}")
    for err in data.get("errors", []):
        print(f"  error    {err}")
    for warn in data.get("warnings", []):
        print(f"  warning  {warn}")
    if data.get("requires_approval"):
        print(f"  approval {', '.join(data['requires_approval'])}")
    return EXIT_OK if ok else EXIT_FAILURE


def _cmd_planning_approve(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            data = runtime.planning.approve(args.plan_id)
        except PlanningValidationError as exc:
            print(f"greatsage planning approve: {exc}", file=sys.stderr)
            return EXIT_INVALID
        except PlanningUnavailableError as exc:
            print(f"greatsage planning approve: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK
    print("Great Sage Plan Approved")
    print(f"  plan_id  {data.get('id', '-')}")
    print(f"  status   {data.get('status', '-')}")
    return EXIT_OK


def _cmd_planning_health(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        data = runtime.planning.health()
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK if data.get("available", False) else EXIT_FAILURE
    print("Great Sage Planning Health")
    print(f"  status    {data.get('status','unknown')}")
    print(f"  available {data.get('available', False)}")
    print(f"  enabled   {data.get('enabled','-')}")
    print(f"  detail    {data.get('detail') or ''}")
    return EXIT_OK if data.get("available", False) else EXIT_FAILURE


# --- skills ---------------------------------------------------------------


def _resolve_skill_ref(service: Any, skill_ref: str) -> dict[str, Any] | None:
    """Resolve a skill by id, else exact (case-insensitive) name."""
    data = service.get(skill_ref)
    if data is not None:
        return data
    ref = str(skill_ref).strip().casefold()
    if not ref:
        return None
    for item in service.list():
        if str(item.get("name", "")).strip().casefold() == ref:
            return item
    return None


def _coerce_skill_param(definition: dict[str, Any], key: str, raw: str) -> Any:
    """Coerce one --param KEY=VALUE string using the declared parameter type."""
    specs = {
        str(p.get("name")): p
        for p in definition.get("parameters", [])
        if isinstance(p, dict)
    }
    spec = specs.get(key)
    if spec is None:
        raise SkillValidationError(f"unknown skill parameter: {key!r}")
    kind = str(spec.get("type", "string"))
    if kind == "string":
        return raw
    if kind == "integer":
        try:
            return int(raw)
        except ValueError as exc:
            raise SkillValidationError(
                f"parameter {key!r} must be an integer, got {raw!r}"
            ) from exc
    if kind == "number":
        try:
            return float(raw)
        except ValueError as exc:
            raise SkillValidationError(
                f"parameter {key!r} must be a number, got {raw!r}"
            ) from exc
    if kind == "boolean":
        lowered = raw.strip().lower()
        if lowered in ("true", "yes", "1", "on"):
            return True
        if lowered in ("false", "no", "0", "off"):
            return False
        raise SkillValidationError(
            f"parameter {key!r} must be a boolean (true/false), got {raw!r}"
        )
    raise SkillValidationError(f"unsupported parameter type for {key!r}: {kind!r}")


def _cmd_skills_create(args: argparse.Namespace) -> int:
    import yaml

    path = Path(args.file)
    try:
        raw_text = path.read_text(encoding="utf-8")
        definition = yaml.safe_load(raw_text)
    except OSError as exc:
        print(f"greatsage skills create: cannot read {path}: {exc}", file=sys.stderr)
        return EXIT_INVALID
    except yaml.YAMLError as exc:
        print(f"greatsage skills create: invalid YAML: {exc}", file=sys.stderr)
        return EXIT_INVALID
    if not isinstance(definition, dict):
        print("greatsage skills create: definition must be a mapping", file=sys.stderr)
        return EXIT_INVALID
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            data = runtime.skills.add_skill(definition)
        except SkillValidationError as exc:
            print(f"greatsage skills create: {exc}", file=sys.stderr)
            return EXIT_INVALID
        except SkillUnavailableError as exc:
            print(f"greatsage skills create: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK
    print(
        f"Created skill {data['id']} ({data['name']}) with "
        f"{len(data.get('steps', []))} step(s), max risk {data.get('max_risk')}."
    )
    return EXIT_OK


def _cmd_skills_list(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            items = runtime.skills.list()
        except SkillUnavailableError as exc:
            print(f"greatsage skills list: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(items, indent=2))
        return EXIT_OK
    print("Great Sage Skills")
    if not items:
        print("  (none)")
    for item in items:
        print(
            f"  {item.get('id', '-'):<38} {item.get('max_risk', '-'):<7} "
            f"{len(item.get('steps', [])):>2} steps  {item.get('name', '')}"
        )
    return EXIT_OK


def _cmd_skills_get(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            data = _resolve_skill_ref(runtime.skills, args.skill_id)
        except SkillUnavailableError as exc:
            print(f"greatsage skills get: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if data is None:
        print(f"greatsage skills get: unknown skill: {args.skill_id}", file=sys.stderr)
        return EXIT_FAILURE
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK
    print("Great Sage Skill")
    print(f"  id          {data.get('id', '-')}")
    print(f"  name        {data.get('name', '-')}")
    print(f"  max_risk    {data.get('max_risk', '-')}")
    print(f"  description {data.get('description', '-')}")
    params = data.get("parameters", [])
    if params:
        print("  parameters")
        for param in params:
            req = "required" if param.get("required", True) else "optional"
            default = (
                f", default={param.get('default')!r}"
                if param.get("default") is not None
                else ""
            )
            print(f"    {param.get('name', '-')}: {param.get('type', 'string')} ({req}{default})")  # noqa: E501
    print("  steps")
    for step in data.get("steps", []):
        print(
            f"    {step.get('sequence', '-')}. [{step.get('tool_id', '-')}] "
            f"{step.get('description', '')}"
        )
    return EXIT_OK


def _cmd_skills_remove(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            resolved = _resolve_skill_ref(runtime.skills, args.skill_id)
            target = str(resolved.get("id")) if resolved else args.skill_id
            data = runtime.skills.remove(target)
        except SkillValidationError as exc:
            print(f"greatsage skills remove: {exc}", file=sys.stderr)
            return EXIT_INVALID
        except SkillUnavailableError as exc:
            print(f"greatsage skills remove: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK
    if data.get("removed"):
        print(f"Removed skill {data.get('skill_id', args.skill_id)}.")
        return EXIT_OK
    print(f"greatsage skills remove: unknown skill: {args.skill_id}", file=sys.stderr)
    return EXIT_FAILURE


def _parse_skill_params(
    args: argparse.Namespace, definition: dict[str, Any]
) -> dict[str, Any]:
    """Parse --params JSON and repeatable --param KEY=VALUE for a skill."""
    params: dict[str, Any] = {}
    if args.params is not None:
        try:
            parsed = json.loads(args.params)
        except json.JSONDecodeError as exc:
            raise SkillValidationError(f"--params is not valid JSON: {exc}") from exc
        if not isinstance(parsed, dict):
            raise SkillValidationError("--params must be a JSON object")
        params.update(parsed)
    for item in args.param or []:
        if "=" not in item:
            raise SkillValidationError("--param must be KEY=VALUE")
        key, raw = item.split("=", 1)
        key = key.strip()
        params[key] = _coerce_skill_param(definition, key, raw)
    return params


def _cmd_skills_run(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            definition = _resolve_skill_ref(runtime.skills, args.skill_id)
            if definition is None:
                print(
                    f"greatsage skills run: unknown skill: {args.skill_id}",
                    file=sys.stderr,
                )
                return EXIT_FAILURE
            params = _parse_skill_params(args, definition)
            report = runtime.skills.run(
                str(definition.get("id")), params, approved=args.approve
            )
        except SkillValidationError as exc:
            print(f"greatsage skills run: {exc}", file=sys.stderr)
            return EXIT_INVALID
        except SkillUnavailableError as exc:
            print(f"greatsage skills run: {exc}", file=sys.stderr)
            return EXIT_FAILURE
        except SageError as exc:
            print(f"greatsage skills run: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    success = report.state == TaskState.COMPLETED
    data = report.to_dict()
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK if success else EXIT_FAILURE
    print("Great Sage Skill Run")
    print(f"  skill_id {args.skill_id}")
    print(f"  task_id  {data.get('task_id', '-')}")
    print(f"  state    {data.get('state', '-')}")
    print(f"  steps    {data.get('completed_steps', 0)}/{data.get('total_steps', 0)}")
    if data.get("summary"):
        print(f"  summary  {data['summary']}")
    return EXIT_OK if success else EXIT_FAILURE


def _cmd_skills_propose(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            suggestions = runtime.agent.trace_suggestions()
            if not suggestions.get("available"):
                detail = suggestions.get("detail") or "agent trace history unavailable"
                print(f"greatsage skills propose: {detail}", file=sys.stderr)
                return EXIT_FAILURE
            result = runtime.skills.propose(suggestions.get("suggestions") or [])
        except SkillValidationError as exc:
            print(f"greatsage skills propose: {exc}", file=sys.stderr)
            return EXIT_INVALID
        except SkillUnavailableError as exc:
            print(f"greatsage skills propose: {exc}", file=sys.stderr)
            return EXIT_FAILURE
        except SageError as exc:
            print(f"greatsage skills propose: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    written: list[str] = []
    existing: list[str] = []
    if args.out:
        import yaml

        out_dir = Path(args.out)
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            for proposal in result["proposals"]:
                target = out_dir / f"{proposal['id']}.yaml"
                if target.exists():
                    existing.append(str(target))
                    continue
                with target.open("x", encoding="utf-8") as handle:
                    handle.write(yaml.safe_dump(proposal, sort_keys=False))
                written.append(str(target))
        except OSError as exc:
            print(f"greatsage skills propose: cannot write drafts: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    payload = dict(result)
    if args.out:
        payload["written"] = written
        payload["existing"] = existing
    if args.json:
        print(json.dumps(payload, indent=2))
        return EXIT_OK
    print("Great Sage Skill Proposals (drafts only; nothing saved automatically)")
    proposals = result.get("proposals") or []
    if not proposals:
        print("  no draftable repeated tool sequences found")
    for proposal in proposals:
        params = ", ".join(
            str(p.get("name", "-")) for p in proposal.get("parameters", [])
        ) or "none"
        metadata = proposal.get("metadata", {})
        sequence = " -> ".join(str(t) for t in metadata.get("tool_ids", []))
        print(
            f"  {proposal.get('id', '-')}  runs={metadata.get('supporting_runs', '-')}  "
            f"risk={proposal.get('max_risk', '-')}  {sequence}"
        )
        print(f"    name: {proposal.get('name', '')}")
        print(f"    params: {params}")
    for item in result.get("skipped") or []:
        joined = " -> ".join(str(t) for t in item.get("tool_ids", []))
        print(f"  skipped {joined}: {item.get('reason', '')}")
    for path in written:
        print(f"  wrote {path}")
    for path in existing:
        print(f"  kept existing {path}")
    return EXIT_OK


def _cmd_skills_evaluate(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            definition = _resolve_skill_ref(runtime.skills, args.skill_id)
            if definition is None:
                print(
                    f"greatsage skills evaluate: unknown skill: {args.skill_id}",
                    file=sys.stderr,
                )
                return EXIT_FAILURE
            params = _parse_skill_params(args, definition)
            evaluation = runtime.skills.evaluate(
                str(definition.get("id")), params, approved=args.approve
            )
        except SkillValidationError as exc:
            print(f"greatsage skills evaluate: {exc}", file=sys.stderr)
            return EXIT_INVALID
        except SkillUnavailableError as exc:
            print(f"greatsage skills evaluate: {exc}", file=sys.stderr)
            return EXIT_FAILURE
        except SageError as exc:
            print(f"greatsage skills evaluate: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    passed = bool(evaluation.get("passed"))
    if args.json:
        print(json.dumps(evaluation, indent=2))
        return EXIT_OK if passed else EXIT_FAILURE
    print("Great Sage Skill Evaluation")
    print(f"  evaluation_id {evaluation.get('evaluation_id', '-')}")
    print(
        f"  skill         {evaluation.get('skill_id', '-')} "
        f"(version {evaluation.get('skill_version', '-')})"
    )
    print(f"  task_id       {evaluation.get('task_id', '-')}")
    print(f"  state         {evaluation.get('state', '-')}")
    print(f"  passed        {passed}")
    print(
        f"  steps         {evaluation.get('completed_steps', 0)}/"
        f"{evaluation.get('total_steps', 0)} "
        f"(failed {evaluation.get('failed_steps', 0)})"
    )
    for item in evaluation.get("display_only_criteria", []):
        print(
            f"  criteria (display only) step {item.get('sequence', '-')} "
            f"[{item.get('tool_id', '-')}]: {item.get('text', '')}"
        )
    return EXIT_OK if passed else EXIT_FAILURE


def _cmd_skills_evaluations(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            definition = _resolve_skill_ref(runtime.skills, args.skill_id)
            if definition is None:
                print(
                    f"greatsage skills evaluations: unknown skill: {args.skill_id}",
                    file=sys.stderr,
                )
                return EXIT_FAILURE
            items = runtime.skills.evaluations(
                str(definition.get("id")), limit=args.limit
            )
        except SkillValidationError as exc:
            print(f"greatsage skills evaluations: {exc}", file=sys.stderr)
            return EXIT_INVALID
        except SkillUnavailableError as exc:
            print(f"greatsage skills evaluations: {exc}", file=sys.stderr)
            return EXIT_FAILURE
        except SageError as exc:
            print(f"greatsage skills evaluations: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(items, indent=2))
        return EXIT_OK
    print("Great Sage Skill Evaluations")
    if not items:
        print("  (none)")
    for item in items:
        print(
            f"  {item.get('evaluation_id', '-')}  v{item.get('skill_version', '-')}  "
            f"state={item.get('state', '-')}  passed={item.get('passed', False)}  "
            f"steps={item.get('completed_steps', 0)}/{item.get('total_steps', 0)}  "
            f"{item.get('created_at', '')}"
        )
    return EXIT_OK


def _cmd_skills_versions(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            definition = _resolve_skill_ref(runtime.skills, args.skill_id)
            if definition is None:
                print(
                    f"greatsage skills versions: unknown skill: {args.skill_id}",
                    file=sys.stderr,
                )
                return EXIT_FAILURE
            items = runtime.skills.versions(str(definition.get("id")))
        except SkillValidationError as exc:
            print(f"greatsage skills versions: {exc}", file=sys.stderr)
            return EXIT_INVALID
        except SkillUnavailableError as exc:
            print(f"greatsage skills versions: {exc}", file=sys.stderr)
            return EXIT_FAILURE
        except SageError as exc:
            print(f"greatsage skills versions: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(items, indent=2))
        return EXIT_OK
    print("Great Sage Skill Versions")
    if not items:
        print("  (none)")
    for item in items:
        note = f"  {item.get('note', '')}" if item.get("note") else ""
        print(
            f"  v{item.get('version', '-')}  {item.get('created_at', '')}{note}"
        )
    return EXIT_OK


def _cmd_skills_update(args: argparse.Namespace) -> int:
    import yaml

    path = Path(args.file)
    try:
        raw_text = path.read_text(encoding="utf-8")
        definition = yaml.safe_load(raw_text)
    except OSError as exc:
        print(f"greatsage skills update: cannot read {path}: {exc}", file=sys.stderr)
        return EXIT_INVALID
    except yaml.YAMLError as exc:
        print(f"greatsage skills update: invalid YAML: {exc}", file=sys.stderr)
        return EXIT_INVALID
    if not isinstance(definition, dict):
        print("greatsage skills update: definition must be a mapping", file=sys.stderr)
        return EXIT_INVALID
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            resolved = _resolve_skill_ref(runtime.skills, args.skill_id)
            if resolved is None:
                print(
                    f"greatsage skills update: unknown skill: {args.skill_id}",
                    file=sys.stderr,
                )
                return EXIT_FAILURE
            data = runtime.skills.update_skill(
                str(resolved.get("id")), definition, note=args.note or ""
            )
        except SkillValidationError as exc:
            print(f"greatsage skills update: {exc}", file=sys.stderr)
            return EXIT_INVALID
        except SkillUnavailableError as exc:
            print(f"greatsage skills update: {exc}", file=sys.stderr)
            return EXIT_FAILURE
        except SageError as exc:
            print(f"greatsage skills update: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK
    print(
        f"Updated skill {data.get('id', args.skill_id)} ({data.get('name', '')}) "
        f"to version {data.get('version', '-')} with "
        f"{len(data.get('steps', []))} step(s), max risk {data.get('max_risk', '-')}."
    )
    return EXIT_OK


def _cmd_skills_rollback(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            resolved = _resolve_skill_ref(runtime.skills, args.skill_id)
            if resolved is None:
                print(
                    f"greatsage skills rollback: unknown skill: {args.skill_id}",
                    file=sys.stderr,
                )
                return EXIT_FAILURE
            data = runtime.skills.rollback(str(resolved.get("id")), to=args.to)
        except SkillValidationError as exc:
            print(f"greatsage skills rollback: {exc}", file=sys.stderr)
            return EXIT_INVALID
        except SkillUnavailableError as exc:
            print(f"greatsage skills rollback: {exc}", file=sys.stderr)
            return EXIT_FAILURE
        except SageError as exc:
            print(f"greatsage skills rollback: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK
    print(
        f"Rolled back skill {data.get('id', args.skill_id)} to version "
        f"{data.get('restored_from', args.to)} as new version {data.get('version', '-')}."
    )
    return EXIT_OK


def _cmd_skills_health(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        data = runtime.skills.health()
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK if data.get("available", False) else EXIT_FAILURE
    print("Great Sage Skills Health")
    print(f"  status    {data.get('status', 'unknown')}")
    print(f"  available {data.get('available', False)}")
    print(f"  enabled   {data.get('enabled', '-')}")
    print(f"  count     {data.get('count', 0)}")
    print(f"  detail    {data.get('detail') or ''}")
    return EXIT_OK if data.get("available", False) else EXIT_FAILURE


# --- scheduler ------------------------------------------------------------


def _cmd_schedule_add(args: argparse.Namespace) -> int:
    from greatsage.scheduler.limits import MIN_INTERVAL_SECONDS

    kind = str(args.kind).strip().lower()
    if kind not in ("briefing", "tool", "skill", "agent"):
        print(
            f"greatsage schedule add: unknown kind {args.kind!r} "
            "(expected briefing | tool | skill | agent)",
            file=sys.stderr,
        )
        return EXIT_INVALID
    if args.every is None or args.every < MIN_INTERVAL_SECONDS:
        print(
            "greatsage schedule add: --every must be an integer "
            f">= {MIN_INTERVAL_SECONDS} seconds",
            file=sys.stderr,
        )
        return EXIT_INVALID
    allowed_tools: list[str] | None = None
    if args.allowed_tools:
        allowed_tools = [item.strip() for item in args.allowed_tools.split(",") if item.strip()]
        if not allowed_tools:
            print("greatsage schedule add: --allowed-tools must list tool ids", file=sys.stderr)
            return EXIT_INVALID
    payload: dict = {}
    if kind == "briefing":
        payload = {"days": args.days}
        if args.out:
            payload["out"] = args.out
    elif kind == "tool":
        if not str(args.tool or "").strip():
            print(
                "greatsage schedule add: tool schedules require --tool TOOL_ID",
                file=sys.stderr,
            )
            return EXIT_INVALID
        try:
            parsed_args = json.loads(args.args or "{}")
        except json.JSONDecodeError as exc:
            print(f"greatsage schedule add: --args is not valid JSON: {exc}", file=sys.stderr)
            return EXIT_INVALID
        if not isinstance(parsed_args, dict):
            print("greatsage schedule add: --args must be a JSON object", file=sys.stderr)
            return EXIT_INVALID
        payload = {"tool_id": args.tool.strip(), "arguments": parsed_args}
    elif kind == "skill":
        if not str(args.skill or "").strip():
            print(
                "greatsage schedule add: skill schedules require --skill SKILL_ID",
                file=sys.stderr,
            )
            return EXIT_INVALID
        params: dict = {}
        if args.params is not None:
            try:
                parsed_params = json.loads(args.params)
            except json.JSONDecodeError as exc:
                print(
                    f"greatsage schedule add: --params is not valid JSON: {exc}",
                    file=sys.stderr,
                )
                return EXIT_INVALID
            if not isinstance(parsed_params, dict):
                print("greatsage schedule add: --params must be a JSON object", file=sys.stderr)
                return EXIT_INVALID
            params = parsed_params
        payload = {"skill_id": args.skill.strip(), "params": params}
    else:  # agent
        if not str(args.prompt or "").strip():
            print(
                "greatsage schedule add: agent schedules require --prompt TEXT",
                file=sys.stderr,
            )
            return EXIT_INVALID
        payload = {"prompt": args.prompt.strip()}
        if args.provider:
            payload["provider"] = args.provider.strip()
        if args.model:
            payload["model"] = args.model.strip()
        if args.max_steps is not None:
            payload["max_steps"] = args.max_steps
    if allowed_tools is not None:
        payload["allowed_tools"] = allowed_tools
    if args.quiet_hours:
        raw_quiet = str(args.quiet_hours).strip()
        start, sep, end = raw_quiet.partition("-")
        if not sep or not start.strip() or not end.strip():
            print(
                "greatsage schedule add: --quiet-hours must be HH:MM-HH:MM",
                file=sys.stderr,
            )
            return EXIT_INVALID
        payload["quiet_hours"] = {"start": start.strip(), "end": end.strip()}
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        if kind == "skill":
            try:
                needed = runtime.skills.allowed_tool_ids(payload["skill_id"])
            except SkillValidationError as exc:
                print(f"greatsage schedule add: {exc}", file=sys.stderr)
                return EXIT_INVALID
            except SkillUnavailableError as exc:
                print(f"greatsage schedule add: {exc}", file=sys.stderr)
                return EXIT_FAILURE
            if allowed_tools is not None:
                outside = sorted({tool for tool in needed if tool not in allowed_tools})
                if outside:
                    print(
                        "greatsage schedule add: skill tools outside allowlist: "
                        + ", ".join(outside),
                        file=sys.stderr,
                    )
                    return EXIT_INVALID
        try:
            data = runtime.scheduler.add(
                name=args.name, kind=kind,
                interval_seconds=args.every, payload=payload,
            )
        except SchedulerValidationError as exc:
            print(f"greatsage schedule add: {exc}", file=sys.stderr)
            return EXIT_INVALID
        except SchedulerUnavailableError as exc:
            print(f"greatsage schedule add: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK
    print(f"Scheduled {data['id']} ({data['kind']} every {data['interval_seconds']}s).")
    return EXIT_OK


def _cmd_schedule_list(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            items = runtime.scheduler.list()
        except SchedulerUnavailableError as exc:
            print(f"greatsage schedule list: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(items, indent=2))
        return EXIT_OK
    print("Great Sage Schedules")
    if not items:
        print("  (none)")
    for it in items:
        state = "on " if it.get("enabled") else "off"
        print(f"  {it.get('id','-'):<38} {state} {it.get('kind','-'):<10} every {it.get('interval_seconds',0)}s {it.get('name','')}")  # noqa: E501
    return EXIT_OK


def _cmd_schedule_remove(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            data = runtime.scheduler.remove(args.schedule_id)
        except SchedulerValidationError as exc:
            print(f"greatsage schedule remove: {exc}", file=sys.stderr)
            return EXIT_INVALID
        except SchedulerUnavailableError as exc:
            print(f"greatsage schedule remove: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK
    if data.get("removed"):
        print(f"Removed schedule {args.schedule_id}.")
        return EXIT_OK
    print(f"greatsage schedule remove: unknown schedule: {args.schedule_id}", file=sys.stderr)
    return EXIT_FAILURE


def _cmd_schedule_tick(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            data = runtime.scheduler.tick()
        except SchedulerUnavailableError as exc:
            print(f"greatsage schedule tick: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK
    print(f"Tick ran {data.get('ran_count', 0)} schedule(s).")
    for run in data.get("ran", []):
        mark = "ok" if run.get("ok") else "FAILED"
        print(f"  {run.get('schedule_id','-'):<38} {mark} {run.get('name','')}")
    if data.get("skipped_count"):
        print(f"Skipped {data.get('skipped_count', 0)} in quiet hours.")
    return EXIT_OK


def _cmd_schedule_health(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        data = runtime.scheduler.health()
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK if data.get("available", False) else EXIT_FAILURE
    print("Great Sage Scheduler Health")
    print(f"  status    {data.get('status','unknown')}")
    print(f"  available {data.get('available', False)}")
    print(f"  enabled   {data.get('enabled','-')}")
    print(f"  detail    {data.get('detail') or ''}")
    return EXIT_OK if data.get("available", False) else EXIT_FAILURE


# --- telegram --------------------------------------------------------------


def _telegram_briefing_text(runtime: Runtime, include_content: bool) -> str:
    try:
        from greatsage.memory.models import MemoryType as _MemoryType

        overall = runtime.overall_health().value
        cutoff = datetime.now(UTC) - timedelta(days=1)
        episodes = runtime.memory.retrieve(
            memory_type=_MemoryType.EPISODIC, created_after=cutoff, limit=5
        )
        tasks = runtime.task.list(limit=50)
        open_tasks = [t for t in tasks if t.get("state") in ("pending", "running", "paused")]
        plans = runtime.planning.list()
        open_plans = [p for p in plans if p.get("status") in ("draft", "ready", "running")]
        lines = [
            f"health: {overall}",
            f"episodes (24h): {episodes.total}",
            f"open tasks: {len(open_tasks)}",
            f"open plans: {len(open_plans)}",
        ]
        if include_content:
            for item in episodes.items:
                content = item.memory.content
                text = content if isinstance(content, str) else json.dumps(content)
                lines.append(f"- {' '.join(text.split())[:160]}")
        return "\n".join(lines)
    except Exception as exc:
        return f"briefing unavailable: {exc}"[:200]


def _telegram_status_text(runtime: Runtime) -> str:
    try:
        return f"Great Sage {runtime.overall_health().value}"
    except Exception as exc:
        return f"status unavailable: {exc}"[:200]


def _telegram_screenshot_reply(runtime: Runtime, allow: bool) -> object:
    """Capture the screen for Telegram. Pixels only with operator opt-in.

    NOTE: Telegram has no interactive approval prompt (nobody is at the
    keyboard), so screenshots require BOTH the chat
    allowlist AND `listen --content` — the operator's explicit standing
    approval for secret-dense pixels to leave the machine. The capture still
    runs through ToolService (policy, path checks, approval, audit).
    """
    if not allow:
        return "screenshots need listen --content (secret-dense pixels stay home otherwise)."
    try:
        import time as _time

        from greatsage.telegram.approval import TelegramScreenshotApprovalProvider

        # The tool call still crosses ToolService: policy, path checks,
        # approval, and TOOL_* audit events are identical to every other run.
        stamp = _time.strftime("%Y%m%dT%H%M%S")
        filename = f"shot-{stamp}-{uuid.uuid4().hex[:8]}.bmp"
        shot = runtime.config.tools.working_directory / "telegram" / filename
        request = ToolRequest(
            request_id=f"telegram-screenshot-{uuid.uuid4().hex}",
            tool_id="gui.screenshot",
            arguments={"out": str(shot)},
            source="telegram",
        )
        previous = runtime.tools.approval
        runtime.tools.approval = TelegramScreenshotApprovalProvider(previous)
        try:
            result = runtime.tools.execute(request)
        finally:
            runtime.tools.approval = previous
        if not result.success:
            return f"screenshot unavailable: {result.error or 'unknown'}"[:200]
        output = result.output or {}
        saved_to = output.get("saved_to")
        if not isinstance(saved_to, str) or not saved_to:
            return "screenshot unavailable: tool returned no saved file"
        data = Path(saved_to).read_bytes()
        caption = f"screen {output.get('width', '?')}x{output.get('height', '?')}"
        return {"photo": data, "caption": caption}
    except (
        ToolNotFoundError,
        ToolPermissionDeniedError,
        ToolUnavailableError,
        ToolValidationError,
    ) as exc:
        return f"screenshot unavailable: {exc}"[:200]
    except Exception as exc:
        return f"screenshot unavailable: {exc}"[:200]


def _cmd_telegram_health(args: argparse.Namespace) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        data = runtime.telegram.health()
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK if data.get("available", False) else EXIT_FAILURE
    print("Great Sage Telegram Health")
    print(f"  status    {data.get('status','unknown')}")
    print(f"  available {data.get('available', False)}")
    print(f"  enabled   {data.get('enabled','-')}")
    print(f"  detail    {data.get('detail') or ''}")
    return EXIT_OK if data.get("available", False) else EXIT_FAILURE


def _cmd_telegram_listen(args: argparse.Namespace) -> int:
    from greatsage.telegram.client import TelegramError

    if args.for_seconds is None or args.for_seconds < 1:
        print("greatsage telegram listen: --for must be >= 1 second", file=sys.stderr)
        return EXIT_INVALID
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            data = runtime.telegram.listen(
                once=args.once,
                for_seconds=args.for_seconds,
                handlers={
                    "briefing": lambda: _telegram_briefing_text(runtime, args.content),
                    "status": lambda: _telegram_status_text(runtime),
                    "screenshot": lambda: _telegram_screenshot_reply(runtime, args.content),
                },
            )
        except TelegramError as exc:
            print(f"greatsage telegram listen: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK
    print(
        f"Telegram listen done: {data.get('received', 0)} received, "
        f"{data.get('replied', 0)} replied, {data.get('ignored', 0)} ignored, "
        f"{data.get('errors', 0)} errors."
    )
    return EXIT_OK


# --- audit ---------------------------------------------------------------


def _audit_log_path(args: argparse.Namespace) -> Path:
    loaded = load_config(args.config)
    return loaded.config.security.audit_log


def _cmd_audit_tail(args: argparse.Namespace) -> int:
    from greatsage.observability.audit_view import (
        TAIL_MAX,
        AuditLogError,
        describe,
        tail_audit,
    )

    if args.lines < 1 or args.lines > TAIL_MAX:
        print(
            f"greatsage audit tail: --lines must be 1..{TAIL_MAX}",
            file=sys.stderr,
        )
        return EXIT_INVALID
    try:
        path = _audit_log_path(args)
        entries = tail_audit(path, lines=args.lines)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    except AuditLogError as exc:
        print(f"greatsage audit tail: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    if args.json:
        print(json.dumps(entries, indent=2))
        return EXIT_OK
    if not entries:
        print("Audit log is empty.")
        return EXIT_OK
    for entry in entries:
        print(describe(entry))
    return EXIT_OK


def _cmd_audit_search(args: argparse.Namespace) -> int:
    from greatsage.observability.audit_view import (
        QUERY_MAX,
        SEARCH_MAX,
        AuditLogError,
        describe,
        search_audit,
    )

    query = str(args.query or "").strip()
    if not query or len(query) > QUERY_MAX:
        print(
            f"greatsage audit search: query must be 1..{QUERY_MAX} characters",
            file=sys.stderr,
        )
        return EXIT_INVALID
    if args.limit < 1 or args.limit > SEARCH_MAX:
        print(
            f"greatsage audit search: --limit must be 1..{SEARCH_MAX}",
            file=sys.stderr,
        )
        return EXIT_INVALID
    try:
        path = _audit_log_path(args)
        entries = search_audit(path, query, limit=args.limit)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    except AuditLogError as exc:
        print(f"greatsage audit search: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    if args.json:
        print(json.dumps(entries, indent=2))
        return EXIT_OK
    if not entries:
        print("No audit entries matched.")
        return EXIT_OK
    for entry in entries:
        print(describe(entry))
    return EXIT_OK


# --- control plane -------------------------------------------------------


def _serve_runtime_dir(args: argparse.Namespace) -> Path:
    loaded = load_config(args.config)
    return Path(loaded.config.core.runtime_dir)


def _format_serve_state(state: Any) -> None:
    print("Great Sage Control Plane")
    print(f"  status {state.get('status')}")
    if state.get("state"):
        data = state["state"]
        print(f"  pid    {data.get('pid')}")
        print(f"  url    {data.get('url')}")
        print(f"  since  {data.get('started_at')}")
        if data.get("log_path"):
            print(f"  log    {data.get('log_path')}")
    elif state.get("detail"):
        print(f"  detail {state['detail']}")


def _cmd_serve_status(args: argparse.Namespace) -> int:
    from greatsage.control.process import status

    try:
        runtime_dir = _serve_runtime_dir(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    result = status(runtime_dir)
    _format_serve_state(result)
    return EXIT_OK if result["status"] == "running" else EXIT_FAILURE


def _cmd_serve_stop(args: argparse.Namespace) -> int:
    from greatsage.control.process import ServeProcessError, stop_background

    try:
        runtime_dir = _serve_runtime_dir(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        state = stop_background(runtime_dir)
    except ServeProcessError as exc:
        print(f"greatsage serve stop: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    print(f"Great Sage Control Plane stopped (pid {state.pid})")
    return EXIT_OK


def _cmd_serve_background(args: argparse.Namespace) -> int:
    from greatsage.control.process import ServeProcessError, start_background

    if args.port == 0:
        print(
            "greatsage serve: --background requires an explicit non-zero port",
            file=sys.stderr,
        )
        return EXIT_INVALID
    try:
        runtime_dir = _serve_runtime_dir(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        state = start_background(
            runtime_dir=runtime_dir,
            host=args.host,
            port=args.port,
            config_path=args.config,
            cwd=Path.cwd(),
        )
    except ServeProcessError as exc:
        print(f"greatsage serve: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    print("Great Sage Control Plane")
    print(f"  status running in background (pid {state.pid})")
    print(f"  url    {state.url}")
    print(f"  log    {state.log_path}")
    print("  stop   greatsage serve stop")
    return EXIT_OK


def _cmd_code(args: argparse.Namespace) -> int:
    """Run the interactive code terminal (delegation + inline approvals)."""
    from greatsage.code.cli import run_code_command

    return run_code_command(args)


def _cmd_serve(args: argparse.Namespace) -> int:
    from greatsage.control.errors import ControlValidationError
    from greatsage.control.server import ControlServer

    if args.serve_command == "status":
        if args.background:
            print("greatsage serve: --background cannot be used with status", file=sys.stderr)
            return EXIT_INVALID
        return _cmd_serve_status(args)
    if args.serve_command == "stop":
        if args.background:
            print("greatsage serve: --background cannot be used with stop", file=sys.stderr)
            return EXIT_INVALID
        return _cmd_serve_stop(args)
    if args.host not in ("127.0.0.1", "localhost"):
        print(
            "greatsage serve: the control plane only binds to loopback "
            "(127.0.0.1 or localhost)",
            file=sys.stderr,
        )
        return EXIT_INVALID
    if args.background:
        return _cmd_serve_background(args)
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        server = ControlServer(runtime, host=args.host, port=args.port)
    except (OSError, ControlValidationError) as exc:
        print(f"greatsage serve: {exc}", file=sys.stderr)
        asyncio.run(runtime.stop())
        return EXIT_FAILURE
    print("Great Sage Control Plane")
    print(f"  url    {server.url}")
    print("  scope  loopback only; mutating API calls require the page token")
    print("  stop   Ctrl+C")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\ncontrol plane stopped", file=sys.stderr)
    finally:
        server.stop()
        asyncio.run(runtime.stop())
    return EXIT_OK


# --- hud -----------------------------------------------------------------


def _cmd_hud(args: argparse.Namespace, *, compact: bool) -> int:
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        service = HudService()
        try:
            snapshot = service.snapshot(
                runtime, limit=args.limit, sections=args.sections
            )
        except HudValidationError as exc:
            print(f"greatsage {args.command}: {exc}", file=sys.stderr)
            return EXIT_INVALID
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(snapshot.to_dict(), indent=2))
        return EXIT_OK
    if compact and args.sections is None:
        print(format_status(snapshot))
    else:
        print(format_dashboard(snapshot))
    return EXIT_OK


# --- vision ---------------------------------------------------------------


def _vision_service_from_args(args: argparse.Namespace) -> VisionService:
    try:
        loaded = load_config(args.config)
    except ConfigurationError:
        raise
    from greatsage.vision.capture import build_capture_manager
    from greatsage.vision.grounding import build_grounding

    service = VisionService(
        capture=build_capture_manager(),
        grounding=build_grounding(base_url=loaded.config.ai.local.base_url),
    )
    service.start(loaded.config)
    return service


def _cmd_vision_health(args: argparse.Namespace) -> int:
    try:
        service = _vision_service_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        data = service.health()
    finally:
        service.shutdown()
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK if data.get("available", False) else EXIT_FAILURE
    print("Great Sage Vision Health")
    print(f"  status    {data.get('status', 'unknown')}")
    print(f"  available {data.get('available', False)}")
    print(f"  backend   {data.get('backend', '-')}")
    print(f"  detail    {data.get('detail') or ''}")
    return EXIT_OK if data.get("available", False) else EXIT_FAILURE


def _cmd_vision_capture(args: argparse.Namespace) -> int:
    try:
        service = _vision_service_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            record = service.capture(
                width=args.width or DEFAULT_VISION_WIDTH,
                height=args.height or DEFAULT_VISION_HEIGHT,
                monitor=args.monitor,
                session_id=args.session_id,
                output_path=args.out,
            )
        except VisionValidationError as exc:
            print(f"greatsage vision capture: {exc}", file=sys.stderr)
            return EXIT_INVALID
        except (VisionUnavailableError, VisionError) as exc:
            print(f"greatsage vision capture: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        service.shutdown()
    if args.json:
        print(json.dumps(record.to_dict(), indent=2))
        return EXIT_OK
    print("Great Sage Vision Capture")
    print(f"  id           {record.id}")
    print(f"  backend      {record.backend.value}")
    print(f"  dimensions   {record.width}x{record.height}")
    print(f"  monitor      {record.metadata.get('monitor', 'primary')}")
    print(f"  size_bytes   {record.size_bytes}")
    print(f"  sha256       {record.sha256[:16]}…")
    print(f"  output_path  {record.output_path or '-'}")
    return EXIT_OK


def _cmd_vision_describe(args: argparse.Namespace) -> int:
    try:
        service = _vision_service_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            if args.capture_id:
                target = args.capture_id
            else:
                latest = service.latest()
                if latest is None:
                    print("greatsage vision describe: no captures stored", file=sys.stderr)
                    return EXIT_FAILURE
                target = latest.id
            description = service.describe(
                target,
                session_id=args.session_id,
                max_regions=args.max_regions,
            )
        except VisionValidationError as exc:
            print(f"greatsage vision describe: {exc}", file=sys.stderr)
            return EXIT_INVALID
        except (VisionUnavailableError, VisionError) as exc:
            print(f"greatsage vision describe: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        service.shutdown()
    if args.json:
        print(json.dumps(description.to_dict(), indent=2))
        return EXIT_OK
    print("Great Sage Vision Description")
    print(f"  capture_id {description.capture_id}")
    print(f"  backend    {description.backend.value}")
    print(f"  summary    {description.summary}")
    print(f"  regions    {len(description.regions)}")
    for region in list(description.regions)[:8]:
        print(f"    {region.label} ({region.x},{region.y} {region.width}x{region.height})")  # noqa: E501
    return EXIT_OK


# --- voice -----------------------------------------------------------------


def _voice_service_from_args(args: argparse.Namespace) -> VoiceService:
    try:
        loaded = load_config(args.config)
    except ConfigurationError:
        raise
    service = VoiceService()
    service.start(loaded.config)
    return service


def _cmd_voice_health(args: argparse.Namespace) -> int:
    try:
        service = _voice_service_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        data = service.health()
    finally:
        service.shutdown()
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK if data.get("available", False) else EXIT_FAILURE
    print("Great Sage Voice Health")
    print(f"  status    {data.get('status', 'unknown')}")
    print(f"  available {data.get('available', False)}")
    stt = f"{data.get('stt_backend', '-')} (available={data.get('stt_available', False)})"
    tts = f"{data.get('tts_backend', '-')} (available={data.get('tts_available', False)})"
    print(f"  stt       {stt}")
    print(f"  tts       {tts}")
    print(f"  detail    {data.get('detail') or ''}")
    return EXIT_OK if data.get("available", False) else EXIT_FAILURE


def _cmd_voice_warmup(args: argparse.Namespace) -> int:
    try:
        loaded = load_config(args.config)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    from greatsage.voice.backends import build_stt_manager
    from greatsage.voice.limits import default_limits

    try:
        manager = build_stt_manager(
            loaded.config, default_limits(), allow_download=True
        )
        model = manager.warmup()
    except VoiceValidationError as exc:
        print(f"greatsage voice warmup: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    data = {
        "engine": manager.backend_name,
        "model": model,
        "ready": True,
    }
    if args.json:
        print(json.dumps(data, indent=2))
    elif model is None:
        print(f"STT engine {manager.backend_name!r} needs no model download.")
    else:
        print(f"STT model ready: {model} ({manager.backend_name})")
    return EXIT_OK


def _cmd_voice_shortcut(args: argparse.Namespace) -> int:
    try:
        loaded = load_config(args.config)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    from greatsage.voice.launcher import (
        install_desktop_shortcut,
        remove_desktop_shortcut,
    )

    act = bool(getattr(args, "act", False))
    name = args.name or ("Great Sage Actions" if act else "Great Sage Voice")
    try:
        if args.remove:
            data = remove_desktop_shortcut(
                name=name, desktop_dir=args.desktop
            )
        else:
            data = install_desktop_shortcut(
                config_path=loaded.config_path,
                name=name,
                desktop_dir=args.desktop,
                act=act,
            )
    except VoiceValidationError as exc:
        print(f"greatsage voice shortcut: {exc}", file=sys.stderr)
        return EXIT_INVALID
    if args.json:
        print(json.dumps(data, indent=2))
    elif args.remove:
        if data["removed"]:
            print(f"Removed {data['path']}")
        else:
            print(f"No shortcut at {data['path']}")
    else:
        print(f"{name} shortcut installed")
        print(f"  path   {data['path']}")
        if act:
            print(
                "  double-click it, then say 'Great Sage, open Chrome and "
                "search ...'; risky steps ask aloud for yes or no"
            )
        else:
            print("  double-click it, then say 'Great Sage' or 'Great Sage, <question>'")
    return EXIT_OK


def _cmd_voice_listen(args: argparse.Namespace) -> int:
    if (args.text is None) == (args.audio_path is None):
        print(
            "greatsage voice listen: provide exactly one of --text or --audio-path",
            file=sys.stderr,
        )
        return EXIT_INVALID
    try:
        service = _voice_service_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            audio: bytes | None = None
            if args.audio_path is not None:
                try:
                    audio = Path(args.audio_path).read_bytes()
                except OSError as exc:
                    print(f"greatsage voice listen: cannot read audio file: {exc}", file=sys.stderr)
                    return EXIT_INVALID
            record = service.listen(
                args.text, audio=audio, session_id=args.session_id
            )
        except VoiceValidationError as exc:
            print(f"greatsage voice listen: {exc}", file=sys.stderr)
            return EXIT_INVALID
        except (VoiceUnavailableError, VoiceError) as exc:
            print(f"greatsage voice listen: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        service.shutdown()
    if args.json:
        print(json.dumps(record.to_dict(include_text=True), indent=2))
        return EXIT_OK
    print("Great Sage Voice Transcript")
    print(f"  id         {record.id}")
    print(f"  backend    {record.backend.value}")
    print(f"  text_chars {record.text_chars}")
    print(f"  text       {record.text}")
    return EXIT_OK


def _cmd_voice_speak(args: argparse.Namespace) -> int:
    if not args.text or not args.text.strip():
        print("greatsage voice speak: --text must not be empty", file=sys.stderr)
        return EXIT_INVALID
    try:
        service = _voice_service_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    try:
        try:
            record = service.speak(
                args.text, session_id=args.session_id, output_path=args.out
            )
        except VoiceValidationError as exc:
            print(f"greatsage voice speak: {exc}", file=sys.stderr)
            return EXIT_INVALID
        except (VoiceUnavailableError, VoiceError) as exc:
            print(f"greatsage voice speak: {exc}", file=sys.stderr)
            return EXIT_FAILURE
    finally:
        service.shutdown()
    if args.json:
        print(json.dumps(record.to_dict(), indent=2))
        return EXIT_OK
    print("Great Sage Voice Speech")
    print(f"  id           {record.id}")
    print(f"  backend      {record.backend.value}")
    print(f"  text_chars   {record.text_chars}")
    print(f"  size_bytes   {record.size_bytes}")
    print(f"  output_path  {record.output_path or '-'}")
    return EXIT_OK


def _cmd_health(args: argparse.Namespace) -> int:
    try:
        runtime = Runtime.create(args.config)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID

    try:
        asyncio.run(runtime.start())
    except SageError as exc:
        print(f"greatsage health: {exc}", file=sys.stderr)
        return EXIT_FAILURE

    print("Great Sage Health")
    try:
        reports = runtime.health_report()
        for report in reports:
            label = COMPONENT_LABELS.get(report.component, report.component)
            print(f"  {label:<18} {report.status.value}")
            if report.status is HealthStatus.UNHEALTHY:
                print(f"    detail: {report.detail}")
        overall = runtime.overall_health()
        print(f"\nOverall          {overall.value}")
    finally:
        asyncio.run(runtime.stop())

    return EXIT_OK if overall is not HealthStatus.UNHEALTHY else EXIT_FAILURE


def _cmd_briefing(args: argparse.Namespace) -> int:
    """Deterministic daily brief (read-only, no AI calls).

    Composes health + recent episodic memory + open tasks/plans + delegation
    status. Every section is failure-isolated: one unavailable subsystem marks
    its section instead of failing the brief.
    """
    days = args.days
    if days is None or days < 1:
        print(
            "greatsage briefing: --days must be an integer >= 1",
            file=sys.stderr,
        )
        return EXIT_INVALID
    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    except SageError as exc:
        print(f"greatsage briefing: runtime startup failed: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    try:
        brief: dict = {"days": days}
        try:
            reports = runtime.health_report()
            overall = runtime.overall_health()
            brief["health"] = {
                "overall": overall.value,
                "components": [
                    {
                        "component": r.component,
                        "status": r.status.value,
                        "detail": r.detail,
                    }
                    for r in reports
                ],
            }
        except Exception as exc:  # failure-isolated section
            brief["health"] = {"overall": "unknown", "error": str(exc)}
        try:
            cutoff = datetime.now(UTC) - timedelta(days=days)
            episodes = runtime.memory.retrieve(
                memory_type=MemoryType.EPISODIC,
                created_after=cutoff,
                limit=None,
            )
            brief["episodes"] = {
                "count": episodes.total,
                "items": [
                    item.to_dict(include_content=args.content)
                    for item in episodes.items[:5]
                ],
            }
        except Exception as exc:  # failure-isolated section
            brief["episodes"] = {"count": 0, "error": str(exc)}
        try:
            tasks = runtime.task.list(limit=50)
            brief["tasks"] = {
                "open": [
                    t for t in tasks
                    if t.get("state") in ("pending", "running", "paused")
                ],
            }
        except Exception as exc:  # failure-isolated section
            brief["tasks"] = {"open": [], "error": str(exc)}
        try:
            plans = runtime.planning.list()
            brief["plans"] = {
                "open": [
                    p for p in plans
                    if p.get("status") in ("draft", "ready", "running")
                ],
            }
        except Exception as exc:  # failure-isolated section
            brief["plans"] = {"open": [], "error": str(exc)}
        try:
            delegation = runtime.delegation.health()
            brief["delegation"] = {
                "status": delegation.get("status", "unknown"),
                "available": delegation.get("available", False),
                "active_tasks": delegation.get("active_tasks", 0),
            }
        except Exception as exc:  # failure-isolated section
            brief["delegation"] = {
                "status": "unknown", "available": False, "error": str(exc),
            }
    finally:
        asyncio.run(runtime.stop())
    if args.json:
        print(json.dumps(brief, indent=2))
        return EXIT_OK
    print("Great Sage Briefing")
    health = brief.get("health", {})
    print(f"  health     {health.get('overall', 'unknown')}")
    for component in health.get("components", []):
        if component.get("status") != "HEALTHY":
            print(f"    ! {component.get('component')}: {component.get('status')}")
    episodes = brief.get("episodes", {})
    print(f"  episodes   {episodes.get('count', 0)} in last {days} day(s)")
    if args.content:
        for item in episodes.get("items", []):
            content = item.get("content", "")
            text = content if isinstance(content, str) else json.dumps(content)
            print(f"    - {' '.join(text.split())[:80]}")
    tasks = brief.get("tasks", {}).get("open", [])
    print(f"  tasks      {len(tasks)} open")
    for task in tasks[:5]:
        print(f"    - {task.get('state', '-'):<10} {str(task.get('goal', ''))[:60]}")
    plans = brief.get("plans", {}).get("open", [])
    print(f"  plans      {len(plans)} open")
    for plan in plans[:5]:
        print(f"    - {plan.get('status', '-'):<10} {str(plan.get('goal', ''))[:60]}")
    delegation = brief.get("delegation", {})
    print(
        f"  delegation {delegation.get('status', 'unknown')} "
        f"({delegation.get('active_tasks', 0)} active)"
    )
    return EXIT_OK


def _format_chat_time(value: str) -> str:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value[:16]
    return parsed.astimezone().strftime("%Y-%m-%d %H:%M")


def _cmd_chat_history(args: argparse.Namespace) -> int:
    """List, show, forget, or clear stored chat sessions (no runtime startup)."""
    modes = (
        bool(getattr(args, "history", False)),
        bool(getattr(args, "show", None)),
        bool(getattr(args, "forget", None)),
        bool(getattr(args, "clear_history", False)),
    )
    if sum(modes) > 1:
        print(
            "greatsage chat: choose one of --history, --show, --forget, "
            "--clear-history",
            file=sys.stderr,
        )
        return EXIT_INVALID
    try:
        loaded = load_config(args.config)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID

    from greatsage.chat_history import DATABASE_NAME, ChatHistoryStore

    store = ChatHistoryStore(loaded.config.core.data_dir / DATABASE_NAME)
    try:
        store.open()
        if args.history:
            sessions = store.list_sessions(limit=50)
            if args.json:
                print(json.dumps([session.to_dict() for session in sessions], indent=2))
                return EXIT_OK
            if not sessions:
                print("No stored chat sessions.")
                return EXIT_OK
            print(f"Stored chat sessions ({len(sessions)}):")
            for session in sessions:
                title = session.title or "(no title)"
                turns = "1 turn" if session.turns == 1 else f"{session.turns} turns"
                print(
                    f"  {session.id}  {_format_chat_time(session.updated_at)}  "
                    f"{turns:>7}  {title}"
                )
            print("\nResume with: greatsage chat --resume SESSION_ID")
            return EXIT_OK

        if args.show:
            info = store.get_session(args.show)
            if info is None:
                print(f"greatsage chat: session not found: {args.show}", file=sys.stderr)
                return EXIT_FAILURE
            messages = store.messages(info.id)
            if args.json:
                print(
                    json.dumps(
                        {
                            "session": info.to_dict(),
                            "messages": [message.to_dict() for message in messages],
                        },
                        indent=2,
                    )
                )
                return EXIT_OK
            print(f"Session {info.id}")
            print(
                f"  started {_format_chat_time(info.started_at)} | "
                f"updated {_format_chat_time(info.updated_at)} | "
                f"{info.turns} turns"
            )
            if not messages:
                print("  (no messages)")
                return EXIT_OK
            print()
            for message in messages:
                speaker = "you" if message.role == "user" else "great sage"
                print(f"  {speaker}: {message.content}")
            return EXIT_OK

        if args.forget:
            if not store.delete_session(args.forget):
                print(f"greatsage chat: session not found: {args.forget}", file=sys.stderr)
                return EXIT_FAILURE
            print(f"Forgot chat session {args.forget}.")
            return EXIT_OK

        if args.clear_history:
            if not args.yes:
                print(
                    "greatsage chat: refusing to clear all chat history "
                    "without --yes",
                    file=sys.stderr,
                )
                return EXIT_INVALID
            removed = store.clear()
            print(f"Cleared {removed} chat session(s).")
            return EXIT_OK
    except ChatHistoryError as exc:
        print(f"greatsage chat: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    finally:
        store.close()
    return EXIT_OK


def _cmd_chat(args: argparse.Namespace) -> int:
    """Conversation loop: voice (mic -> transcribe -> generate -> speak) or text."""
    # Handle --list-devices before runtime startup
    if getattr(args, "list_devices", False):
        import sounddevice as sd
        print("Audio input devices:")
        for i, d in enumerate(sd.query_devices()):
            if d["max_input_channels"] > 0:
                default = " (default)" if i == sd.default.device[0] else ""
                print(
                    f"  [{i}] {d['name']} "
                    f"({d['max_input_channels']}ch, "
                    f"{int(d['default_samplerate'])}Hz){default}"
                )
        return EXIT_OK

    # Handle --test-mic before runtime startup
    if getattr(args, "test_mic", False):
        import sounddevice as sd

        from greatsage.chat import _native_rate, _rms

        device = getattr(args, "device", None)
        try:
            native_rate, native_ch = _native_rate(device)
        except Exception as exc:
            print(f"Mic error: {exc}")
            print("Try a different --device (see --list-devices).")
            return EXIT_FAILURE
        print(
            f"Testing mic (device={device or 'default'}, "
            f"{native_rate}Hz x{native_ch}) for 5s — SPEAK NOW.\n"
        )
        peak_seen = 0.0
        try:
            block = max(1, int(native_rate * 0.1))
            with sd.InputStream(
                samplerate=native_rate, channels=native_ch,
                dtype="int16", device=device, blocksize=block,
            ) as stream:
                for i in range(50):
                    data, _ovf = stream.read(block)
                    rms = _rms(data.tobytes())
                    peak_seen = max(peak_seen, rms)
                    bar = "#" * min(40, int(rms / 20))
                    print(f"  {i+1:2d}: rms={rms:5.0f} |{bar}")
        except Exception as exc:
            print(f"\nMic error: {exc}")
            print("Try a different --device (see --list-devices).")
            return EXIT_FAILURE
        print(f"\nPeak RMS: {peak_seen:.0f}")
        if peak_seen < 10:
            print("NO AUDIO — mic is silent. Try a different --device, or check")
            print("Windows Settings > Privacy > Microphone (allow desktop apps).")
        elif peak_seen < 100:
            print("VERY QUIET — mic works but levels are low. Speak louder/closer.")
        else:
            print("Mic OK — levels look good.")
        return EXIT_OK

    if (
        getattr(args, "history", False)
        or getattr(args, "show", None)
        or getattr(args, "forget", None)
        or getattr(args, "clear_history", False)
    ):
        return _cmd_chat_history(args)

    from greatsage.chat import ChatSession

    text_mode = getattr(args, "text", False)
    device = getattr(args, "device", None)
    provider = getattr(args, "provider", None)
    action_mode = bool(getattr(args, "act", False))
    if action_mode:
        if text_mode:
            print(
                "greatsage chat: --act is voice-only; use "
                "'greatsage agent run --interactive' for typed actions",
                file=sys.stderr,
            )
            return EXIT_INVALID
        if not getattr(args, "always_on", False):
            print(
                "greatsage chat: --act requires --always-on",
                file=sys.stderr,
            )
            return EXIT_INVALID
        if getattr(args, "resume", None) is not None:
            print(
                "greatsage chat: --act runs independent agent requests; "
                "--resume is not supported in action mode",
                file=sys.stderr,
            )
            return EXIT_INVALID

    try:
        runtime = _runtime_from_args(args)
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    except SageError as exc:
        print(f"greatsage chat: runtime startup failed: {exc}", file=sys.stderr)
        return EXIT_FAILURE

    history_store = None
    resume_id: str | None = None
    if not getattr(args, "no_history", False):
        from greatsage.chat_history import DATABASE_NAME, ChatHistoryStore

        try:
            history_store = ChatHistoryStore(runtime.config.core.data_dir / DATABASE_NAME)
            history_store.open()
            requested = getattr(args, "resume", None)
            if requested == "latest":
                latest = history_store.latest_session()
                if latest is None:
                    print("  (no stored chat sessions; starting a new one)")
                else:
                    resume_id = latest.id
            elif requested:
                resume_id = requested
        except ChatHistoryError as exc:
            print(f"  (chat history unavailable: {exc}; continuing RAM-only)")
            if history_store is not None:
                history_store.close()
            history_store = None
            resume_id = None

    voice: VoiceService | None = None
    if not text_mode:
        from greatsage.voice.limits import (
            MAX_TURNS_PER_SESSION_CEILING,
            resolve_limits,
        )

        # An interactive conversation needs more than the conservative
        # one-shot budget (25); the ceiling still bounds a runaway loop.
        voice = VoiceService(
            limits=resolve_limits(
                max_turns_per_session=MAX_TURNS_PER_SESSION_CEILING,
                # CPU-only TTS/STT on battery can exceed the 15s one-shot
                # default; a slow transcription must not kill the loop.
                listen_timeout_seconds=60.0,
            )
        )
        voice.publisher = runtime.bus.publish_nowait
        voice.start(runtime.config)
        if voice.availability != "healthy":
            print(f"greatsage chat: voice not available: {voice.detail}", file=sys.stderr)
            print("  hint: use --text for text-only mode", file=sys.stderr)
            voice.shutdown()
            voice = None
            if action_mode:
                print(
                    "greatsage chat: --act requires a working voice pipeline",
                    file=sys.stderr,
                )
                if history_store is not None:
                    history_store.close()
                asyncio.run(runtime.stop())
                return EXIT_FAILURE
            # Fall through to text mode rather than failing
            text_mode = True

    try:
        try:
            session = ChatSession(
                runtime.config, runtime.intelligence, voice=voice, text_mode=text_mode,
                device=device, provider=provider,
                always_on=bool(getattr(args, "always_on", False)),
                barge_in=bool(getattr(args, "barge_in", False)),
                history_store=history_store, resume_id=resume_id,
                agent=runtime.agent if action_mode else None,
                action_mode=action_mode,
            )
        except ChatHistoryError as exc:
            print(f"greatsage chat: {exc}", file=sys.stderr)
            return EXIT_FAILURE
        session.run()
    finally:
        if history_store is not None:
            history_store.close()
        if voice is not None:
            voice.shutdown()
        asyncio.run(runtime.stop())

    return EXIT_OK


def _harden_console() -> None:
    """Make stdout/stderr tolerate characters the console cannot encode.

    Model text routinely contains emoji, narrow no-break spaces, and arrows.
    A legacy Windows console (cp1252) raises ``UnicodeEncodeError`` on those,
    which would crash the CLI after a run has already completed. Replacing
    unrepresentable characters keeps the report readable and the exit code
    meaningful; it never changes the text that tools or memory receive.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(errors="replace")
        except (ValueError, OSError):  # detached or closed stream: leave it
            continue


def main(argv: Sequence[str] | None = None) -> int:
    _harden_console()
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "config":
        if args.config_command == "validate":
            return _cmd_config_validate(args)
        parser.error("config requires a subcommand: validate")
    if args.command == "health":
        return _cmd_health(args)
    if args.command == "doctor":
        return _cmd_doctor(args)
    if args.command == "briefing":
        return _cmd_briefing(args)
    if args.command == "chat":
        return _cmd_chat(args)
    if args.command == "code":
        return _cmd_code(args)
    if args.command == "serve":
        return _cmd_serve(args)
    if args.command == "audit":
        if args.audit_command == "tail":
            return _cmd_audit_tail(args)
        if args.audit_command == "search":
            return _cmd_audit_search(args)
        parser.error("audit requires a subcommand: tail, search")
    if args.command == "ai":
        if args.ai_command == "health":
            return _cmd_ai_health(args)
        if args.ai_command == "providers":
            return _cmd_ai_providers(args)
        if args.ai_command == "benchmark":
            return _cmd_ai_benchmark(args)
        parser.error("ai requires a subcommand: health, providers, benchmark")
    if args.command == "memory":
        if args.memory_command == "health":
            return _cmd_memory_health(args)
        if args.memory_command == "add":
            return _cmd_memory_add(args)
        if args.memory_command == "list":
            return _cmd_memory_list(args)
        if args.memory_command == "get":
            return _cmd_memory_get(args)
        if args.memory_command == "delete":
            return _cmd_memory_delete(args)
        if args.memory_command == "stats":
            return _cmd_memory_stats(args)
        if args.memory_command == "search":
            return _cmd_memory_search(args)
        if args.memory_command == "digest":
            return _cmd_memory_digest(args)
        if args.memory_command == "reindex":
            return _cmd_memory_reindex(args)
        if args.memory_command == "ingest":
            return _cmd_memory_ingest(args)
        parser.error(
            "memory requires a subcommand: health, add, list, get, delete, stats, "
            "search, digest, reindex, ingest"
        )
    if args.command == "tools":
        if args.tools_command == "list":
            return _cmd_tools_list(args)
        if args.tools_command == "info":
            return _cmd_tools_info(args)
        if args.tools_command == "health":
            return _cmd_tools_health(args)
        if args.tools_command == "execute":
            return _cmd_tools_execute(args)
        parser.error("tools requires a subcommand: list, info, health, execute")
    if args.command == "mcp":
        if args.mcp_command == "serve":
            return _cmd_mcp_serve(args)
        if args.mcp_command == "tools":
            return _cmd_mcp_tools(args)
        parser.error("mcp requires a subcommand: serve, tools")
    if args.command == "agent":
        if args.agent_command == "health":
            return _cmd_agent_health(args)
        if args.agent_command == "run":
            return _cmd_agent_run(args)
        if args.agent_command == "history":
            return _cmd_agent_history(args)
        parser.error("agent requires a subcommand: health, run, history")
    if args.command == "traces":
        if args.traces_command == "summary":
            return _cmd_traces_summary(args)
        if args.traces_command == "suggest":
            return _cmd_traces_suggest(args)
        parser.error("traces requires a subcommand: summary, suggest")
    if args.command == "delegation":
        if args.delegation_command == "health":
            return _cmd_delegation_health(args)
        if args.delegation_command == "list":
            return _cmd_delegation_list(args)
        if args.delegation_command == "get":
            return _cmd_delegation_get(args)
        if args.delegation_command == "cancel":
            return _cmd_delegation_cancel(args)
        parser.error("delegation requires a subcommand: health, list, get, cancel")
    if args.command == "workspace":
        if args.workspace_command == "scan":
            return _cmd_workspace_scan(args)
        if args.workspace_command == "info":
            return _cmd_workspace_info(args)
        if args.workspace_command == "health":
            return _cmd_workspace_health(args)
        parser.error("workspace requires a subcommand: scan, info, health")
    if args.command == "task":
        if args.task_command == "run":
            return _cmd_task_run(args)
        if args.task_command == "resume":
            return _cmd_task_resume(args)
        if args.task_command == "list":
            return _cmd_task_list(args)
        if args.task_command == "get":
            return _cmd_task_get(args)
        if args.task_command == "cancel":
            return _cmd_task_cancel(args)
        if args.task_command == "health":
            return _cmd_task_health(args)
        parser.error("task requires a subcommand: run, resume, list, get, cancel, health")
    if args.command == "planning":
        if args.planning_command == "create":
            return _cmd_planning_create(args)
        if args.planning_command == "get":
            return _cmd_planning_get(args)
        if args.planning_command == "list":
            return _cmd_planning_list(args)
        if args.planning_command == "verify":
            return _cmd_planning_verify(args)
        if args.planning_command == "approve":
            return _cmd_planning_approve(args)
        if args.planning_command == "health":
            return _cmd_planning_health(args)
        parser.error("planning requires a subcommand: create, get, list, verify, approve, health")
    if args.command == "schedule":
        if args.schedule_command == "add":
            return _cmd_schedule_add(args)
        if args.schedule_command == "list":
            return _cmd_schedule_list(args)
        if args.schedule_command == "remove":
            return _cmd_schedule_remove(args)
        if args.schedule_command == "tick":
            return _cmd_schedule_tick(args)
        if args.schedule_command == "health":
            return _cmd_schedule_health(args)
        parser.error("schedule requires a subcommand: add, list, remove, tick, health")
    if args.command == "skills":
        if args.skills_command == "create":
            return _cmd_skills_create(args)
        if args.skills_command == "list":
            return _cmd_skills_list(args)
        if args.skills_command == "get":
            return _cmd_skills_get(args)
        if args.skills_command == "remove":
            return _cmd_skills_remove(args)
        if args.skills_command == "run":
            return _cmd_skills_run(args)
        if args.skills_command == "health":
            return _cmd_skills_health(args)
        if args.skills_command == "propose":
            return _cmd_skills_propose(args)
        if args.skills_command == "evaluate":
            return _cmd_skills_evaluate(args)
        if args.skills_command == "evaluations":
            return _cmd_skills_evaluations(args)
        if args.skills_command == "versions":
            return _cmd_skills_versions(args)
        if args.skills_command == "update":
            return _cmd_skills_update(args)
        if args.skills_command == "rollback":
            return _cmd_skills_rollback(args)
        parser.error(
            "skills requires a subcommand: create, list, get, remove, run, health, "
            "propose, evaluate, evaluations, versions, update, rollback"
        )
    if args.command == "telegram":
        if args.telegram_command == "health":
            return _cmd_telegram_health(args)
        if args.telegram_command == "listen":
            return _cmd_telegram_listen(args)
        parser.error("telegram requires a subcommand: health, listen")
    if args.command == "hud":
        return _cmd_hud(args, compact=False)
    if args.command == "status":
        return _cmd_hud(args, compact=True)
    if args.command == "dashboard":
        return _cmd_hud(args, compact=False)
    if args.command == "vision":
        if args.vision_command == "health":
            return _cmd_vision_health(args)
        if args.vision_command == "capture":
            return _cmd_vision_capture(args)
        if args.vision_command == "describe":
            return _cmd_vision_describe(args)
        parser.error("vision requires a subcommand: health, capture, describe")
    if args.command == "voice":
        if args.voice_command == "health":
            return _cmd_voice_health(args)
        if args.voice_command == "warmup":
            return _cmd_voice_warmup(args)
        if args.voice_command == "listen":
            return _cmd_voice_listen(args)
        if args.voice_command == "speak":
            return _cmd_voice_speak(args)
        if args.voice_command == "shortcut":
            return _cmd_voice_shortcut(args)
        parser.error(
            "voice requires a subcommand: health, warmup, listen, speak, shortcut"
        )

    parser.print_help()
    return EXIT_OK
