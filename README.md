# Great Sage

**Wise One — state your query.**

A modular, local-first, zero-cost personal AI operating system for Windows 11.
The name keeps the Great Sage (Just A Rather Very Intelligent System) lore;
the architecture is infrastructure-first and provider-independent.

Great Sage is **not** a chatbot. It is an infrastructure-first platform that
will eventually converse naturally (voice + text), remember, plan, run tools,
control the computer safely, delegate coding work to OpenCode, monitor
long-running objectives, and recover from failures.

| | |
|---|---|
| Platform | Windows 11 |
| Cost | ₹0 / $0 — no paid APIs, no paid hosting, no paid cloud |
| Local engine | Python 3.11+ (repository root) |
| Web Observatory | Node.js 20+ (`web/`) |
| Status | **Phases 1–10 implemented** — Python engine and Web Observatory integrated |

> **Repository layout:** the full tested
> Python computer-control engine lives at the repository root, and the
> Node.js Observatory web UI lives in `web/`. Python remains the sole
> authority for security policy (`ALLOW`/`ASK`/`DENY`), approvals, SQLite
> persistence, audit logs, and real tool execution. See
> [`docs/PYTHON_WEB_INTEGRATION.md`](docs/PYTHON_WEB_INTEGRATION.md).

---

## Current Status (December 2026)

Phases 1–10 are implemented. The current focus is the trust layer and the
human control surface around it:

- Append-only, redacted audit log; CLI tool/agent events are no longer dropped.
- Interactive approvals: `greatsage agent run --interactive` pauses on every
  `ASK` call and accepts a human decision only for the pending request.
- Plan gate: `task run` requires a `READY` plan; `--approve` installs a
  task-scoped approval provider rather than a global auto-approval switch.
- Provider health recovers to `READY` after a successful probe.
- Failed task steps are retried on explicit resume.
- Local control plane: `greatsage serve` exposes a loopback-only dashboard
  with an Overview landing page (health, current run, approvals, memory,
  workspace, delegation, plans, tasks), a tool-free Chat view with local
  multi-turn history in `sage-chat.db`, a bounded live agent timeline,
  grouped approval cards, run-history search/state filters, pending approvals,
  bounded agent runs, explicit approved READY plan/task runs, and persisted
  recent-run metadata through the same pipeline.
- Interactive coding terminal: `greatsage code` is a local Observatory-themed
  terminal built as a native full-screen Textual app that delegates each
  prompt to OpenCode through the controlled delegation layer, shows modal
  one-shot permission gates, supports `/status`, `/model`, `/provider`,
  `/workspace`, `/sessions`, `/resume`, and `/diff`, and keeps bounded
  session history in local `sage-code.db`. It is a presentation front end:
  every approval still crosses the standard security pipeline, with no
  standing approval and `critical` denied.
- Local MCP bridge: `greatsage mcp serve --stdio` exposes only
  `mcp.allowed_tools` (read-only by default) through the normal
  `ToolService` policy/approval/audit pipeline; normal `greatsage chat`
  remains tool-free.
- Optional NVIDIA NIM provider (`ai.providers.nim`): OpenAI-compatible chat
  completions with native tool calls, key from the environment, disabled by
  default; measured at ~1–4 s per agent run with the default
  `nvidia/nemotron-3.5-lightning-30b-a3b`.
- Natural hands-free voice: Kokoro-82M `af_heart` TTS (GPU-accelerated,
  CPU fallback) + faster-whisper STT, a wake-gated loop
  (`greatsage chat --always-on`) with sentence-by-sentence streaming speech,
  optional barge-in for headphones, "Yes?" wake acknowledgment, and a Desktop
  shortcut (`greatsage voice shortcut`).
- Scoped desktop control: `browser.open`/`browser.search` launch validated
  public URLs in Chrome; `gui.click`/`gui.type` can require a foreground
  window title; `agent run --control-window TITLE` grants a time- and
  action-limited control session for one window only.
