# Dashboard Guide

The dashboard is Great Sage's local front door: a loopback-only browser
surface for chat, health, agent runs, plans, tasks, approvals, memory,
activity, services, and system information. It is a **presentation and control
surface** over the existing services — not a second execution path.

## 1. Start and stop

```powershell
# foreground (Ctrl+C stops it)
greatsage serve

# detached
greatsage serve --background
greatsage serve status
greatsage serve stop
```

Open `http://127.0.0.1:8765/` (the port is configurable with `--port`). The
page is served only to loopback; non-loopback binds are refused. Each server
process generates a per-page token that every API call must carry, so the
dashboard URL alone is not authority.

## 2. Views

| View | What it shows | What it can do |
|---|---|---|
| **Overview** | overall health, current/last run, pending approvals, memory, workspace, delegation, plans, tasks | quick links only |
| **Activity** | audit feed (search, event, source filters) and bounded runtime log (level filter) | refresh only |
| **Services** | voice, vision, delegation, scheduler, Telegram health plus bounded metadata | text transcript/TTS tests, scheduler tick, delegation cancel |
| **Chat** | saved local conversation list, multi-turn message thread, composer, history availability notice | start a new chat, send tool-free messages, delete one conversation or clear history with confirmation |
| **Agent** | bounded agent run form, live timeline, grouped approvals, run history and filters | start a run, cancel, approve/reject |
| **Plans** | deterministic draft plans, steps, risk, redacted argument previews | create a draft, approve, run |
| **Tasks** | task history, merged step timeline (status, duration, redacted errors) | cancel, resume with explicit approval |
| **Approvals** | only currently pending tool calls, with risk, redacted request summary, and redacted preview | approve or reject once |
| **Memory** | metadata-only list/search with type filter and semantic toggle | reveal, edit, add deliberately, delete with confirmation |
| **System** | component/subsystem health, hardware, providers/models, tools, effective configuration, workspaces | refresh, scan a workspace |

The shell uses the Observatory design language: a sage/gold palette, serif
display type, layered glass panels, and a dark/light toggle. Navigation is
grouped into **Observe** (Overview, Activity, Services), **Operate** (Chat,
Agent, Plans, Tasks, Approvals), **Know** (Memory), and **System**. The
Overview astrolabe mirrors overall health; the other views use the same panel
rules, ledger lists, and sticky detail panes.

## 3. The normal workflows

**Talk with Sage.** Open Chat (or use *Talk to Sage* on Overview), type a
message, and press Enter (Shift+Enter adds a new line). Replies use the
configured AI provider with no tools attached, no agent run, no MCP server,
and no automatic memory write. Conversations are stored locally in
`sage-chat.db`; select a saved conversation to reopen it, start a new chat,
or delete/clear history through an explicit browser confirmation. If history
storage fails, the view reports that it is RAM-only instead of breaking chat.

**Ask the agent.** Open Agent, describe the outcome, optionally set provider,
model, or a step limit, and start. `ASK`-level tools pause the run until you
decide in Approvals. A denial is returned to the model as a failed result; it
is never auto-approved or retried. Run history stores metadata only — no
prompts or model output.

**Plan, approve, run.** Plans view → enter a goal → create a deterministic
draft. Review the steps and redacted argument previews, approve the plan to
make it READY, then run it. Task steps execute only through the existing tool
security pipeline.

**Remember something.** Memory view → add content deliberately. Lists never
include stored content; select a memory and use *Reveal content* to see it.
Deletion requires confirmation and is a soft delete.

**Inspect activity.** Activity reads the append-only audit log, which receives
every runtime event, so it is the durable activity feed. Runtime logs are a
bounded tail; malformed lines are shown as redacted raw records.

**Check services.** Services reports health only for voice/vision and bounded
metadata for delegation/scheduler/Telegram. The voice text test works with the
mock STT engine; real STT engines need an audio file, which stays in the CLI
(`greatsage voice listen --audio-path`). TTS synthesizes locally and returns
metadata only. Scheduler ticks require confirmation and remain manual — there
is no daemon. Delegation can be cancelled but not started from the dashboard.

## 4. Safety boundaries

- **Loopback + token.** Requests must target the bound loopback host and carry
  the page token; there is no CORS, no remote bind, and no endpoint that grants
  a permission scope.
- **No direct tools.** Every tool execution — agent, plan/task, scheduler —
  crosses `ToolService.execute` (policy, path checks, approval, audit). The
  dashboard cannot call a tool directly, and Chat is tool-free by contract
  (`AIRequest.tools=None`, no ToolService/MCP/approval path). Agent runs and
  Chat are separate: tool use requires the Agent view or an MCP client.
- **Approvals are pending-only.** Stale request ids are rejected, request
  summaries and argument previews are redacted and bounded, and critical tools
  remain denied.
- **Sensors stay explicit.** The dashboard never opens the microphone and
  never captures the screen. Vision capture remains an ASK-gated CLI/agent
  action.
- **Memory content is hidden by default.** Lists are metadata-only; content
  appears only after an explicit reveal. No conversation is stored
  automatically.
- **Configuration summary has no secrets.** It shows public settings and paths
  only; secret values and secret environment variables are never returned.
- **Service metadata is bounded and redacted.** Transcripts, captures,
  delegation tasks, schedule summaries, and logs are capped and re-redacted on
  read.

## 5. Accessibility

The page includes a skip link, visible `:focus-visible` rings, `aria-current`
navigation state, an `aria-live` toast, labelled form controls, a no-JavaScript
fallback, and a reduced-motion media query. Touch devices get 44 px minimum
controls. Lists are bounded (50–200 rows), so no virtualized rendering is
needed; open detail views refetch at most every four seconds instead of on
every one-second poll.

## 6. Troubleshooting

| Symptom | Check |
|---|---|
| Port already in use | `greatsage serve --port 8766` or stop the other process |
| Background status says stale/unresponsive | `greatsage serve status`, then `greatsage serve stop`; a stale PID is not killed blindly |
| Health shows "checking" briefly | initial health probes; the next poll updates it |
| A subsystem is disabled | its panel shows DISABLED with the service's own detail text |
| No run history / plans / tasks | the view explains when the subsystem is unavailable instead of claiming there is no data |
| Chat shows a RAM-only notice | `sage-chat.db` is corrupt, locked, or newer-schema; the file is kept as-is and chat continues without persistence |
| Chat says a reply is busy (`409`) | one dashboard chat reply generates at a time; wait for the current reply or refresh the page |
| Approval buttons disappeared | decisions are pending-only; a finished or stale request is rejected |

## 7. Related documentation

- [`docs/INTERFACES.md`](INTERFACES.md) §13 — HTTP endpoints and contracts.
- [`docs/SECURITY_MODEL.md`](SECURITY_MODEL.md) §13 — control-plane security.
- [`docs/AGENTS.md`](AGENTS.md) — agent loop, approvals, limits.
- [`docs/TOOLS.md`](TOOLS.md) — tool pipeline and risk model.
- [`docs/MEMORY.md`](MEMORY.md) — memory privacy and retrieval.
