# Testing Strategy

## 1. Principles

- Every module requires tests; new code without tests is not merged.
- Dangerous computer-control operations require **explicit safety tests**
  (deny paths, scope checks, audit entries, timeouts).
- Tests must run locally, offline, without paid services. External services
  are mocked at their boundary (provider adapter interfaces).
- Tests must not require administrator privileges or touch real user data.

## 2. Test Layers (directories under `tests/`)

| Layer | Directory | Covers | Real services? |
|---|---|---|---|
| Unit | `tests/unit/<module>/` | logic of each subsystem in isolation (22 module dirs: core, configuration, events, observability, intelligence, memory, tools, agent, delegation, workspace, planning, task, scheduler, skills, voice, vision, telegram, interface, control, chat, storage, mcp) | No |
| Integration | `tests/integration/` | end-to-end CLI paths (`test_cli*.py` per subsystem) over temp SQLite + fake HTTP servers | Local temp files only |

Provider adapters (Ollama, OpenCode v2) are tested inside
`tests/unit/intelligence/` against an in-process `FakeHttpServer`
(`tests/unit/intelligence/conftest.py`) — no network, no real servers.
Security-policy coverage lives in `tests/unit/tools/` (policy matrix,
pathsecurity, shell classifier, redaction, hardening).

## 3. Required Coverage for Every New Module

- happy path
- validation failures (invalid args/schema)
- timeout behavior
- cancellation
- error propagation (typed exceptions, no swallowed failures)
- permission paths: allow / ask / deny, scope mismatch, expired grant
- audit logging present on every risky action

## 4. Safety Test Examples (security layer)

- `HIGH_WRITE` delete outside trusted root → DENY + audit entry, file intact
- grant TTL expiry → expired grant refused
- agent retry of a denied action → blocked, second audit entry
- terminate tool on timeout → child process killed, no zombie processes
- config with invalid schema → refuses startup

## 5. Verification Commands

```text
pytest                     # full suite (dev extra)
pytest tests/unit/intelligence   # provider suites (fake HTTP servers)
pytest tests/integration          # CLI end-to-end paths
pytest --cov=greatsage --cov-report=term-missing
ruff check greatsage tests # linter
mypy greatsage             # type checker (dev extra)
```

Target: ≥80% coverage on `greatsage/` modules; 100% on the
`greatsage/tools/policy.py` decision paths (allow / ask / deny matrix).

## 6. Phase 1 baseline

- 95 tests across `tests/unit/configuration|events|core|observability` and
  `tests/integration/test_cli.py`; coverage 93% (`greatsage/`).
- Key behaviors proven by tests: config precedence + env override + provider
  repair-by-defaults; strict validation output; event ordering, filtering and
  subscriber-failure isolation; topological registry start/stop with rollback;
  lifecycle transitions incl. startup-failure cleanup; idempotent shutdown;
  health aggregation; secret redaction and correlation-ID inheritance in JSON
  logs; CLI help/version/validate/health and exit codes 0/1/2.

## 6a. Phase 2 baseline (intelligence layer)

- 199 tests total (95 → 199). New suites under `tests/unit/intelligence/`:
  models (validation + serialization), provider registry (register/get/
  health/all-states), mock provider (deterministic output, streaming,
  configurable failure/latency), router (10 scenarios, 100% coverage —
  explicit selection never falls back, capability/availability/model filters,
  coding→CODE_EXECUTION preference, local-only preference), Ollama + OpenCode
  adapters against an in-process fake HTTP server (`conftest.py` →
  `ThreadingHTTPServer` with scripted routes), Ollama tool-argument
  normalization (schema-shaped payloads, `parameters` wrappers,
  schema-declared boolean strings, and schema-declared integer/number
  strings — non-numeric text stays a string so validation rejects it),
  benchmark, and the IntelligenceService
  facade (events, failure isolation, health registration).
  CLI integration tests added: `ai health|providers|benchmark` incl. `--json`
  and exit codes (0 healthy, 1 any-unhealthy, 2 config error).
- **No real services in tests**: fake servers only; no internet, no API keys,
  no model downloads. Mock provider is born READY so unit tests never touch
  the network.
- Provider failure isolation is a concrete test: both adapters pointed at a
  dead endpoint produce UNAVAILABLE health and the service/CLI survive.

## 6b. Phase 3 baseline (memory layer)

- 314 tests total (199 → 314). New suites:

| Directory | Covers |
|---|---|
| `tests/unit/memory/test_memory_models.py` | type/provenance/content/confidence validation invariants, id format, `to_dict` redaction, expiry checks, filter validation |
| `tests/unit/memory/test_memory_repository.py` | schema init/health (30+ migrations, versioning, newer-schema refusal, corrupted DB kept as-is), CRUD round-trips incl. structured content, soft delete, list ordering/filters, FTS5 phrase/case/source matching, LIKE fallback, expire sweep, stats, transactional rollback (duplicate id) |
| `tests/unit/memory/test_memory_working.py` | default TTL, no-expiry (`ttl≤0`), lazy purge, sweep, newest-first ordering, remove/clear, strict session isolation |
| `tests/unit/memory/test_memory_service.py` | recording publisher fixture; start healthy/disabled/unavailable; remember defaults (config `default_confidence`) + validation; record_episode/add_semantic; ranking order + limit/offset totals; search incl. structured content; expired/deleted exclusion + explicit inclusion; update immutability + not-found; forget soft delete; expire events; working memory via service; stats/health; publisher failure swallowed; **events never carry content** (regression-tested) |