- Hands-free actions: `greatsage chat --always-on --act` routes spoken
  requests through the bounded agent; every ASK-level tool pauses for an
  explicit spoken "yes" or "no" after announcing the action and its redacted
  arguments. `greatsage voice shortcut --act` puts it on the Desktop as
  "Great Sage Actions". Default chat stays tool-free.
- Perception breadth: multi-monitor and larger bounded captures
  (`monitor` = primary/all/N, up to 1600x1000), local Windows OCR via
  `vision.ocr` (stored frame, SAFE) and `vision.read` (one ASK-gated
  capture+OCR), with secret-redacted text and screen-offset centers.
- Memory and learning: coverage-gated recall, explicit document ingestion
  (`greatsage memory ingest PATH`), run-history token/tool metadata
  (`greatsage traces summary|suggest`, advisory only), compiled skills, and
  standing-watch schedules with no standing approval.
- Setup: `scripts/install-windows.ps1` / `.cmd` local installer (venv,
  editable install, config bootstrap, Desktop launchers) and read-only
  `greatsage doctor` diagnostics.
- Full suite: **2,144 tests collected** (full suite green); `ruff` and
  `mypy` clean (186 source files). `textual>=8.0` is the declared dependency
  for the full-screen code-terminal app (see `docs/DEPENDENCY_POLICY.md` §5).

## Node.js Observatory (`web/`)

The browser Observatory is a separate presentation app under `web/`:

- **Live mode:** set `GREATSAGE_PYTHON_URL=http://127.0.0.1:8765` while
  `greatsage serve` is running. State, tools, agent runs, approvals, plans,
  tasks, memory, activity, and services are forwarded to the Python loopback
  control plane, which remains the sole authority. If Python is unreachable
  the Observatory fails closed with `503`.
- **Preview/demo mode:** when `GREATSAGE_PYTHON_URL` is unset, the browser
  runs in-memory preview state with `executeSimulatedTool()` stubs and is
  clearly marked `PREVIEW · simulated`. It is useful for UI work, but it is
  **not** the security engine.
- **Tool catalog:** `web/data/tools.json` is synced from the real Python
  registry (`npm run sync:tools`) — 31 tools with matching ids, risk levels,
  and schemas (`safe: 11, low: 5, medium: 11, high: 4`).
- **Providers & UI:** multi-provider registry, streaming chat, attachments,
  document-ingestion previews, memory recall previews, and vision helpers.
  No cloud database or external web SDK is loaded.
- **Run:** `cd web`, `npm install --no-package-lock`, `npm start` (default
  `http://localhost:3000`).
- **Tests:** `cd web`, `npm test` — **41/41 passing**; `npm run build`
  syntax-checks the server, libraries, and browser bundle. See
  [`docs/PYTHON_WEB_INTEGRATION.md`](docs/PYTHON_WEB_INTEGRATION.md).

## Phase 4 — Tool System

Phases 1–3 delivered the core runtime, the intelligence layer, and the memory
foundation; Phase 4 adds the permissioned tool system on top of all three:

- **One security pipeline, no bypass**: AI → `ToolRequest` → registry →
  security policy (ALLOW/ASK/DENY) → approval → execution → audit events.
  The CLI `tools execute` command drives the identical code path.
- **Typed tool registry**: 31 built-in tools (`filesystem.list|stat|read|search|
  mkdir|write`, `process.list|info`, `system.info`, `shell.execute`,
  `network.fetch|search|webfetch|research`, `analysis.forecast`,
  `browser.open|search`, `homeassistant.states|call`,
  `gui.screenshot|click|type`,
  `voice.listen|speak|wake`,
  `vision.capture|describe|locate|compare|ocr|read`) with declared risk
  levels and JSON-schema validation; duplicate ids and invalid schemas are
  rejected at registration
- **Risk levels + modes**: `safe`/`low`/`medium`/`high`/`critical` with a
  per-mode decision matrix (`normal`/`lockdown`/`personal`/`development`);
  `personal` is the daily preset (medium writes/research auto-allowed,
  screen/sensor captures still ask); `critical`
  tools are denied in every mode; `lockdown` allows only `safe`; policy `ASK`
  without an approval provider is denied (fail-closed)
