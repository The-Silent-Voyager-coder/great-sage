# Agents

> Phase 5A — the bounded agent tool loop. Contract for the agent subsystem
> (`greatsage/agent/`) and the operating rules agents follow.

## 1. Authority Hierarchy

**AI ≠ authority; Tool Security = authority; Agent Orchestrator = control
flow.**

- The LLM (via a provider-neutral `AIProvider`) *proposes* tool calls. It
  never reaches a tool, a file, a process, or the shell directly.
- `ToolService.execute` is the **only** path from the agent to a tool: the
  full Phase 4 security pipeline (registry validation → SecurityPolicy
  ALLOW/ASK/DENY → approval provider → bounded execution → `TOOL_*` audit
  events) always runs. There is no internal bypass for agent runs.
- The `AgentOrchestrator` owns the loop (generate → propose → execute →
  observe → repeat, bounded); the `AgentService` owns gating, limits,
  approval swap, memory retrieval, cancellation, and health.
- Nothing in the loop is OpenCode-specific; OpenCode delegation lives in
  the Phase 5B delegation layer (`greatsage/delegation/`) and is out of scope
  for the loop itself — the orchestrator never calls it directly.

## 2. State Machine

Valid states: `created`, `running`, `executing_tool`,
`waiting_for_approval`, `completed`, `failed`, `cancelled`, `timed_out`,
`limit_reached`. All transitions are validated — invalid ones raise
`AgentStateError`.

Transitions:

```text
created → running                       (run starts)
running ⇄ executing_tool                (each step/tool call)
executing_tool → waiting_for_approval   (ASK-level call, gate open)
waiting_for_approval → executing_tool   (approved / denied → resolved)
running → completed | failed | cancelled | timed_out | limit_reached
```

Exactly **one** terminal state per failure: a tool crash or provider failure
ends `failed`; wall-clock exhaustion ends `timed_out`; limit exhaustion ends
`limit_reached` with the exact reason; cancellation ends `cancelled`.

## 3. Loop Semantics (one tool call per step)

1. `AGENT_STARTED`; validation and limit checks; loop while `running`.
2. `AGENT_STEP_STARTED` → generate (provider-neutral `AIRequest`), subject
   to `max_steps`/wall-clock.
3. `AGENT_TOOL_CALL_REQUESTED` — strictly sequential: one tool call per
   step; **no parallel calls**. Loop-detection check runs before the call.
4. `ToolService.execute` (always) → `AGENT_TOOL_CALL_COMPLETED` carrying
   `success: true|false` (approval denials and tool failures arrive as failed
   `ToolCallResult`s in the same event — there is no separate failed event);
   the result becomes the tool message for the next step.
5. `AGENT_STEP_COMPLETED`; repeat until the provider stops requesting tools
   → `AGENT_COMPLETED`.

Tool calls carry structured arguments only (`id`, `tool_id`, `arguments`,
`sequence`) — never an opaque shell string.

### Conversational turns are tool-free

A short, closed greeting/thanks/identity prompt with no action marker
(`greatsage/agent/intent.py`) runs with `AIRequest.tools=None`, exactly like
`greatsage chat`. The prompt is deterministic and deliberately narrow: any
action word (files, read, click, run, screenshots, schedule, …) or a prompt
over 160 characters keeps the full tool catalog, so the guard never removes a
capability from an actual task. If such a run still receives a tool proposal
(a stray model habit), the call is not executed, the run ends `completed` with
the model's text, and the answer carries a short note that the tool was
skipped. No approval is created and no tool event is published.

The run's system note tells the model to answer directly when no tool is
needed, avoid homeassistant/network/gui tools unless explicitly asked, and
explain tool failures in plain language instead of printing raw error JSON.
For GUI actions it directs the model to set `verify=true` and treat
`screen_changed: false` as "do not claim success" — the tool returns
metadata-only change evidence, never pixels. Adherence is model-dependent;
the tool security pipeline remains authoritative.

### Hands-free action mode (`chat --always-on --act`)

The normal conversation loop stays tool-free. Action mode is a separate,
explicit opt-in that routes each spoken utterance through `AgentService.run`
with `source="voice"` and `VoiceApprovalProvider`:

- The transcript is untrusted data: it becomes the agent's user message and
  never a system instruction.
- Every ASK-level tool call pauses the run and speaks the exact tool/risk and
  a secret-redacted argument summary; only an explicit affirmative phrase
  ("yes", "approve", "go ahead", ...) in the following listening window
  approves that one request. Silence, noise, "no", and every other phrase
  deny; a missing/unclear answer never escalates.
- The gate is one-shot: nothing is remembered between requests, there is no
  "always allow", and a failed audio channel denies and stops prompting for
  the rest of the run.
- The session keeps the whole bounded conversation and passes prior
  user/assistant turns to each agent run (`conversation=`), so follow-ups like
  "yes", "the second one", or "what did I just ask?" resolve. This is
  per-session context, not long-term memory; long-term writes remain
  explicit-only.
- The console shows the same redacted request, so the operator can inspect
  it even when the speaker is muted.
- `critical` tools still never reach approval; the standard `ToolService`
  pipeline, path checks, shell classifier, and audit events are unchanged.
- `Ctrl+C` cancels; a voice-budget `StopLoop` ends the loop honestly.
- The desktop shortcut installs conversation mode; `greatsage voice shortcut
  --act` installs the separate "Great Sage Actions" launcher for action mode.

## 4. Hard Limits (config + ceilings)

| Limit | Default | Ceiling |
|---|---|---|
| `max_steps` | 12 | 25 |
| `max_tool_calls` | 8 | 50 |
| `max_wall_time_seconds` | 300 | 1800 |
| `max_single_tool_calls` | 3 | 10 |
| `max_total_tool_output_bytes` | 2 MiB (2097152) | 16 MiB (16777216) |
| `loop_detection_threshold` | 3 | 25 |

- The smaller applicable limit always wins (config vs. ceiling vs.
  run-time override). Enforced at run start, not loosely during the run.
- `loop_detection_threshold`: consecutive identical tool-call signatures
  (same tool + arguments) end the run `limit_reached` with reason
  `loop_detection`. Semantic loop detection is out of scope.
- Same-tool streak guard (fixed constant `SAME_TOOL_STREAK_LIMIT = 4`): four
  consecutive calls to the same tool with no other tool in between end the
  run `limit_reached` with reason `repeated_tool`, whatever the arguments.
  This stops a model that rewrites its arguments forever (for example
  reworded search queries) without ever repeating an exact call; any call to
  a different tool resets the streak. It is structural, not configurable.

## 5. Approval

- `AgentService` swaps in an `AgentApprovalProvider` (thread-safe) before a
  run and restores the previous provider afterwards.
- An `ASK`-level call opens the gate and pauses the state machine in
  `waiting_for_approval` until a human decides (`approve` / `reject` /
  timeout / cancellation).
- Binary vocabulary only: `APPROVED` / `DENIED`. A denial is **never**
  auto-approved and never silently retried — it is fed back to the LLM as a
  failed tool result.
- A request id is decided **once**: `AgentApprovalProvider` keeps the first
  decision and ignores later ones, and `ApprovalBroker` removes a request from
  its pending queue as soon as it is decided, so a presenter never re-prompts
  for the same call or flips an approval into a denial.
- No approval provider + `ASK` decision → denied (fail-closed).
- The CLI `--interactive` path uses `ApprovalBroker`
  (`greatsage/agent/approval_broker.py`): the agent runs in a worker thread,
  the CLI presents each pending request (tool, redacted request summary,
  risk, reason, redacted argument preview), and `y`/`yes` approves while
  anything else denies. EOF and the bounded wait deny; Ctrl+C rejects
  outstanding requests and cancels the run. The broker exposes
  `pending()`/`approve()`/`reject()` for a future UI without changing the
  tool pipeline or granting it any new authority.
- The local control plane (`greatsage serve`) uses that same broker for its
  approve/reject buttons and starts agent runs through `AgentService.run`.
  Plan/task runs go through `TaskService.run`/`resume` with an explicit
  `approved=True` human gate; the control plane adds no direct tool path and
  no approval authority of its own.

## 6. Cancellation and Timeouts