- `tests/integration/test_cli.py` gained the full memory CLI matrix: health
  (text/JSON/invalid config), stats, list (empty/JSON/filtered), get/delete
  unknown id (exit 1), delete without filters (exit 2), bulk delete without
  `--yes` (exit 2), full CRUD round-trip, filter-based bulk delete with
  `--yes`, JSON redaction of content without `--content`, and the deliberate
  `memory add` path (JSON/text output, hidden content by default, type/
  confidence/expiry validation, UTC `Z` expiry).
- `tests/unit/configuration/test_validation.py` gained the
  `auto_save_conversations: true` refusal (privacy rule).
- Failure isolation and corruption paths run against real temp SQLite files
  (no mocks): corrupted file → `unavailable` + file intact; unwritable parent
  dir; closed repository operations; transaction rollback leaves no partial
  rows.
- Memory tests are fully offline: no Ollama, no OpenCode, no API keys.

## 6c. Phase 4 baseline (tool system)

- **531 tests total (314 → 531)** — 217 new tests, all offline. New suites under
  `tests/unit/tools/` (+ shared `stub_tools.py`) and `tests/integration/`
  `test_cli_tools.py`:

| File | Covers |
|---|---|
| `test_tool_models.py` | schema/argument validation (object/string/integer/number/boolean/array, required, bounds, array items), enum coverage — decisions never boolean, 5 risks, approval outcomes, reserved categories |
| `test_tool_registry.py` | register/get/duplicate-rejected/non-Tool-rejected/invalid-schema/unregister/describe/health |
| `test_shell_classifier.py` | parametrized SAFE/RESTRICTED/DANGEROUS/FORBIDDEN command tables, empty command, git destructive, case/`.exe` insensitivity |
| `test_pathsecurity.py` | canonicalize (absolute/relative/`~`), is_within incl. prefix-sibling negatives, protected files, secret stems, directories never protected |
| `test_environment.py` | scrub allowlist, marker tokens incl. plurals, merge rejections (non-string values, secret keys) |
| `test_policy.py` | mode matrix (LOCKDOWN/NORMAL/DEVELOPMENT/CRITICAL-in-all-modes), `allow_auto_approve_read`, the three hooks, hooks-only-tighten, disjoint classifier tables, denial reasons |
| `test_filesystem_tools.py` | list/stat/read (binary refusal, truncation)/mkdir/write (atomic, overwrite, non-atomic, oversize, missing parent), risk pins, **no delete tool**, list-entry cap |
| `test_process_tools.py` | list contains current pid, info current/unknown/negative, **no terminate tool**, `tasklist` smoke test |
| `test_shell_tools.py` | success/exit-code failure/timeout/truncation/env additions/secret-env rejection/non-string env/cwd enforce + missing cwd/unstartable binary/duration/output fields |
| `test_system_tools.py` | `system.info` shape + environment-secret redaction through serialization |
| `test_tool_service.py` | full pipeline event sequences (allowed/asked/denied/rejected/approved), approval override, denial reasons, output truncation, health, publisher-never-raises, no sensitive args in events, medium/low/allow_low matrix, no delete/kill in registry |
| `test_cli_tools.py` (integration) | `tools list|info|health|execute` incl. `--json`, invalid args (exit 2), unknown tool (exit 2), medium write without/with `--approve`, shell without/with `--approve`, dangerous command denied, path outside roots denied, session-id propagation |

- Key behaviors proven end-to-end through the real CLI: **approval is the
  only way through `ASK`** (medium write / shell without `--approve` →
  "no approval provider configured", exit 1), **policy denials hold even
  with `--approve`** (dangerous command, path outside allowed roots),
  `system.info` executes without approval (safe).
- Implementation defects caught by the suite: plural secret markers
  (`credentials`) missed by `is_secret_name`; a Windows `ctypes`
  `GetDiskFreeSpaceW` call crashing the interpreter inside `system.info`
  (replaced with stdlib `shutil.disk_usage`, crash-proof); policy tests
  initially used paths inside allowed roots (now genuinely outside).
- No `shell=True`, no network, no real services: subprocess tests run
  `sys.executable --version`; `tasklist` only in one guarded smoke test.

## 7. CI (later)

Phase 1+ adds a local pre-commit hook or GitHub Actions (free tier) running
lint (ruff), type checks (mypy), and the suite. Zero-cost constraint applies:
no paid CI services.

## 8. Rules

- Never weaken a test to make a build pass.
- Never mark a failing test "skipped" without a tracked issue + reason.
- A task is only COMPLETED when its verification steps actually passed —
  tests are the primary evidence (`VerificationCheck.evidence`).
## 9. Agent Suite (Phase 5A)

Location: `tests/unit/agent/` (unit), `tests/integration/test_cli_agent.py`
(CLI wiring), scripted tool-call tests in `tests/unit/intelligence/test_mock.py`.

Coverage:

- **State machine**: every transition validated; invalid transitions raise.
- **Approval**: pause in `WAITING_FOR_APPROVAL`, approve/deny resolution,
  denial fed back to the LLM (no auto-retry), approval swap restored after
  the run, missing provider fail-closed, timeout path, cancellation of a
  pending gate. Broker tests cover pending-only decisions, redacted argument
  previews, stale decisions, timeout cleanup, and `reject_all`; CLI
  integration tests exercise `agent run --interactive` approving and denying
  a real `filesystem.write` through the full pipeline.
- **Bounded loop**: `max_steps`, `max_tool_calls`, wall-clock, per-tool
  repeat count, cumulative output bytes, loop detection — each ends
  `LIMIT_REACHED`/`TIMED_OUT` with the exact reason.
