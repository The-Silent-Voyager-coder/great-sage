# Security Model

## 1. Principle

Great Sage must **never** give an LLM unrestricted computer access. Every
action passes through the permission layer. An agent asking for a shell, a
delete, or a registry change is evaluated like any other action.

## 2. Risk Levels (every tool/action gets one)

| Level | Examples | Default handling |
|---|---|---|
| `READ` | list/inspect files, screenshot, system info | auto-allow (respecting scope) |
| `LOW_WRITE` | create/modify normal project files | allow within approved workspaces; ask elsewhere |
| `HIGH_WRITE` | delete files, modify system or global config | **ask** (explicit user confirmation) |
| `SYSTEM` | admin ops, service control, firewall/network, credential access | **ask + confirmation**, usually deny |
| `FORBIDDEN` | explicitly prohibited; configured in `security.deny` | deny, always (logged) |

Classification rules:

- The **most dangerous** permitted class must always be explicit: no action
  exceeds its declared risk level (a tool cannot silently escalate).
- Path scoping: `LOW_WRITE` under `C:\GREATSAGE\workspaces\...` is safer than the
  same class at `C:\Windows`; scope must be part of the decision. Actions
  outside configured trusted roots are treated as one level higher.
- No `SYSTEM` privilege is requested unless a task explicitly needs it and the
  user confirms; the app should run non-elevated by default.

## 3. Decision Modes

```text
allow  → execute without asking (scoped, TTL-bounded)
ask    → surface a structured confirmation to the user (what/where/risk), wait
deny   → refuse, log audit entry
```

- Default mode is **`ask`** (`security.default_mode`).
- READ actions within trusted roots may be auto-approved.
- A grant is scoped + bounded (`ttl`, path prefix, task id) and revocable.
- `greatsage task run --approve` and `task resume --approve` install a
  provider scoped to that task id; requests for other tasks fall back to the
  previous provider (or deny), and `critical` tools still never reach approval.
- Previously denied actions require re-approval; auto-repeat of denied actions
  by an agent loop is blocked and logged.

## 4. OpenCode Interaction

- OpenCode's own granular permissions (`read`, `edit`, `bash`, `task`,
  `websearch`, `webfetch`, `external_directory`, `skill`, `question`, … with
  `allow`/`ask`/`deny`) are used **as the enforcement layer**, not bypassed.
- We never invoke OpenCode with unrestricted auto-approval. `--auto` style
  mode is only considered when the equivalent action would already be
  auto-allowed by Great Sage policy; otherwise approvals are surfaced.
- Great Sage passes its own permission decision to OpenCode (or prompts the
  user), rather than letting the agent self-approve destructive actions.

## 5. Audit Log

Append-only audit entries:

```text
timestamp, session_id, task_id, action, permission_class,
risk_level, decision, user_response, scope, duration, error
```

Audit log location: `C:\GREATSAGE\data\sage-audit.log` (config-overridable).
Audit writes are synchronous and cannot be disabled by agents. Implemented by
`greatsage/observability/audit.py`: the runtime subscribes the sink to the
event bus, appends one JSON line per event, strips prompt/content/diff/argument
payloads, and redacts secret-shaped values. CLI commands run after the startup
event loop closes; `EventBus.publish_nowait` dispatches synchronous sinks
inline so CLI tool actions are audited too.

`greatsage audit tail|search` is read-only: it never creates, truncates,
rotates, or rewrites the log. Entries are redacted again on read; malformed
lines become redacted `raw` records rather than crashing the view.

## 6. Threads (Phase 9 scope — see §10 for what shipped)

- Permission manager with policy file (`security.policy` section of config).
- Sandboxing for high-risk processes (timeout, working-dir jail, no network
  where possible, no admin token).
- Secrets management: in-memory only, sourced from env; never logged or
  serialized.
- Remote model providers (`nim`) are an explicit operator opt-in. When one is
  enabled, prompts and tool results leave the machine; config validation
  refuses a literal key field, the key is read from the named environment
  variable per request, and provider errors carry HTTP status only — never
  response bodies (which can echo prompt text).
- Destructive-action confirmations: structured UI prompt (not plain
  "ok?"), showing exact command/paths.

## 7. What These Rules Mean for Agents

- An agent loop may retry a failed action; it may **not** retry a denied
  action.
- Every autonomous loop carries: max iterations, timeout, resource limit,
  permission enforcement, failure handling, cancellation, audit logging.