- Cooperative `CancellationToken`: `cancel(task_id)` flips it; the
  orchestrator checks it between steps, after each provider generation, and
  before every tool call; a pending approval gate resolves to cancelled.
  Ollama requests have no server-side cancel handle, so an in-flight
  generation ends the run `cancelled` once the provider returns.
- Wall-clock timeout (`max_wall_time_seconds`) ends `timed_out`.
- Per-tool execution timeouts are enforced by the tool layer itself
  (`tools.execution_timeout_seconds`).
- A cancelled/timed-out run never leaves an orphaned tool process or a
  non-terminal AgentResult.

## 7. Provider Gating

`AgentService.run` requires, in order, and raises a typed error otherwise
(no silent fallback unless `ai.fallback_provider` is configured):

- config `agent.enabled` → else `AgentUnavailableError` ("disabled")
- service started → else `AgentUnavailableError` ("not started")
- dependencies wired (intelligence + tools) → else `AgentUnavailableError`
- an owned provider (explicit, else the configured default) that is
  registered → else `ProviderUnavailableError` ("not registered")
- provider state `READY` → else `ProviderUnavailableError` ("unavailable")
- provider capability `TOOL_CALLING` → else `ProviderCapabilityError`

Fallback rules:

- Only a run without an explicit `provider=` argument may fall back, and only
  when the configured default is not registered or not `READY`.
- The fallback must itself be registered, `READY`, and `TOOL_CALLING`;
  otherwise the run raises a typed error naming both providers.
- An explicit `provider=` selection never falls back.

## 8. Memory in the Loop

- Retrieval is explicit and bounded: at most `_MEMORY_REFERENCE_LIMIT = 5`
  references (`memory_references` on `AgentContext`). Curated long-term
  memories and session summaries are available across sessions; the filter
  is not restricted to the current `session_id`. The service uses
  `MemoryService.recall(prompt, limit=5)` — coverage-gated recall that drops
  function words, requires enough query-term coverage and confidence, and
  leaves out unrelated entries. The orchestrator injects the survivors into
  the system prompt, clearly delimited as untrusted context (data, never
  instructions).
- Retrieval failure degrades silently (the run continues without context).
- The agent loop **never** auto-saves to long-term memory (Phase 3 rule).
  Raw transcripts are never auto-saved.

### Speech-act honesty and intentions

The chat, action-mode, and agent system notes ask the model to:

- separate what it observed or was told from what it inferred or recommends,
  and say when something is a guess;
- flag risk plainly as a warning; and
- state in one short sentence what it is about to do before calling a tool.

Chat is explicitly tool-free in its system prompt: it has no tools, cannot
browse, read files, run commands, or check live weather/news/prices/schedules,
must not say it is checking or invent live facts, and should plainly direct
computer actions to an agent run with permissioned tools. Agent system notes
may still treat "I don't know yet" / "I'd need to check" as a real answer
before deciding whether to call a tool. Chat prompt adherence is
model-dependent; the tool-free `AIRequest.tools=None` contract is the
enforced boundary (tested by chat regression tests).

Intention records are written before execution: the orchestrator logs
`agent.intention.planned` (per-step tool ids) and `agent.intention.tool_call`
(task/step/sequence/tool id/request id plus non-secret argument *names*) —
never argument values. `AGENT_TOOL_CALL_REQUESTED` still precedes every tool
call on the event bus and audit log; policy and approval decisions are
unchanged.

## 9. Events

`AGENT_*` events carry ids/reasons only — prompts, tool-argument values,
model output, and secrets are never published. `AGENT_COMPLETED` carries
`content_length`; the final text stays in the `AgentResult`/control state.
The control plane's `run.timeline` is derived from these same events and
keeps bounded metadata only (event type, step/sequence, tool id, success,
duration, redacted error), never prompts or argument values.
Phase 4 `TOOL_*` events keep flowing for every real execution. Exact order for one tool call:

```text
AGENT_STARTED → AGENT_STEP_STARTED → AGENT_TOOL_CALL_REQUESTED →
AGENT_TOOL_CALL_COMPLETED → AGENT_STEP_COMPLETED → AGENT_STEP_STARTED →
AGENT_STEP_COMPLETED (final) → AGENT_COMPLETED
```

## 10. CLI