- **Provider gating**: unregistered/unavailable provider, missing
  `TOOL_CALLING` capability → typed errors, no silent fallback.
- **Cancellation**: between steps, mid-tool-call (threaded test), before
  any tool call; no orphaned state.
- **No-bypass proof**: tools are reachable only through the fake
  `ToolService` pipeline; the security pipeline tests (`tests/tools/`,
  `tests/security/`) keep asserting deny paths.
- **Events**: exact `AGENT_*` order for one tool call (started → step →
  request → completed → step → step → completed → agent_completed);
  serializable payloads, no prompts/secrets.
- **Failures**: tool crash → `FAILED`; provider failure → `FAILED`; exactly
  one terminal state per failure; failed event publisher never crashes the
  loop.
- **Deadlock regression**: verification for the approval gate is
  thread-based; the re-entrant-lock deadlock caught in Phase 5A is covered
  by the threaded decision tests.
- **Integration**: `greatsage agent health` (offline, exit 0, json), `agent
  run` with a scripted mock provider (one safe tool call, then final text),
  empty-prompt → exit 2, offline no-provider → exit 1, `--max-steps 1` →
  `limit_reached` exit 1. `agent history` is verified across a runtime
  restart, with metadata-only JSON and bounded limit validation.
- **History persistence**: `tests/unit/agent/test_agent_history.py` covers
  ordering, retention, redaction, corrupt-database isolation, v1?v2 schema
  migration, failed-tool-call accounting, and the no-prompt/no-model-text
  rule; service tests prove a history failure never blocks a run.

## 6d. Phase 6 baseline (workspace / planning / task + CLI wiring)

- New suites: `tests/unit/workspace/` (models, scanner — depth/entry caps,
  timeout, entry-point detection), `tests/unit/planning/` (models incl.
  1..n sequence validation, deterministic planner incl. unknown-tool
  allow-list), `tests/unit/task/` (models, SQLite repository, bounded
  executor — unknown-tool denial, protected-path denial, timeouts),
  `tests/integration/test_cli_workspace_task.py` (scan/info/health,
  plan-file run/list/get round-trip, denial paths),
  `tests/integration/test_task_integration.py`,
  `tests/integration/test_cli_planning.py` (`planning create/get/list/
  health` — JSON + text output, empty-goal → exit 2, unknown id → exit 1,
  workspace-context attach, invalid config → exit 2).
- Key behaviors proven end-to-end through the real CLI: plan steps execute
  only via the Phase 4 tool pipeline (approval/policy denials hold); draft
  plans are refused, `--approve` is task-scoped, and failed steps retry on
  resume;
  `workspace scan` outside allowed roots → exit 2; disabled subsystems
  report healthy no-op + clean `unavailable` failures.
- Packaging regression note: `tests/` must be a regular package
  (`__init__.py` in every test directory). Without it, an unrelated
  third-party `tests` bundle in `site-packages` shadows the local
  namespace-package `tests/` dir (regular packages win over namespace
  portions) and all `from tests.…` imports fail at collection with
  `ModuleNotFoundError: No module named 'tests.unit'`.
- Version regression note: `greatsage --version` reports the source
  `greatsage.__version__` as authoritative — a stale or unrelated installed
  distribution reusing the `great-sage` dist name must not mislabel running
  code (covered by `tests/integration/test_cli.py::test_version`).
## 6e. Phase 5B–10 baseline (delegation, autonomy, voice, vision, HUD, hardening)

- **1090 tests collected** (October 2026), `ruff check
  greatsage tests` clean, `mypy greatsage` clean (132 source files).
- New suites since §6d: `tests/unit/delegation/` (models, manager, service),
  `tests/unit/planning/test_graph.py` + `test_verify.py` (Phase 7 DAG +
  verification gate), `tests/unit/voice/` (stub + real backend guards),
  `tests/unit/vision/` (capture backends incl. GDI scaling, grounding stub + fake-server VLM path),
  `tests/unit/interface/test_hud.py` (Phase 10 read-only dashboard),
  `tests/unit/tools/test_security_hardening.py` (Phase 9 redaction + policy
  tightening), `tests/unit/chat/test_chat.py` (text/voice/exit/history/errors),
  plus CLI integration `test_cli_voice.py`, `test_cli_vision.py`,
  `test_cli_hud.py`.
- Test layout is `tests/unit/<module>/` +
  `tests/integration/test_cli*.py` (see §2).
- Voice/vision suites assert engine honesty: mock STT/TTS are labeled as
  such, the `[stub-no-ocr]` grounding marker persists for the stub ground,
  metadata-only capture — no model
  downloads, no network; tests pin the stub capture backend and stub
  grounding (`GREATSAGE_VISION_BACKEND=stub`,
  `GREATSAGE_VISION_GROUNDING=stub`) so no test captures a real screen or
  runs model inference.
- OpenCode v2 provider suite (`tests/unit/intelligence/test_opencode.py`)
  runs against the in-process `FakeHttpServer`: Basic auth, prompt-then-poll,
  poll sweeps with dedupe/heartbeat, permission decisions, diff scoping.
## 6f. Roadmap baseline (scheduler, tools, telegram, embeddings, real voice)

- **1090 tests collected** (October 2026), `ruff` + `mypy` clean
  (132 source files).