- **Policy hooks that only tighten**: path security (allowed/denied roots,
  protected files like `memory.db`/`.env`, secret-stemmed names), shell
  command classifier (`safe`/`restricted`/`dangerous`/`forbidden`, case- and
  `.exe`-insensitive), and sensitive-argument detection (credentials denied)
- **Execution bounds**: no `shell=True` anywhere; every run has a timeout,
  bounded output (truncation marker), a scrubbed environment (Great Sage secrets
  never reach tools), and an explicit working directory
- **Intentional absences**: no `filesystem.delete` and no `process.terminate`
  tool; `network`/`browser`/`gui` tools shipped as ask-gated roadmap additions
- **Audit events**: every attempt (including denials) published with
  `request_id`/`tool_id`/`risk_level`/`session_id`/`task_id`; sensitive
  argument values are never included
- **Failure isolation**: a broken tool configuration degrades the subsystem
  to `unavailable` while the rest of the runtime keeps working
- **CLI**: `greatsage tools list|info|health|execute [--json] [--approve]`
- **Minimal dependencies**: Phase 4 core is stdlib-only + PyYAML; roadmap
  voice/chat adds justified local-only deps (faster-whisper, kokoro-onnx,
  piper-tts legacy, sounddevice, numpy — see `docs/DEPENDENCY_POLICY.md` §5)

## Phase 5A — Agent Loop

Phase 5A adds the bounded, auditable AI↔tool loop on top of all four layers:

- **Bounded AI↔tool loop**: the agent proposes one structured tool call per
  step → the tool security pipeline executes it → the result feeds the next
  step; provider-neutral models throughout (never OpenCode-specific)
- **No bypass**: the loop drives `ToolService.execute` only — the same
  policy/approval/audit pipeline as `greatsage tools execute`
  (**AI ≠ authority; Tool Security = authority; Agent Orchestrator =
  control flow**)
- **Validated state machine**: `pending → running ⇄ executing_tool ⇄
  waiting_for_approval`; exactly one terminal state per run — `completed` /
  `failed` / `cancelled` / `timed_out` / `limit_reached` (see
  `docs/AGENTS.md`)
- **Hard limits with ceilings**: step count, tool-call count, wall clock,
  per-tool repeat count, cumulative output bytes, and loop detection
  (exact-match signatures); the smaller applicable limit always wins
- **Approval is a real gate**: `ASK`-level calls pause the run in
  `WAITING_FOR_APPROVAL` until a human decides; denials are fed back to the
  LLM as failed tool results — never auto-approved
- **Cooperative cancellation** at every checkpoint + wall-clock timeout +
  `AGENT_*` audit events (no prompts, no secrets; Phase 4 `TOOL_*` events
  keep flowing)
- **CLI**: `greatsage agent health|run|history [--json]`; exit 0/1/2
- **Tests**: full agent unit suite (incl. a threaded approval-deadlock
  regression), offline CLI integration suite, scripted mock-provider
  tool-call tests; ruff + mypy clean

**Shipped since**: autonomy task-graph + verification gate (Phase 7),
security hardening — secret redaction + policy tightening (Phase 9) —
voice pipeline with real local engines (Whisper/Kokoro, mock fallback), no model downloads (Phase 6), vision
with real Windows GDI capture and local VLM grounding (stub fallbacks) (Phase 8), read-only HUD status/dashboard
(Phase 10), and OpenCode delegation (Phase 5B). Semantic-memory ingestion is
available as an explicit operator action (`greatsage memory ingest PATH`).

## Phase 5B — Delegation

Phase 5B adds controlled OpenCode delegation under full Great Sage authority:

- **Great Sage is authority, OpenCode is executor**: `USER → Great Sage → AgentOrchestrator → DelegationManager → Great Sage SecurityPolicy → OpenCode Provider → OpenCode Server (v2 API) → poll sweeps (messages + permissions) → Great Sage events`. OpenCode never bypasses the security layer.
- **Provider-neutral delegation**: `DelegationManager` talks only to a `DelegationProvider` protocol (`Capability.DELEGATION`); OpenCode-specific wire formats stay in `greatsage/intelligence/opencode.py`.
- **Secure permission routing**: every executor permission (`read`/`edit`/`write`/`bash`/`webfetch`/`websearch`/`task`/`skill`…) is mapped to a Great Sage `ToolCategory`/`ToolRisk`; unknown actions default to `HIGH`/`SYSTEM` and are `ASK`-gated; `ALLOW` auto-approves only `SAFE`/`LOW` inside allowed roots, `DENY` blocks `CRITICAL`/forbidden commands and protected paths.
- **Hard-bounded execution**: `max_wall_time_seconds` (1800s default, 7200s ceiling), `max_output_bytes` (4 MiB/32 MiB), `max_permission_requests` (50/200), `max_session_count` (3/10), `max_delegation_depth` (1 — no recursion), `RECONNECT_LIMIT` (3), poll interval 2s — validated at config load and re-validated per run.
- **Full lifecycle**: `DelegationState` (`created → starting → running ⇄ waiting_for_permission → completing → completed/failed/cancelled/timed_out`), bounded poll sweeps (deduped, heartbeat while quiet, malformed-event tolerance), timeout/cancellation/diff retrieval, session cleanup, and `DELEGATION_*` + `TOOL_*` audit events (no prompts, no secrets).
- **CLI**: `greatsage delegation health|list|get <task_id>|cancel <task_id> [--json]` (same auth path as
`greatsage agent`/`tools`).
- **Tests**: 1,173 collected passing (October 2026; incl. delegation + OpenCode
  provider suites), `ruff`/`mypy` clean.

## Interactive Code Terminal (`greatsage code`)

The code terminal is a local coding front door over the Phase 5B delegation
layer, designed for daily use in a real project folder:

- **Delegated work, not a new authority**: each prompt becomes a
  `DelegationRequest` → `DelegationManager` → `SecurityPolicy` → OpenCode
  executor. The terminal never executes a tool or reaches the executor
  directly.
- **Native Observatory app**: a full-screen Textual terminal app with a slim
  top bar (workspace, provider status chip, session), a centered welcome
  screen with gradient block wordmark and clickable example prompts, a
  scrollable selectable transcript of raised user panels and Markdown
  assistant replies, bordered info panels, progress lines, an animated
  working spinner, a filled composer with inline provider/model metadata and
  a key-hint footer, a `Ctrl+P` command palette with `Code:` shortcuts, and
  slash commands (`/help`, `/status`, `/new`, `/sessions`, `/resume`,
  `/provider`, `/model`, `/workspace`, `/diff`, `/quit`). Textual restores
  the terminal on exit and the farewell prints afterward; non-TTY output,
  `TERM=dumb`, `--no-color`, `NO_COLOR`, `--plain`, or a missing Textual
  import fall back to the full-featured line-oriented Observatory mode (with
  a stderr warning when the dependency is unavailable). `Ctrl+C` copies
  selected transcript or prompt text (with a brief notice) when something is
  selected; otherwise it cancels a running delegation, or quits when idle.
- **Inline approvals**: `ASK`-level executor permissions open a modal
  `PERMISSION GATE` card (tool, bounded/redacted executor `request` summary,
  risk, policy reason, redacted argument preview, one-shot warning) with focus
  defaulting to Reject; only an explicit `y`, `yes`, or Approve once approves
  that one request. Enter on the default button, `n`, Esc, EOF, timeout,
  Ctrl+C, and every other answer deny; no grant is remembered; `critical` stays
  denied.
- **Own sage/gold identity**: OpenCode's TUI is a Bun/SolidJS app, so it is
  not embedded; Great Sage uses Textual for native widgets/Markdown/modals
  while keeping its own sage/gold styling and general layout conventions
  (filled surfaces, accent bar, composer metadata).
- **Workspace fidelity**: the approved workspace is forwarded to OpenCode as
  the session's `location.directory`, so the executor works in the project
  folder you launched from, not the server's launch directory.