## 8. Memory Privacy Rules (implemented Phase 3)

- **No secret storage.** The memory subsystem never stores credentials,
  tokens, or API keys; inspection (`greatsage memory list|get|stats|search`)
  never exposes them by design — memory is for curated facts, not secrets.
- **Content never leaves the machine unencrypted by default.** The SQLite
  database is a local file under `C:\GREATSAGE\data\` (config-overridable).
- **No automatic conversation storage.** `auto_save_conversations` cannot be
  enabled — validation refuses `true` with an explicit error. Memory writes
  always require a deliberate save decision (`greatsage memory add --text …`
  or a direct `remember()` call).
- **Chat transcripts are not memory.** `greatsage chat` and the dashboard
  Chat view share the local `core.data_dir/sage-chat.db` store
  (schema-versioned, local-only, secret-redacted one-line titles). The store
  is never read by the memory subsystem or the agent loop, is written only by
  the chat command or an explicit dashboard Chat message, and is opt-out
  (`--no-history`) and clearable (`--clear-history --yes` or the dashboard
  confirmation). It is not an automatic conversation-to-memory path; the
  dashboard never calls the memory service during chat.
- **Events and logs carry no content.** `MemoryCreated/Updated/Deleted/
  Expired/Retrieved` payloads and INFO-level logs contain only
  `memory_id`, `memory_type`, `source`, `provenance`, `session_id`. The CLI
  prints content only with an explicit `--content` flag; JSON output redacts
  it by default.
- **Deletion is real and inspectable.** `forget()`/`delete` soft-delete
  (auditable, `MemoryDeleted` event); `--include-deleted` makes deleted rows
  visible for verification; expired memories are swept into the deleted
  state. No unconfirmed bulk deletion: a filtered delete requires an
  explicit `--yes`.
- **Dashboard content stays hidden by default.** The loopback dashboard lists
  memory metadata only; stored content is returned only after an explicit
  per-memory reveal. Editing is an explicit action, deletion requires
  `{"confirm": true}`, and the dashboard never writes a memory automatically.
- **Inspectability is a feature.** Every memory carries source, provenance,
  confidence, and timestamps so the user can audit why a fact exists — and
  remove it without AI services.
- **Corrupted databases are never deleted to repair.** Degradation is
  reported (`unavailable`, file kept as-is) so data loss is never
  automatic.

## 9. Tool System Security (implemented Phase 4)

The Phase 4 tool layer (`greatsage/tools/`) turns the design above into the
enforcement layer every tool execution passes through. Full contract:
`docs/TOOLS.md`.

- **One pipeline, no bypass.** AI and CLI executions share
  `ToolService.execute`: registry → policy → decision → approval → execution
  → audit events. `critical` risk is denied in every mode; an `ASK` with no
  approval provider is denied (fail-closed).
- **Risk model.** Tool risks are `safe`/`low`/`medium`/`high`/`critical`
  (the §2 vocabulary maps: READ ≈ safe/low, LOW_WRITE ≈ medium,
  HIGH_WRITE ≈ high, SYSTEM/FORBIDDEN ≈ critical). Category default risks in
  config keep the §2 names (`LOW_WRITE`, `READ`, …) as base risks.
- **Modes.** `security.mode`: `normal` (default), `lockdown` (only `safe`),
  `personal` (daily preset: auto-approves `medium` file writes inside allowed
  roots, network research, and browser opens, while screen/sensor tools
  `gui.screenshot`, `vision.capture`, `vision.locate`, `vision.read` stay
  ASK-gated), and `development` (auto-approves every `medium` tool). `low` is
  auto-approved when `security.allow_auto_approve_read` is true (the default).
  All hooks and `critical` denial apply in every mode.
- **Scope is part of the decision.** Path arguments are canonicalized
  against the explicit working directory and checked against
  `allowed_roots`/`denied_roots` before any execution; paths outside the
  roots are denied, not escalated. Protected files (`sage-memory.db`, `.env`,
  secret-stemmed names) are always denied.
- **No silent escalation.** The shell classifier can only raise a command's
  risk (`safe`/`restricted`/`dangerous`/`forbidden`); `forbidden` and
  `dangerous` commands are denied outright in every mode.
- **No `SYSTEM` privilege ever requested.** No tool requests elevation; the
  app runs non-elevated.
- **Secrets never reach tools.** Environments are scrubbed of `GREATSAGE_*`
  secret-shaped variables before tools see them; tools cannot inject
  secret-shaped arguments; `system.info` output is redacted before it can
  leak environment values.
- **Every attempt is audited.** `ToolRequested` … `ToolDenied` events carry
  `request_id`/`tool_id`/`risk_level`/`session_id`/`task_id` and reasons;
  complete sensitive argument values are never published.
- **Bounded execution.** No `shell=True`; every subprocess has a timeout and
  bounded output; a crashing tool becomes a failed result, never a crashed
  process.
- **Phase 4 intentional absences.** No delete tool and no process-kill tool.
  The original Phase 4 scope also had no `network`/`browser`/`gui` tools;
  those shipped later as ask-gated roadmap additions. §6 (permission manager
  with policy files, sandboxing, audit file) remains Phase 9 hardening scope.

## 10. Phase 9 Hardening (implemented)

Without changing the §2 risk vocabulary or the allow/ask/deny matrix:

- **Secrets scrubbing.** `greatsage/tools/redaction.py` masks high-confidence
  secret formats (`sk-…`, `ghp_…`/`github_pat_…`, `xox…`, `AKIA…`, PEM
  private-key blocks, JWT-shaped tokens) in every free-text audit field:
  tool errors (service `_publish` + returned `ToolResult.error`), delegation
  summaries/errors/diffs/permission descriptions, planning goals/errors, and
  task goals/step errors. Ordinary prose (e.g. the word "password" in docs)
  is never masked or denied.
- **Sensitive-value denial.** `SensitiveArgumentHook` additionally denies
  `env` entries with secret-shaped keys or secret-format values and
  `command` argv items carrying secret formats (command lines are visible to
  process listings). Key-based denial is unchanged.
- **Protected files.** `.env.*` (as documented), `.envrc`, and
  `sage-memory.db-wal`/`-journal`/`-shm` sidecars are now denied; committed
  templates (`.env.example`/`.sample`/`.template`) stay readable. The check
  applies to every declared path argument, closing the `shell.execute`
  `cwd` gap.
- **Containment checks resolve candidates.** `is_within` resolves both the
  candidate and the root before `relative_to`, so a lexical path such as
  `allowed/../outside` cannot appear to be inside the allowed root.
- **Outbound targets are public-only.** `network.fetch`,
  `network.webfetch`, and `network.search` resolve the host and refuse
  loopback, private, link-local, metadata, multicast, reserved, and other
  non-global addresses; every redirect is revalidated before it is followed.
  (DNS rebinding remains a residual OS-resolver risk; direct private targets
  do not pass.) `network.webfetch` follows redirects manually (301/302/303/
  307/308, 10-hop cap) and checks the full URL policy on every hop, so a
  redirect cannot escape the public-only rule or inject credentials. Its
  Cloudflare-challenge retry reuses the same validated URL. `network.search`
  returns result links as display-only data and never fetches them itself;
  `network.webfetch` enforces the same check when a link is later opened.
- **AI events carry metadata, not model text.** `AIRequestCompleted` and
  `AIStreamCompleted` publish provider/model, duration, finish reason, and
  `content_length`; prompts and response text never enter the event bus or
  audit log.
- **Command policy.** OS installers and LOLBin/persistence binaries are
  `dangerous`; `powershell -EncodedCommand` is `forbidden`; `git config` is
  no longer treated as read-only.
- **Audit completeness.** `AGENT_STARTED` no longer publishes prompt content
  (length only); delegation/task/planning payloads carry ids, counters,
  reasons, and redacted text — prompts, full arguments, and secrets never
  enter events. The verbatim `path` in
  `DELEGATION_PERMISSION_REQUESTED` is intentional: approvers need the exact
  target to decide.

## 11. Voice / Vision Threat Model (contract for Phase 6–8 implementers)
- **Microphone and screen are sensors, not inputs.** Capture (mic audio,
  screenshots) requires explicit user enablement and is treated as at least
  `ASK`-gated `READ`: no background capture, no capture inside delegated or
  autonomous runs without a fresh approval. The shipped `vision.capture`,
  `vision.locate`, and `vision.read` tools are `medium` risk (including
  multi-monitor and larger bounded captures), so the default `normal` mode
  asks; `vision.describe`/`vision.compare`/`vision.ocr` inspect frames the
  caller already has and stay `safe`. OCR runs locally via Windows'
  built-in engine through a bounded, explicit-argv child process; no screen
  text leaves the machine, and `GREATSAGE_VISION_OCR` can pin the honest
  unavailable stub. `vision.read` is not auto-approved by a scoped
  `--control-window` grant; only metadata-only screen reads remain in that
  narrow session.
- **Transcripts and pixels are untrusted.** STT output and on-screen text
  are attacker-influenced data (prompt injection via spoken/web content):
  they enter the agent loop as `Message.user`-equivalent content, never as
  instructions, and never flow into tool arguments without policy evaluation.
- **Screenshots are secret-dense.** A screenshot can contain passwords, keys,
  and personal data: screenshots and OCR-equivalent text are never written
  to audit events or long-term memory without an explicit user save decision,
  are bounded in retention, and pass through `redact_secrets` before any
  persisted summary. OCR tool output is capped in lines and characters,
  redacts high-confidence secret formats, and is never logged or published;
  pixel bytes are never returned in tool output. Grounded/OCR centers carry
  the capture's `origin_x`/`origin_y` so multi-monitor clicks target the
  intended screen coordinates.
- **Telegram screenshots stay in the pipeline.** `/screenshot` executes
  `gui.screenshot` through `ToolService` with source `telegram`. The
  `listen --content` standing opt-in installs a provider scoped to that
  source and tool only; the previous provider is restored immediately after
  the single call. There is no direct tool invocation path from Telegram.
- **Spoken approvals are a convenience factor, not authentication.** Action
  mode (`chat --always-on --act`) speaks the exact tool, risk, and a
  secret-redacted argument summary, then accepts only an explicit affirmative
  phrase for that one request. Silence, background speech, "no", and every
  other answer deny; nothing is remembered and there is no "always allow".
  An audio-channel failure denies and stops prompting. The operator should
  keep the speaker and microphone in a private setting; a spoken yes is
  never accepted for `critical` tools (which never reach approval).
- **Grounding actions are writes.** Any vision-grounded click/type/file
  operation is classified at least `LOW_WRITE`/`HIGH_WRITE` (a click on
  "Delete" is `HIGH_WRITE`) and goes through the standard
  `ToolService.execute` pipeline — vision tools add no bypass.
- **Local-first.** Voice/vision pipelines run on-machine with local-only
  approved dependencies (see `docs/DEPENDENCY_POLICY.md` §5); no audio, transcript, or image leaves the machine without explicit
  user approval per destination.
## 12. Agent Loop Security (Phase 5A)

The agent loop never weakens the tool security pipeline:

- **No bypass.** `AgentOrchestrator` calls tools exclusively through
  `ToolService.execute` — the same policy/approval/execution pipeline the
  CLI uses. There is no internal shortcut, no direct tool invocation, and no
  OpenCode delegation in the agent loop.
- **AI ≠ authority.** The LLM proposes tool calls; the security layer
  decides. An LLM asking for a shell, a delete, or a registry change is
  evaluated like any other action.
- **Approval is a real gate.** `ASK`-level calls pause the run in
  `WAITING_FOR_APPROVAL` until a human decides; `AgentService` swaps in the
  `AgentApprovalProvider` for the run and restores the previous provider
  afterwards. A denial is fed back to the LLM as a failed tool result —
  never auto-approved, never silently retried.
- **Interactive approvals are scoped to pending requests.** The CLI
  `--interactive` path uses `ApprovalBroker`; it only accepts decisions for
  request ids currently in its pending queue, exposes a redacted/bounded
  request summary and argument preview, and consumes each decision once.
  EOF/timeout denies; cancellation rejects outstanding requests. The broker
  grants no authority of its own — the tool still runs only through
  `ToolService.execute`.
- **Bounded by construction.** Step count, tool-call count, wall-clock,
  per-tool repeat count, cumulative output bytes, and loop detection are
  enforced with hard ceilings; runaway or repetitive behavior ends the run
  `LIMIT_REACHED`/`TIMED_OUT`.
- **Desktop-control grants are narrow.** `agent run --control-window TITLE`
  is an explicit operator opt-in for one process. It approves only
  `gui.click`/`gui.type` calls that name exactly that window (the tool also
  verifies the foreground title), plus metadata-only screen reads, within a
  monotonic deadline and an action cap. It never approves shell, filesystem
  writes, browser navigation, Home Assistant, saved screenshots, or generic
  tools; `Ctrl+C` cancels and the grant dies with the process. There is no
  global auto-approval switch.
- **Cancellable at every point.** Cooperative cancellation is checked
  between steps, after every provider generation, and before every tool call;
  a pending approval gate resolves to cancelled. An in-flight Ollama request
  cannot be interrupted server-side, so it ends `CANCELLED` when it returns.
  A cancelled run never leaves an orphaned tool process.
- **Auditable.** `AGENT_*` events carry ids/reasons only — prompts,
  tool-argument values, and model output are never published.
  `AGENT_COMPLETED` carries `content_length`, never final text; Phase 4
  `TOOL_*` audit events keep flowing for every real execution.
- **Intentions are logged before execution.** Before any tool call the
  orchestrator writes metadata-only intention logs (`agent.intention.planned`
  with the planned tool ids, and `agent.intention.tool_call` with task, step,
  sequence, tool id, request id, and non-secret argument names). Argument
  values are never included. `AGENT_TOOL_CALL_REQUESTED` still precedes each
  call on the bus and audit log.
- **Secrets stay out of context.** Memory retrieval for the loop is bounded
  (`_MEMORY_REFERENCE_LIMIT = 5`) and degrades silently on failure; results
  are never auto-saved to long-term memory.
- **History is metadata-only.** Persisted agent-run history
  (`core.data_dir/sage-agent-runs.db`) stores state, counts, provider/model,
  timings, redacted error/reason, prompt length, and output length. Prompts
  and model output are never written; final text remains in the live
  `AgentResult`/control state only. A corrupt or unavailable history database
  disables history, never the run.

## 13. Local Control Plane (`greatsage serve`)

The interactive dashboard is a control surface, not a second execution path:

- **Loopback only.** The server refuses non-loopback binds. Requests must
  carry the per-server page token (`X-GreatSage-Token`) for every `/api/*`
  call, and the `Host` header must match the bound loopback endpoint
  (DNS-rebinding defense).
- **No direct tools.** Starting an agent run calls `AgentService.run`; starting
  a plan calls `TaskService.run(plan_id, approved=True)`. Every tool call still
  crosses the standard `ToolService.execute` pipeline (policy, path checks,
  approval, bounded execution, audit events).
- **Chat is tool-free and local-history backed.** The dashboard Chat view
  sends messages through `ControlChat` to `IntelligenceService.generate` with
  `AIRequest.tools=None` and `metadata.source="chat"` (OpenCode still applies
  its deny-all session ruleset). It never calls `ToolService`, MCP,
  `AgentService`, or `MemoryService`; requests are capped at 8,000 characters,
  history reads are bounded, and transcripts stay in `sage-chat.db` plus the
  loopback page. A failed generation keeps the user's turn locally; a
  corrupt or newer-schema database is kept as-is while chat degrades to a
  bounded RAM-only store. Deleting one conversation or clearing history
  requires `{"confirm": true}`, and only one reply can generate at a time
  (a concurrent send or history change returns `409`). Transcript content is
  returned only by token-gated loopback endpoints, never placed in events,
  logs, or `/api/state`, and is rendered with `textContent`.
- **Plan execution is an explicit human gate.** Only `READY` plans can run;
  plan approval and run require `{"approved": true}` in the request body. The
  run installs a provider scoped to that task id — never a global
  auto-approval switch — and `critical` tools remain denied. Task resume uses
  the same explicit `approved=True` gate.
- **Approvals remain pending-only.** The UI can approve/reject only request
  ids currently in the broker queue; stale ids are rejected. Argument
  previews are redacted and bounded, and the broker itself never approves.
- **One execution at a time.** The control plane rejects a second agent or
  task run while one is active; cancellation rejects outstanding approvals and
  requests cooperative cancellation through the existing agent/task token.
- **Views are bounded and redacted.** Plan/task reads expose only decision
  fields; plan argument previews are redacted/truncated, task step output is
  omitted entirely, and task errors are redacted before display. The live
  agent timeline (`run.timeline`) carries event type, step/sequence, tool id,
  success, duration, and redacted error text only — never prompts, model
  output, or tool-argument values. It is capped at 200 entries.
- **Inspection endpoints stay read-only.** `GET /api/activity` (audit feed),
  `GET /api/logs`, `GET /api/tools`, and `GET /api/system` only read local
  files and in-memory state: no tool executes, no approval is granted, and no
  permission scope changes. Audit/log records are re-redacted and bounded on
  read; the tool catalog omits schemas and argument values; the configuration
  summary carries public settings and paths only, never secret values or
  secret environment variables.
- **Service panels do not become sensors.** `GET /api/services` only reports
  health and bounded metadata. The voice test endpoints accept typed text (no
  audio upload, no microphone), and TTS stores audio locally while returning
  metadata only — the dashboard never plays it. Screen capture is never
  exposed: `vision.capture`/`vision.locate` remain ASK-gated CLI/agent
  actions. The scheduler tick requires `{"confirm": true}` and still executes
  tool schedules through `ToolService` policy; with no stdio/UI provider an
  `ASK` decision fails closed. Delegation exposes cancellation only, never a
  start or a permission grant, and the Telegram token is never returned.
- **No remote access by default.** There is no CORS, no static-file server,
  no arbitrary URL fetch, and no endpoint that grants a permission scope. A
  future remote surface would need explicit authentication and a separate
  security review.
- **Background state is token-free.** `serve --background` writes only
  pid/host/port/url/timestamps/log path to `core.runtime_dir`. `serve stop`
  first verifies that the recorded loopback dashboard answers; a stale or
  unresponsive PID is not killed. The page token remains in the served HTML
  only.

## 14. Local MCP Server (`greatsage mcp`)

The MCP server is another client of the tool pipeline, not another authority:

- **Transport only.** `greatsage/mcp/` maps MCP `tools/list` and `tools/call`
  to the existing `ToolRegistry` and `ToolService.execute`; it contains no
  direct tool invocation and no policy logic of its own.
- **Explicit allowlist.** Only `mcp.allowed_tools` is advertised and callable.
  The default surface is read-only. Unlisted tools are unknown to the client;
  a crafted name cannot reach the registry.
- **Namespaced names.** MCP names are `greatsage_<tool_id>` with dots replaced
  by underscores. The server resolves them through its private catalog.
- **Fail closed on approval.** The stdio server installs no approval provider.
  An `ASK` decision is denied, `critical` remains denied in every mode, and
  adding a write/shell/gui tool to the allowlist does not bypass policy.
- **Local stdio only.** There is no network listener, no remote MCP endpoint,
  and no token to leak. Stdout is protocol-only; logs go to stderr/file.
- **Audited.** Every call produces the normal `TOOL_*` events with
  `source="mcp"` and a per-server session id; argument values/secrets are not
  published.
- **Normal chat is tool-free.** `greatsage chat` constructs `AIRequest` with
  `tools=None` and never consults the MCP server or ToolService. MCP is for
  coding/agent clients; conversation remains conversation. The explicit
  `chat --always-on --act` opt-in routes the utterance through `AgentService`
  and a spoken approval gate instead; the chat `AIRequest` still has no
  tools. The dashboard Chat view uses the same tool-free contract with
  `metadata.source="chat"`. If chat is routed through OpenCode, the provider creates the
  OpenCode session with a deny-all permission ruleset so neither OpenCode's
  native tools nor MCP tools can execute.
- **No automatic tool grant.** Configuring an MCP client does not grant it
  Great Sage authority. The security layer still decides each call.

## 15. Skills and Standing-Watch Schedules

- **Skills are data, not authority.** A `Skill` declares typed parameters and
  ordered tool steps; it cannot execute a tool itself. Every step runs via
  `SkillsService` → `TaskService` → `ToolService.execute` with the full
  policy/approval/audit pipeline. `critical` tools and `max_risk: critical`
  are refused; every step's declared tool risk must be ≤ the skill cap.
- **Parameter values are not published.** Events, plan metadata, errors, and
  summaries carry ids/counts/state only; compiled step arguments exist only
  in the task record (same as plan/task execution) and remain path-checked
  and secret-argument-checked by policy. Rendered arguments still pass the
  normal validator and hooks.
- **Promotion never adds authority.** `skills propose` is read-only over
  metadata-only run history (ordered tool ids/counts) and saves nothing;
  draft parameters are values the operator supplies at evaluation, never
  recovered arguments. `skills evaluate` runs through
  `TaskService` → `ToolService.execute` with the normal `ASK` gate;
  `--approve` is scoped to that one evaluation task, `critical` remains
  denied, and stored evidence carries step success/duration/redacted
  error/state only (no parameter values, arguments, or outputs). Free-text
  acceptance criteria are display-only. `skills rollback` restores the skill
  definition, not side effects already performed by earlier runs.
- **No standing approval on schedules.** Scheduler payloads containing
  `approved`/`approval` are rejected. Agent watch jobs run with
  `DeterministicApprovalProvider(DENIED)`; skill and tool jobs run with no
  approval provider. Any `ASK` decision fails closed; `critical` stays
  denied. A scheduled run can never accumulate or remember a grant.
- **Tool allowlists only tighten.** `ToolRequest.allowed_tools` is checked in
  `SecurityPolicy.evaluate` before the risk matrix: an unlisted tool is
  denied even when `safe`; an empty allowlist denies everything. For skill
  schedules the handler also verifies the skill's step tools are a subset of
  the allowlist before running.
- **Quiet hours are not authorization.** They only skip due runs (left due)
  during the configured local-time window; all limits and approvals remain
  in force when the run executes.
- **Bounded storage.** Skills live in a schema-versioned SQLite file; newer
  schemas are refused without touching the file and corrupt databases are
  kept as-is. `max_steps` (ceiling 25) and `max_skills` (ceiling 500) are
  enforced from validated configuration.

## 16. Interactive Code Terminal (`greatsage code`)

The code terminal is a presentation front end, not a new authority:

- **No direct execution path.** Each plain prompt becomes a
  `DelegationRequest` and runs through `DelegationService` →
  `DelegationManager` → `SecurityPolicy` → executor. The terminal never calls
  `ToolService`, MCP, or an executor tool itself.
- **Approvals stay one-shot.** `ASK`-level executor permissions open a modal
  `PERMISSION GATE` card (tool, executor `request` summary, risk, reason,
  redacted details preview) with focus defaulting to Reject. Only an explicit
  `y`/`yes` or the Approve once button approves that single pending request;
  `n`, Esc, Enter on the default Reject button, and every other answer deny.
  Unknown keys leave the gate open, EOF/timeout deny, and Ctrl+C dismisses it
  as denied and requests delegation cancellation. There is no "always allow",
  no remembered grant, and `critical` tools never reach approval.
- **Executor descriptions are display text, not authority.** The permission
  event's message is redacted and bounded (200 characters) when it becomes
  the approval's `request` summary; the broker re-redacts, collapses
  whitespace, and bounds it to 400 characters for presenters. It is shown on
  the approval card and in the plain/CLI approval output only — it is never
  published in events or logs and cannot alter the policy decision.
- **Multiple permissions are independent.** Each delegated permission gets a
  distinct approval request id, so a second permission in the same task is a
  fresh decision rather than a stale/decided id; a denial is still fed back
  to the executor as denied.
- **Workspace is scoped.** The default workspace is the current directory
  (or `--workspace`); `DelegationManager` revalidates it against allowed/
  denied roots and protected paths. A workspace outside approved roots asks
  for approval, and a saved workspace is revalidated on resume.
- **Model/provider switches grant nothing.** `--provider`/`--model` and the
  slash commands only select which registered delegation provider/session
  model is used; permissions, path policy, and limits are unchanged.
- **Transcripts are local-only.** `core.data_dir/sage-code.db` stores
  bounded user/assistant/notice messages and metadata with secret-redacted
  one-line titles. It is never read by memory or the agent loop, is written
  only by the interactive terminal, and a corrupt/newer-schema file is kept
  as-is (RAM-only fallback). Prompts and model output are never published in
  events or logs.
- **Untrusted output is sanitized.** Executor summaries, progress, errors,
  and diffs pass through control-character stripping, secret redaction, and
  display bounds before rendering; ANSI color is limited to fixed chrome. The
  full-screen Textual app is presentation only: a worker thread runs the
  existing `CodeTerminal`, structured view events arrive on the UI thread,
  and widgets render already-redacted/bounded text, selectable Markdown
  (links are display-only and never auto-opened), and modal approval buttons.
  Ctrl+C copies only the operator's current selection to the local terminal
  clipboard (OSC 52 via Textual), clears the transcript highlight, and shows
  a character-count notice; with no selection it cancels or quits as before.
  Textual restores the terminal on exit; the app adds no parser, tool path,
  approval authority, or persisted state. The line-oriented fallback uses the
  same logic and security pipeline.