- New: `tests/unit/scheduler/` (models, repo, tick executor),
  `tests/integration/test_cli_schedule.py`,
  `tests/unit/tools/test_network_tools.py` + `test_gui_tools.py`
  (live click/type never exercised; screenshot live on Windows only),
  `tests/unit/telegram/` + `test_cli_telegram.py` (faked Bot API),
  `tests/unit/memory/test_memory_embeddings.py` (fake vectors; one
  Ollama-live probe kept out of the suite),
  `tests/unit/storage/test_recovery.py`,
  `tests/unit/voice/test_real_backends.py` (Piper guarded by
  availability skips — CI-safe).
- Hermeticity rule (learned the hard way): no test may depend on the
  operator-owned `config/sage.yaml` existing or not —
  `test_defaults_load_without_file` and `test_config_validate_defaults`
  pin `DEFAULT_CONFIG_PATH` at a nonexistent path.

## 6g. Trust/control baseline (October 2026)

- **1,282 tests collected**; full suite green, `ruff` + `mypy` clean
  (145 source files).
- New suites: `tests/unit/agent/test_agent_approval_broker.py` (pending-only
  decisions, redacted previews, timeout cleanup), `tests/unit/observability/
  test_audit.py` (append-only + redaction), `tests/unit/control/` (loopback
  server, token/Host gate, broker-backed approve/reject, one-run limit,
  non-loopback refusal, background process state/liveness/probe/stop
  verification), `tests/integration/test_cli_serve.py` (foreground and
  background serve wiring, status/stop, stale-state cleanup),
  `tests/unit/observability/test_audit_view.py` + `tests/integration/
  test_cli_audit.py` (read-only tail/search, redaction, malformed lines,
  missing-log behavior), agent-run history views in `tests/unit/control/`,
  `tests/unit/telegram/test_telegram_screenshot.py`
  (scoped approval, ToolService delegation), and
  `tests/unit/tools/test_network_security.py` (public-only targets,
  redirect validation).
- Trust regressions covered: CLI events reach the audit sink; task run
  requires a READY plan; `--approve` is task-scoped; failed task steps retry
  on resume; provider health recovers to READY after a successful probe;
  Telegram screenshots use ToolService (not a direct tool call); network
  tools reject loopback/private/metadata targets and private redirects;
  `AIRequestCompleted`/`AIStreamCompleted` carry metadata, never text;
  cancellation during the final model generation ends `cancelled` (not
  `completed`), and `AGENT_COMPLETED` carries `content_length` instead of
  model text; plan status mirrors task execution (`RUNNING → COMPLETED |
  FAILED | CANCELLED`) with `metadata.task_id`, including failed-task
  resume back to `COMPLETED`.
- The control-plane suite runs a real loopback HTTP server in a thread with a
  fake runtime; no external network, no model calls, no real tool execution.
  Request bodies are drained before auth responses to avoid Windows RST
  flakes, and the dashboard token stays in the page meta tag (not a URL).
- Control-plane task views/runs are covered by `tests/unit/control/
  test_control_views.py` (redaction, truncation, step-output omission),
  `tests/unit/control/test_control_server.py` (plan/task reads, explicit
  approval bodies, READY gate, cross-kind one-execution limit, task
  cancel/resume, bounded metadata-only live timeline), and
  `tests/integration/test_control_plane_tasks.py` (real
  runtime `TaskService.run` from the control state worker thread). The
  latter also guards SQLite repository cross-thread use (`check_same_thread=
  False` with the existing RLock), which the HTTP/worker split requires.
- `tests/integration/test_cli_workspace_task.py` covers `task resume
  --approve` retrying a medium-risk step under `security.mode: normal`.

## 6h. MCP transport baseline (post-Phase 10)

- **1,425 tests collected** (1,422 passed, 3 skipped); `ruff` + `mypy` clean.
- New suites: `tests/unit/mcp/test_mcp_protocol.py` (JSON-RPC initialize,
  notifications, tools/list allowlist + namespacing, tools/call delegation,
  denied/unknown tool behavior, stdio parse errors) and
  `tests/integration/test_cli_mcp.py` (`mcp tools` text/JSON, disabled config,
  `serve` transport requirement).
- Real-pipeline tests start a normal `ToolService`: `system.info` is served
  through `McpToolServer`, and a medium-risk `filesystem.write` call is denied
  because the stdio server has no approval provider (fail-closed, file not
  created).
- `tests/unit/chat/test_chat.py` asserts normal chat sends `tools=None`; chat
  is conversation-only and never consults the MCP server.
- `tests/unit/intelligence/test_opencode.py` asserts that a chat request
  routed through OpenCode creates the session with a deny-all permission
  ruleset, while non-chat generation keeps normal session permissions.
- Config tests cover the `mcp:` section, string-list validation, and
  `GREATSAGE_MCP__ALLOWED_TOOLS` coercion. Live OpenCode probing confirmed
  server-side tool execution and the absence of a client-side tool-result API;
  the MCP transport is the supported bridge.

## 6i. Verified desktop-action baseline

- **1,425 tests collected** (1,422 passed, 3 skipped); `ruff` + `mypy` clean.
- New suites: `tests/unit/vision/test_diff.py` (top-down and bottom-up BMP
  parsing, identical/changed frames, pixel threshold, dimension changes,
  region caps, invalid input) plus additions to `test_vision_tools.py` and
  `test_gui_tools.py`.
- GUI verification is tested with injected capture/click/type callables, so
  no test moves the operator's mouse or reads the real screen. Coverage
  includes before/after change detection, "NOTHING CHANGED", pre-capture
  failure aborting the action, post-capture failure reported honestly as
  `verified=false`, `verify`/`wait_ms` validation, and opt-in behavior.