- **Local saved sessions**: bounded transcripts and metadata in
  `core.data_dir/sage-code.db` (schema v1, secret-redacted titles, RAM-only
  fallback on corruption). It is not memory and is never read by the agent
  loop.
- **Model/provider selection**: `--model provider/model#variant` and
  `/model` select the executor session model; `--provider`/`/provider` choose
  a registered delegation provider. Neither changes permissions.
- **CLI**: `greatsage code [--workspace PATH] [--provider NAME]
  [--model SELECTOR] [--resume SESSION_ID] [--no-color] [--plain]
  [--config PATH]`.
  Requires `delegation.enabled: true`, a registered delegation provider, and
  a running `opencode serve`; the terminal explains what is missing instead
  of silently failing.
- **Tests**: unit suites for validation, theme, Textual pilot/widget flows
  (home, prompt/Markdown, approvals, cancellation, palette), session store,
  interaction approvals/cancellation through structured hooks, terminal slash
  commands, and CLI integration/fallback; all offline (scripted providers,
  temp SQLite, no real executor, no TTY capture).

## Development Phases

| Phase | Goal | Status |
|---|---|---|
| 0 | Architecture & foundation | **Done** |
| 1 | Core runtime (lifecycle, config, events, CLI) | **Done** |
| 2 | Intelligence (AIProvider abstraction, model router) | **Done** |
| 3 | Memory (SQLite, provenance) | **Done** |
| 4 | Tools (files, terminal, processes, system) | **Done** |
| 5A | Agent loop (bounded AI↔tool, limits, approval, cancellation) | **Done** |
| 5B | Controlled OpenCode delegation (DelegationManager, secure permission routing, bounded polling) | **Done** |
| 5 | OpenCode integration | **Done** (delivered via 5B delegation layer) |
| 6 | Workspace/planning/task foundation + voice pipeline (wake word, STT, TTS) | **Done** |
| 7 | Autonomy (planner, task graph, verification) | **Done** |
| 8 | Vision (bounded capture, local VLM grounding, permissioned tools) | **Done** |
| 9 | Security hardening | **Done** |
| 10 | HUD interface (local-first status/dashboard) | **Done** |

## Repository Layout

```text
great-sage/          → repository root
├── docs/            → architecture & engineering documents (read first)
├── config/          → example configuration
├── scripts/         → local Windows installer + launchers
├── greatsage/       → Python package; one module per subsystem
│   ├── core/            → lifecycle, registry, health, runtime
│   ├── configuration/   → typed config loader + validator
│   ├── events/          → event bus + catalog
│   ├── observability/   → structured logging + audit log
│   ├── intelligence/    → providers (local/opencode/nim), models, router (Phase 2)
│   ├── memory/          → memory models, SQLite persistence, retrieval, embeddings (Phase 3)
│   ├── tools/           → tool registry, security policy, built-in tools (Phase 4)
│   ├── agent/           → bounded tool loop, limits, approval, traces (Phase 5A)
│   ├── delegation/      → controlled OpenCode delegation, limits, manager (Phase 5B)
│   ├── workspace/       → workspace discovery, scanner, persistence (Phase 6)
│   ├── planning/        → deterministic plan decomposition, graph + verify (Phase 6/7)
│   ├── task/            → bounded multi-step execution over the tool pipeline (Phase 6)
│   ├── chat.py          → conversational loop + local chat history (sage-chat.db)
│   ├── voice/           → wake word, STT, TTS local-first pipeline (Phase 6)
│   ├── vision/          → bounded capture, grounding, OCR, permissioned tools (Phase 8)
│   ├── skills/          → compiled procedures, evaluation, versioned rollback
│   ├── scheduler/       → bounded recurring jobs (briefing/tool/skill/agent)
│   ├── telegram/        → allowlisted remote chat bridge
│   ├── mcp/             → local stdio MCP transport over ToolService
│   ├── interface/       → CLI wiring, HUD status/dashboard, doctor diagnostics
│   ├── control/         → loopback control plane + approval dashboard
│   ├── code/            → interactive coding terminal (Textual app + delegation + modal approvals)
│   └── ...              → storage, autonomy graph/verify, redaction
├── tests/           → test suite (per-module subdirectories)
├── nightly.py       → 30-day stability gate (logs to core.data_dir)
├── .env.example     → secret template (real secrets never committed)
└── pyproject.toml   → project metadata; runtime deps tracked in docs/DEPENDENCY_POLICY.md §5
```