```text
greatsage agent health [--config PATH] [--json]
greatsage agent run --prompt TEXT [--session-id SID] [--provider NAME]
                  [--model NAME] [--max-steps N]
                  [--interactive | --control-window TITLE]
                  [--control-minutes N] [--control-actions N]
                  [--json] [--config PATH]
greatsage agent history [--limit N] [--config PATH] [--json]
greatsage traces summary [--config PATH] [--json]
greatsage traces suggest [--config PATH] [--json]
```

`--control-window TITLE` is an explicit, bounded desktop-control grant: for
that run, `gui.click`/`gui.type` are auto-approved only when they name exactly
that foreground window, and metadata-only screen reads are auto-approved.
Other ASK-level tools are denied. The grant expires after `--control-minutes`
(default 5, max 15) and `--control-actions` (default 20, max 100); `Ctrl+C`
cancels. It cannot be combined with `--interactive`.

Terminal runs are recorded in `core.data_dir/sage-agent-runs.db` (schema v3)
as metadata only: state, counts including failed tool calls, provider/model,
timings, redacted error/reason, prompt and output lengths, provider-reported
`prompt_tokens`/`completion_tokens`/`total_tokens` (omitted when a provider
reports no usage — never fabricated), and the ordered `tool_ids` call
sequence (tool ids only; argument values are never stored). Older v1/v2
databases migrate in place. Prompts and model output are never stored.
History failure never fails a run; `agent health` reports the history store
state.

`greatsage traces summary` aggregates the retained run metadata (outcomes,
latency, tokens, tool counts, per-provider success/latency/tokens). Because
Great Sage is zero-cost, `estimated_cost_usd` is always `0.0` with an
explicit pricing note; token counts are counts, not dollars.
`greatsage traces suggest` emits deterministic, **advisory** suggestions:
routing hints only when two providers each have ≥2 runs and differ clearly in
success rate (or comparably reliable providers differ by ≥30% in average
duration), reliability reviews for providers under 50% completion, and
`save_skill` hints when ≥2 completed runs share the same 2–12 tool sequence.
Suggestions never call a model, edit configuration, or change routing — an
operator decides whether to act. `greatsage skills propose` turns those
`save_skill` hints into deterministic draft skills (read-only; parameters
still supplied by the operator) for explicit evaluation and versioned
rollback via the skills CLI.

`--interactive` prompts on stdin for every `ASK`-level tool call. Without it,
the bounded agent approval window expires and denies — approval is never
assumed.

Exit codes: `0` completed/healthy; `1` failure (unavailable provider,
non-completed state, runtime failure); `2` invalid prompt/configuration.

## 11. Testing Rules

- Offline determinism: providers are faked (scripted `MockProvider` /
  `FakeProvider`); the tool security pipeline is never weakened in tests.
- No-bypass proof: agent tests only ever reach tools through the
  `ToolService`-shaped fake, never direct tool invocation.
- Event ordering and serialization are asserted for the exact single-call
  sequence above; a failed event publisher never crashes the loop.
- Approval tests are threaded (decision arriving while the waiter is in the
  decision window) to catch re-entrant-lock deadlocks — the `approval.py`
  snapshot-then-consume fix is covered by them.
- Verification: `pytest`, `ruff check .`, `mypy greatsage`, config validate,
  CLI smoke, tree clean, commit, stop.

## 12. Normal Chat Boundary

Normal conversation (`greatsage chat`) is **not** an agent run:

- It builds `AIRequest` with `tools=None` and has no tool loop.
- It never consults `ToolService`, the MCP server, or agent approval gates.
- If routed through OpenCode, the provider creates a session with a deny-all
  permission ruleset; OpenCode's native and MCP tools cannot execute.
- Tool use belongs to `greatsage agent run`, plan/task execution, or an
  explicit MCP client; enabling MCP does not change chat behavior.
- `chat --always-on --act` is the one explicit exception: the utterance is
  routed through `AgentService` (not the chat generation path) with a spoken
  approval provider. The chat `AIRequest` still carries `tools=None`; tool
  calls cross `ToolService.execute` exactly like any other agent run.
- This is a tested contract, not a prompt instruction: the chat regression
  test asserts the request carries no tool definitions.