- `vision.compare` is exercised directly and through the registry; the
  planning `KNOWN_TOOLS` drift guard includes it, and the CLI tool-count
  assertions cover the default registry.
- `vision.locate` is covered for one-call capture+grounding, numbered pixel
  centers, metadata-only output, optional absolute BMP saving, and invalid
  output/region arguments.

## 6j. Bounded filesystem search baseline

- `filesystem.search` (LOW) covers literal and regex modes, case sensitivity,
  single-file and directory roots, result/file/byte caps, truncation metadata,
  invalid-regex rejection, and the skip rules for hidden, binary, and
  protected files. Candidate paths are resolved and checked for containment
  before reading, so a symlink inside the search root cannot escape it.
- `filesystem.read` line ranges are covered for exact ranges, beyond-EOF
  starts, invalid bounds, byte-cap truncation, oversized-line capping, and the
  binary refusal when the requested range starts after line 1.

## 6k. Conversational agent baseline

- `greatsage/agent/intent.py` is covered by a 29-case table (13 conversational
  prompts detected, 16 action/long/empty prompts that must keep tools).
- Orchestrator coverage proves a conversational `AgentContext` sends
  `AIRequest.tools=None` with a "no tools are available" system note, and that
  a scripted stray `gui.click` proposal is never executed, leaves the run
  `completed` with zero tool calls, and appends a skip note to the answer.

## 6l. NVIDIA NIM provider baseline

- `tests/unit/intelligence/test_nim.py` runs the adapter against the shared
  in-process `FakeHttpServer`: health (ready, missing key, 401, unreachable,
  empty and malformed catalogs), text generation with usage, request
  overrides, tool-call parsing with wire-name translation both ways, assistant
  tool-call rendering, unknown tool names left for the pipeline to reject,
  401/429/500 error mapping without response bodies, reasoning-token capture,
  capability-gated streaming, and the name-collision map.
- `tests/unit/intelligence/test_toolargs.py` covers the shared argument repair
  moved out of the Ollama adapter (JSON text, wrappers, schema-shaped payloads,
  boolean/numeric strings, required-key acceptance).
- Config tests accept the documented `nim` block and reject a literal
  `api_key` field and a zero `max_tokens`; the service test registers `nim`
  from config and proves a missing key degrades to `unavailable` without
  crashing startup.
- `tests/unit/interface/test_cli_console.py` proves model text the console
  cannot encode is replaced instead of crashing the report.

## 6m. Chat history baseline

- `tests/unit/chat/test_chat_history.py`: schema creation, chronological
  load, bounded windows, title redaction/bounds, message truncation, session
  delete/clear, newer-schema refusal, corrupt-file retention, invalid ids and
  roles, and reopen persistence.
- `tests/unit/chat/test_chat.py`: user/assistant persistence, a failed
  generation keeps the user turn in history while RAM context stays clean,
  resume restores context and turn count, unknown resumes raise, and a store
  failure degrades the chat to RAM-only instead of breaking it.
- `tests/integration/test_cli_chat_history.py`: `--history`, `--show`,
  `--forget`, `--clear-history` (explicit `--yes` and mutual exclusion),
  unknown-session exit codes, and JSON shapes; no runtime or network needed.
- Real-runtime smoke: `chat --text` against local Ollama persisted one
  exchange, `--show` printed it, `--resume` answered a follow-up with prior
  context, and `--clear-history --yes` removed it.

## 6n. Natural hands-free voice baseline

- **1,548 tests collected** (1,545 passed, 3 skipped); `ruff` + `mypy` clean
  (156 source files). New suites:
  `tests/unit/voice/test_kokoro_tts.py` (hermetic fake engine: CUDA DLL
  discovery, CPU selection, 24 kHz WAV/RIFF metadata, language selection,
  missing model files, warmup) and `tests/unit/voice/test_launcher.py`
  (path/name validation, `.cmd` content, install/remove, no overwrite).
- `tests/unit/voice/test_faster_whisper.py` covers `resample_pcm16` for
  22.05/24/48 kHz mono and stereo input, so Kokoro/TTS and arbitrary mic
  rates reach Whisper's 16 kHz contract.
- `tests/unit/voice/test_always_on.py` covers the bare-wake acknowledgment
  ("Yes?") and the existing wake/one-breath/idle/barge paths.
- `tests/unit/chat/test_chat.py` covers spoken-style prompting,
  sentence-by-sentence streaming, the blocking fallback for providers without
  `STREAMING`, barge-in stopping later sentences, and punctuation-tolerant
  exit commands (`Goodbye.` / `STOP!` / `Shut down!`) while "Stop the music."
  remains a prompt.
- `tests/unit/intelligence/test_nim.py` covers SSE deltas, usage/finish
  parsing, `chat_template_kwargs: {"enable_thinking": false}`, and the
  streaming tool-call rejection.
- `tests/unit/control/test_control_server.py` proves a non-ASCII token header
  returns a clean 403 instead of killing the handler thread.
- `tests/unit/mcp/test_mcp_protocol.py` proves `RecursionError` becomes a
  JSON-RPC parse error and that stdin is reconfigured with
  `errors="replace"` for invalid UTF-8.
- `tests/integration/test_cli_voice.py` covers `voice shortcut` install and
  removal through the real CLI.
- No test loads a real model or captures audio; Kokoro synthesis was verified
  separately on the operator machine (GPU `CUDAExecutionProvider`, ~0.4–0.9 s
  per sentence) and the 24 kHz output was transcribed back word-for-word.

## 6o. Desktop control baseline