## Quick Start

> State your query. Great Sage acknowledges.

```powershell
# one-command local setup (Python 3.11+): creates/reuses .venv, installs the
# editable package, bootstraps config/sage.yaml if missing, installs the
# Desktop voice launchers, and runs read-only diagnostics
powershell -ExecutionPolicy Bypass -File scripts\install-windows.ps1
# add -GpuVoice for CUDA speech, -Dev for test tools, -DryRun to preview;
# or double-click scripts\install-windows.cmd

# manual equivalent: create the virtual environment and install
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"

# validate the configuration and diagnose the installation (read-only)
.\.venv\Scripts\greatsage.exe config validate
.\.venv\Scripts\greatsage.exe config validate --config config\sage.example.yaml
.\.venv\Scripts\greatsage.exe doctor
.\.venv\Scripts\greatsage.exe doctor --probe   # also probes local Ollama

# boot the runtime and report component health
.\.venv\Scripts\greatsage.exe health

# inspect the AI provider layer (works with Ollama running or absent)
.\.venv\Scripts\greatsage.exe ai health
.\.venv\Scripts\greatsage.exe ai providers
.\.venv\Scripts\greatsage.exe ai benchmark

# inspect the memory subsystem (persistent SQLite; database created on first use)
.\.venv\Scripts\greatsage.exe memory health
.\.venv\Scripts\greatsage.exe memory stats
.\.venv\Scripts\greatsage.exe memory add --text "preferred coffee is espresso" --confidence 0.9
.\.venv\Scripts\greatsage.exe memory search "api key" --content
.\.venv\Scripts\greatsage.exe memory list --type long_term
.\.venv\Scripts\greatsage.exe memory digest --days 7
.\.venv\Scripts\greatsage.exe memory get mem_<id> --content
.\.venv\Scripts\greatsage.exe memory delete mem_<id>   # auditable soft delete

# daily brief: health + recent episodes + open tasks/plans + delegation
.\.venv\Scripts\greatsage.exe briefing
.\.venv\Scripts\greatsage.exe briefing --days 7 --content

# inspect and drive the secure tool system (files/processes/shell/system)
.\.venv\Scripts\greatsage.exe tools list
.\.venv\Scripts\greatsage.exe tools info filesystem.write
.\.venv\Scripts\greatsage.exe tools health
.\.venv\Scripts\greatsage.exe tools execute system.info
.\.venv\Scripts\greatsage.exe tools execute shell.execute --approve \
    'command=["python", "--version"]'
# medium/high-risk tools need --approve; dangerous commands and paths
# outside allowed roots are denied by policy either way

# inspect and drive the bounded agent loop (needs a tool-calling provider;
# the configured local model works when Ollama reports the `tools`
# capability for it, e.g. llama3.1:8b)
.\.venv\Scripts\greatsage.exe agent health
.\.venv\Scripts\greatsage.exe agent run --prompt "summarize this repo"
.\.venv\Scripts\greatsage.exe agent run --prompt "check the system" --json
# runs are always bounded: step/tool-call/wall-clock limits with ceilings
.\.venv\Scripts\greatsage.exe agent history --limit 10
# persisted metadata only: no prompts or model output

# conversation (voice or text); transcripts stay local and resume later
.\.venv\Scripts\greatsage.exe chat --text
.\.venv\Scripts\greatsage.exe chat --resume          # most recent session
.\.venv\Scripts\greatsage.exe chat --resume chat_<id>
.\.venv\Scripts\greatsage.exe chat --history
.\.venv\Scripts\greatsage.exe chat --show chat_<id>
.\.venv\Scripts\greatsage.exe chat --no-history      # RAM-only run
.\.venv\Scripts\greatsage.exe chat --forget chat_<id>
.\.venv\Scripts\greatsage.exe chat --clear-history --yes
# history lives in core.data_dir/sage-chat.db, is never read by memory,
# and is written only by the chat command or the dashboard Chat view

# local control plane: approvals + bounded agent runs + approved READY plans
.\.venv\Scripts\greatsage.exe serve --port 8765
# open http://127.0.0.1:8765/; prompt approvals still gate ASK-level tools
# tour and safety boundaries: docs/DASHBOARD.md

# or run it detached, then inspect/stop it later
.\.venv\Scripts\greatsage.exe serve --background --port 8765
.\.venv\Scripts\greatsage.exe serve status
.\.venv\Scripts\greatsage.exe serve stop

# read-only audit inspection (append-only log stays untouched)
.\.venv\Scripts\greatsage.exe audit tail --lines 20
.\.venv\Scripts\greatsage.exe audit search "ToolDenied" --limit 20

# inspect and drive controlled delegation (needs OpenCode server at 127.0.0.1:4096)
.\.venv\Scripts\greatsage.exe delegation health
.\.venv\Scripts\greatsage.exe delegation list
.\.venv\Scripts\greatsage.exe delegation get <task_id>
.\.venv\Scripts\greatsage.exe delegation cancel <task_id>
# delegation is provider-neutral, bounded, and always via Great Sage SecurityPolicy

# recurring local jobs (no daemon — tick directly or from Task Scheduler)
.\.venv\Scripts\greatsage.exe schedule add --name morning --kind briefing --every 86400
.\.venv\Scripts\greatsage.exe schedule tick

# remote chat from your phone (needs TELEGRAM_BOT_TOKEN + allowlisted chat)
.\.venv\Scripts\greatsage.exe telegram health
.\.venv\Scripts\greatsage.exe telegram listen --once

# run the test suite, linter, and type checker
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check greatsage tests
.\.venv\Scripts\python.exe -m mypy greatsage
```