- `tests/unit/tools/test_browser_tools.py`: Chrome discovery (PATH, standard
  install dir, missing), public-URL policy (schemes, credentials, loopback,
  private hosts, overlong URLs), Chrome launch recording, missing-Chrome and
  launch-failure paths, and DuckDuckGo query construction/caps. No test starts
  a real browser.
- `tests/unit/tools/test_control_session.py`: session bounds, case-insensitive
  window matching, exact-title requirement, monotonic expiry, action cap,
  metadata-only screen reads, out-of-scope denial, fallback delegation, and
  snapshot state.
- `tests/unit/tools/test_gui_tools.py`: a mismatched foreground window blocks
  the click before input, a case-insensitive match proceeds, typing obeys the
  same guard, invalid/long window names are rejected, and omitting `window`
  never reads the foreground title.
- `tests/integration/test_cli_agent.py`: `--interactive` and
  `--control-window` are mutually exclusive, and invalid control bounds exit
  `2` before any runtime starts.
- Live smoke on the operator machine: `browser.open` without `--approve` was
  denied by the ASK gate; with `--approve` it opened Chrome at
  `https://example.com`.

## 6p. Hands-free action baseline

- `tests/unit/voice/test_voice_approval.py`: strict affirmative phrases
  (case/punctuation tolerant), every other answer denied, one speak + one
  listen per request, redacted and bounded prompts, secret values never
  spoken, and fail-closed audio errors that stop further prompting.
- `tests/unit/chat/test_chat.py` (`TestVoiceActionMode`): action mode requires
  an agent and the always-on loop; the transcript is passed as the prompt
  with `source="voice"`, the voice system note, and a
  `VoiceApprovalProvider`; a spoken yes approves and a no denies; final text
  and terminal-state messages are returned for the loop to speak; agent
  errors degrade to a short spoken apology while `StopLoop` still ends the
  loop.
- `tests/integration/test_cli_chat_actions.py`: `--act` requires
  `--always-on` and refuses `--text`, exiting `2` before runtime startup.
- `tests/integration/test_chat_action_agent.py`: a scripted provider proposes
  `gui.click`; a spoken yes executes a recording double through the real
  `ToolService` pipeline, and a spoken no leaves it untouched (no real mouse
  or microphone).
- `tests/unit/voice/test_launcher.py` + `tests/integration/test_cli_voice.py`:
  `voice shortcut --act` installs/removes the separate "Great Sage Actions"
  launcher and the generated `.cmd` carries `--always-on --act`; the original
  conversation launcher is unchanged.
- Default chat remains tool-free: existing tests assert `AIRequest.tools is
  None`; `--act` routes through `AgentService`, never the chat generation
  path, and tool calls still cross `ToolService.execute`.
- No test records audio: speak/listen are injected callables.

## 6q. Wave-1 and wave-2 baseline (skills, recall, traces, ingestion)

- `tests/unit/skills/` + `tests/integration/test_cli_skills.py`: compile/run,
  placeholder validation, risk-cap refusal, parameter redaction; `tests/unit/
  scheduler/` covers `skill`/`agent` kinds, allowlist tightening, quiet hours,
  and fail-closed approval.
- `tests/unit/memory/test_memory_service.py` covers coverage-gated `recall`;
  `tests/unit/intelligence/test_nim.py` covers bounded retry of transient
  statuses/connection errors and no retry after a streamed delta.
- `tests/unit/agent/test_traces.py` proves deterministic summary arithmetic,
  advisory-only suggestions (routing needs ≥2 runs per provider; repeated
  2–12 tool sequences need ≥2 completed runs), and never-fabricated token
  totals; `tests/unit/agent/test_agent_history.py` covers v1/v2→v3 migration,
  token columns, bounded `tool_ids`, and `all_runs()`.
- `tests/unit/memory/test_memory_ingest.py` + `tests/integration/
  test_cli_memory_ingest.py` cover chunk packing, supported/binary/protected/
  hidden/size/budget skips, allowed/denied root refusal, deterministic hash
  idempotence, `--replace` soft-delete, recursive traversal, and no document
  text in CLI/JSON output or events.
- `tests/unit/tools/test_network_tools.py`/`test_research_tools.py` and
  `test_analysis_tools.py` cover bounded research and forecast determinism;
  full offline suite runs without real services.

## 6r. Perception breadth + setup baseline

- `tests/unit/vision/test_capture.py`: monitor normalization, stub layout
  metadata, `all`/index rejection on the stub, 800x600 capture under the
  raised byte cap, 1601-wide rejection, and GDI multi-monitor origin/layout
  via a faked capture helper.
- `tests/unit/vision/test_ocr.py`: stub honesty, backend env selection,
  WindowsOcr parsing/normalization/redaction/line+char caps via a fake
  subprocess, failure/timeout mapping, `vision.ocr` validation and clickable
  centers, `vision.read` one-call capture+OCR, and locate origin offsets.
- `tests/conftest.py` pins `GREATSAGE_VISION_OCR=stub` so no test invokes
  the OS OCR engine; the real Windows OCR backend was smoke-tested separately
  against a generated text BMP (recognized both lines, en-US).
- `tests/unit/interface/test_doctor.py` + `tests/integration/test_cli_doctor.py`:
  healthy config, invalid config, path conflicts, NIM key presence with no
  value echo, telegram warnings, voice asset/package warnings/failures,
  probe paths, and no files created; `scripts/install-windows.ps1` was
  smoke-checked with `-DryRun` (prints the plan without mutation).
- Tool count assertions updated to 31; `planning.verify.KNOWN_TOOLS` drift
  guard stays green.
- Full suite: 1,962 collected (1,959 passed, 3 skipped); `ruff` + `mypy`
  clean at 173 source files. Live smoke: `vision.ocr` through
  `greatsage tools execute` recognized a generated 640x180 BMP in ~0.8 s
  (`backend=windows`, `en-US`); `list_monitors()` returned the local display.

## 6s. Trace-to-skill promotion baseline (A2)

- `tests/unit/skills/test_skills_promotion.py`: deterministic typed drafts
  from advisory `save_skill` hints, integer/string parameter mapping,
  deduplication, and honest skips (fewer than 2 runs, unknown tool,
  array-argument tools that typed parameters cannot represent, configured
  `max_steps`); proposing saves nothing and runs no tool.
- `tests/unit/skills/test_skills_repository.py`: immutable version rows,
  update and name-conflict handling, restoring a prior snapshot, cascade on
  remove, evaluation storage/order/limits, and v1→v2 migration with a
  backfilled version-1 snapshot.
- `tests/unit/skills/test_skills_service.py`: read-only propose; evaluate
  evidence produced through `TaskService` → `ToolService.execute`;
  deterministic criteria scored from step success while free-text acceptance
  criteria stay display-only; secret-shaped step errors redacted; outputs and
  parameter values absent from stored evidence/events; update/rollback event
  and version history.
- `tests/integration/test_cli_skills.py`: `propose` (empty and seeded
  history, `--out` never overwrites), create from draft, `evaluate`,
  `evaluations`, `versions`, `update`, `rollback`, and medium-step
  evaluation requiring explicit per-run `--approve`.
- Full suite at that baseline: 1,978 collected (1,975 passed, 3 skipped) under `.venv`; `ruff` + `mypy` clean at 174 source files; config validates.

## 6t. Maturity wave baseline (configuration validation, control views, nightly gate)

- `tests/unit/configuration/test_validation.py`: voice engine/model names are
  validated at load (`wake_word.model`, `stt.engine`, `tts.engine`) with
  field-specific errors; `tests/unit/configuration/test_loader.py` proves the
  example YAML matches built-in defaults exactly and validates.
- `tests/unit/control/test_control_views.py`: agent run views expose bounded
  provider-reported token counts and redacted `tool_ids`, and never leak
  prompts/final text/secrets.
- `tests/unit/control/test_control_server.py`: `/api/runs` and detail include
  token counts/tool ids; `POST /api/memories/reindex` requires
  `{"confirm": true}`, maps validation errors, and returns metadata-only
  counts; `/api/system` config summary includes `skills.*`; overview sections
  degrade without crashing.
- `tests/unit/control/test_control_web.py` + dashboard: render token summaries
  and tool ids, memory embedding status, and a confirm-gated reindex action;
  the generated inline script passes `node --check`.
- `tests/unit/interface/test_hud.py`: HUD memory overview reports
  `embeddings_enabled`/`embedding_model` without content.
- `tests/unit/core/test_nightly.py`: nightly gate counts consecutive calendar
  days ending today (gaps/failures/malformed lines break the streak), resolves
  its log path from validated config, rejects invalid `--days`/config before
  work, and runs the expected config/tests/lint/types checks.
- Full suite: 1,992 collected (1,989 passed, 3 skipped) under `.venv`;
  `ruff` + `mypy` clean at 174 source files; both shipped configs validate.

## 6u. Dashboard chat baseline

- `tests/unit/control/test_control_chat.py`: tool-free `ControlChat` requests
  (`AIRequest.tools is None`, `metadata.source="chat"`, never touches tools,
  MCP, agent, or memory services), shared `sage-chat.db` persistence and
  reload, validation/unknown-session errors, failed-generation user-turn
  retention, redacted error logging, one-generation-at-a-time busy guards,
  delete/clear, corrupt/missing history RAM fallback that keeps the file
  unchanged, mid-exchange database failure reseeding the RAM transcript,
  bounded session list/display/context, and handle release on close.
- `tests/unit/chat/test_chat_history.py`: added `ChatHistoryStore.in_memory`
  (non-persistent, no files) and public `title_for` normalization/bounds/
  redaction coverage used by the dashboard fallback.
- `tests/unit/control/test_control_server.py`: token/Host gating on chat
  routes, thread-safe multi-turn send/history persistence, agent/memory
  isolation, `/api/state` transcript omission, validation, explicit
  `{"confirm": true}` delete/clear, `404`/`409`/`503` mapping, and corrupt-DB
  `history_available=false` behavior without deleting the file.
- `tests/unit/control/test_control_web.py`: Chat navigation/view markup,
  composer and history targets, local-only text rendering (no `innerHTML`),
  explicit confirmation text, and client API paths; `node --check` passes on
  the generated inline script.
- Full suite: 2,124 collected (2,121 passed, 3 skipped) under `.venv`;
  `ruff` + `mypy` clean at 184 source files; both shipped configs validate.

## 6v. Interactive code terminal baseline (`greatsage code`)

- `tests/unit/code/test_validation.py`: model/provider/session/prompt
  validation, workspace resolution (relative, missing, file), and bounds.
- `tests/unit/code/test_theme.py`: plain vs colored rendering, control
  character stripping, wrapping/truncation, `NO_COLOR`/`TERM=dumb`/non-TTY
  color gating, and safe no-op virtual-terminal setup.
- `tests/unit/code/test_sessions.py`: schema v1 round-trip, title redaction
  and bounds, bounded load ordering, newer-schema refusal without touching
  the file, corrupt database kept as-is, RAM-only store, validation, delete,
  and clear.