Exit codes: `0` success, `1` general failure (e.g. a provider unhealthy, a
memory not found, or an agent run that did not complete), `2` invalid
configuration/input.

The `ai` commands probe configured providers (`ai.providers.*`); Ollama
absent or not running is fine — the provider reports `unavailable` and the
CLI still exits cleanly (exit `1` from `ai health`). No models are ever
downloaded by Great Sage. The `memory` commands need no AI services at all:
they read/write the local SQLite database configured under `memory.*`.
Memory content is shown only with `--content`; every command supports
`--json`.

## Reading Order

1. `docs/ARCHITECTURE.md` — how Great Sage is built
2. `docs/DEVELOPMENT_RULES.md` — hard engineering rules for contributors/agents
3. `docs/INTERFACES.md` — core interfaces (AIProvider, memory, events, tasks, agent)
4. `docs/CONFIGURATION.md` — how configuration works
5. `docs/MEMORY.md` — memory schema, lifecycle, retrieval, privacy
6. `docs/SECURITY_MODEL.md` — permissions and risk levels
7. `docs/TOOLS.md` — the Phase 4 tool system (pipeline, policy, CLI)
8. `docs/AGENTS.md` — the Phase 5A bounded agent loop (rules, state machine, limits)
9. `docs/OPENCODE_INTEGRATION.md` — how OpenCode is integrated
10. `docs/TESTING.md` — testing strategy
11. `docs/DEPENDENCY_POLICY.md` — dependency rules

## Non-Goals (now)

- Decorative interfaces and animations (HUD ships read-only status/dashboard only — Phase 10)
- Cloud/paid voice, vision, or model services (all pipelines are local-first, zero-cost)
- Unattended multi-agent orchestration (autonomy primitives — planner, task
  graph, verification — stay user-initiated and bounded single-run)
- Unbounded autonomy (delegation is bounded: depth 1, 30 min wall-clock, 4 MiB output, 50 permissions, 3 sessions)
- Any paid service integration