- `tests/unit/code/test_interaction.py`: delegation completion and approval
  restoration, model forwarding, progress rendering, explicit yes/other
  answers/EOF, Ctrl+C cancellation with approval rejection and executor
  abort, provider/validation failure propagation, stream-failure isolation,
  and two sequential permissions decided independently (the approval request
  id regression).
- `tests/unit/code/test_terminal.py`: banner/status, prompt delegation and
  transcript persistence, explicit provider/model, disabled/unavailable/
  non-delegation guidance, all slash commands, saved-session resume and stale
  metadata warnings, CLI resume overrides, diff redaction, untrusted output
  sanitization, failed-result and exception cards, mid-run store failure
  fallback, corrupt DB fallback, EOF/Ctrl+C exits, and colored rendering.
- `tests/integration/test_cli_code.py`: help wiring, invalid arguments exit
  `2` before runtime startup, unknown provider/resume exit codes, interactive
  banner/status/EOF paths, and saved-session resume printing the transcript.
- Delegation extension coverage: `DelegationRequest.model` validation,
  workspace forwarding to OpenCode `create_session(working_directory=...)` as
  `location.directory`, and chronological normalization of newest-first
  OpenCode timelines with final-assistant fallback summaries.
- `tests/unit/code/test_tui.py`: Textual pilot/widgets coverage — full-screen
  selection (`--plain`, `--no-color`, `NO_COLOR`, `TERM=dumb`, non-TTY),
  logo gradient/compact form, welcome screen and clickable examples,
  prompt delegation with Markdown reply/result/history Up-Down, slash-command
  panels, `/new` reset to home, command palette `Code:` commands, modal
  approval default focus and all decisions (`y`, Enter, `n`, Esc, buttons,
  unknown key staying open), independent one-shot permissions, Ctrl+C on a
  pending gate cancelling and recovering, redacted/bounded executor request
  descriptions in the approval card, Ctrl+C copying selected transcript text
  or prompt text (then cancelling or quitting on the next press), Ctrl+C
  copying a selection while busy without cancelling, notice/error panels,
  resumed transcript rendering, idle Ctrl+C quitting, late view updates
  ignored after quit, and `run_code_tui` farewell/error propagation.
- Request summaries: `tests/unit/delegation/test_delegation_manager.py` proves
  executor permission messages reach the approval provider redacted and
  bounded with a fallback when absent (and never enter events), while
  `tests/unit/agent/test_agent_approval_broker.py` covers broker re-redaction,
  whitespace collapse, the 400-character bound, and `to_dict()` exposure.
- `tests/unit/code/test_terminal.py`: shared terminal logic through the
  structured `CodeView` hooks (messages, working/result, approval snapshots,
  resumed transcript), plus the unchanged line-oriented banner/panel/slash
  command coverage.
- `tests/integration/test_cli_code.py`: TTY selection to `run_code_tui`,
  `--plain`/`--no-color`/`NO_COLOR` staying line-oriented, missing-Textual
  stderr warning + fallback, argument validation, and saved-session resume.
- All code-terminal tests are offline: scripted providers, temp SQLite, no
  real OpenCode server, no network, and no screen/microphone access.
- Full suite after the Textual TUI (December 2026): 2,138 collected (2,135
  passed, 3 skipped); `ruff` + `mypy` clean at 186 source files; both shipped
  configs validate.
- `tests/unit/configuration/test_loader.py`: repo-root `.env` parsing
  (comments, quotes, `export`, invalid keys) and loading into the ambient
  environment without overriding existing process variables; explicit
  `environ` mappings stay hermetic.

## 6w. Vision bounds + local-day stability baseline

- `tests/unit/vision/test_vision_models.py`: regions must fit inside the
  frame (`x+width <= 1`, `y+height <= 1`) and stay finite.
- `tests/unit/vision/test_grounding.py`: flat and box regions extending past
  the right/bottom edge are dropped, never clamped (including the observed
  `moondream` `y=0.65, height=0.87` case); `test_ocr.py` drops out-of-frame
  OCR lines from Windows OCR output.
- `tests/unit/core/test_nightly.py`: streak days are counted in the
  configured `core.timezone` (03:00 IST runs stay on their local date),
  every run for a day must pass, and `--if-needed` exits 0 without invoking
  the suite when today's local day is already green.
- `tzdata` is a declared runtime dependency so stdlib `zoneinfo` resolves
  `core.timezone` on Windows; scheduled task `Great Sage Nightly` now has
  03:00 (WakeToRun), 12:30, 20:00, and AtLogon triggers with `--if-needed`;
  a manual `Start-ScheduledTask` run returned 0.
- Live local grounding after restarting Ollama onto CUDA: synthetic 640×400
  and 1536×960 frames grounded in ~1.7 s / ~4.9 s (`size_vram` ~1.2 GB),
  versus ~30 s / timeout on the previous CPU-only server.

## 6x. Tool-free chat honesty baseline

- `tests/unit/chat/test_chat.py` and `tests/unit/agent/
  test_agent_service.py` assert the chat system prompt states chat has no
  tools, cannot browse or check live weather/news/prices/schedules, never
  says it is checking, and never invents live facts; the earlier
  "I'd need to check" example was removed because a live dashboard chat
  echoed it and then claimed to check weather with fabricated values.
- `tests/unit/control/test_control_chat.py` continues to assert dashboard
  chat sends `AIRequest.tools=None` with `metadata.source="chat"`, so the
  enforced boundary remains tool-free even if a model ignores the prompt.
