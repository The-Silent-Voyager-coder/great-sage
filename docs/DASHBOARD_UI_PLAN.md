# Dashboard UI Plan & Progress

> Working plan for the browser control plane (`greatsage serve`).
> Branch: `feat/glass-observatory` · Phases 1–7 merged (PR #37–#47) ·
> Phase 8 implemented on the branch (pending final merge to `main`).
> Last updated: 2026-12-17.

Legend: `[x]` done · `[~]` in progress · `[ ]` not started · `[!]` needs a decision.

## Phase 1 — Shell + Overview (merged)

### Foundation

- [x] Create `feat/dashboard-overview` from `main`.
- [x] Split the dashboard into markup (`control/web.py`) and CSS/JS assets (`control/web_styles.py`, `control/web_script.py`).
- [x] Confirm the split renders byte-identical HTML to the previous dashboard.
- [x] Existing control-plane template tests pass after the split.

### Backend

- [x] Add read-only `memory`, `workspace`, and `delegation` summaries to `/api/state`.
- [x] Reuse `HudService` rather than adding new read paths.
- [x] Cache overview data briefly so 1-second polling does not hammer SQLite.
- [x] Add tests for the new `/api/state` fields and failure isolation.

### Shell and navigation

- [x] Add a sidebar/top navigation shell with sections:
      Overview, Agent, Plans, Tasks, Approvals, Memory, System.
- [x] Keep every existing action reachable after the layout change.
- [x] Add an Overview landing view with summary cards:
      health, current run, pending approvals, memory, workspace, delegation,
      plans, tasks.
- [x] Add quick actions: start an agent run, review approvals, open memory.
- [x] Add a theme toggle (dark/light) with `localStorage` persistence.
- [x] Make the layout responsive (sidebar collapses on narrow screens).
- [x] Add accessible landmarks, focus styles, skip link, and `aria-live`
      for run state.

### Data and behavior

- [x] Render memory stats (total, by type, FTS, expired/deleted).
- [x] Render workspace count and latest workspace.
- [x] Render delegation count/status (or an honest unavailable/disabled note).
- [x] Pause polling while the tab is hidden.
- [x] Avoid re-fetching open detail panels every second.
- [x] Keep the 8-second transient error behavior for action errors.

### Verification

- [x] Update template tests for the new shell, nav, and overview IDs.
- [x] Add a control-plane server test asserting overview data in `/api/state`.
- [x] Run `pytest tests/unit/control tests/integration/test_cli_serve.py`.
- [x] Run the full suite (`pytest -o addopts="" -q`).
- [x] Run `ruff check greatsage tests`, `mypy greatsage`, `pip check`.
- [x] Smoke-test the `greatsage serve` page and `/api/state` against a real runtime.
- [x] Visual browser check at 1280px and 375px widths.
- [x] Update `docs/INTERFACES.md` section 13 and `README.md` if the surface changes.
- [x] Commit, push, and open PR #37.
- [x] Wait for green CI, merge, return to `main` (PR #37, 2026-12-10).

### Phase 1 acceptance criteria

- [x] The dashboard has one clear navigation shell and an Overview landing page.
- [x] Overview shows live health, current run, approvals, memory, workspace,
      delegation, plans, and tasks.
- [x] All previous agent/plan/task/approval actions still work.
- [x] No new execution path, tool bypass, or approval authority is introduced.
- [x] Loopback-only, token-gated, Host-checked behavior is unchanged.
- [x] No external assets, CDNs, or build step are required.

## Phase 2 — Agent + Approvals

- [x] Live run timeline (steps, tool calls, approval gates, completion) from a
      bounded, metadata-only event feed (`run.timeline` in `/api/state`).
- [x] Approval inbox grouped by run, with risk explanation and redacted previews.
- [x] Run history filters/search; final answer for the current/last run.
- [x] Provider/model shown for the current/last run.
- [ ] Token/context usage display — the local provider does not report usage
      yet, so nothing is fabricated.
- [x] Incremental polling: identical snapshots skip rendering and timeline
      entries append by sequence; SSE is not needed for the 1-second poll.
- [x] Cancel and re-run-prompt controls that preserve the existing gates;
      a denied action is never retried automatically.

## Phase 3 — Plans + Tasks + Workspace

- [x] Create-plan wizard: goal → deterministic draft → review → approve → run
      (`POST /api/plans`, plan form in the Plans view).
- [x] Workspace scan/browse and recent-workspace list (System view;
      `GET /api/workspaces`, `POST /api/workspaces/scan`).
- [~] Plan detail shows steps, dependencies, risk, and redacted argument
      previews; a graphical step-graph rendering is still a polish item.
- [x] Task timeline merges plan steps with per-step results, durations,
      errors, and artifacts; resume/cancel stay explicit human actions.
- [ ] Filters, search, and pagination for plans/tasks.

### Phase 3 verification

- [x] Control-plane tests cover plan creation, workspace scan/list, and the
      merged task timeline (`tests/unit/control/test_control_server.py`).
- [x] Real-runtime smoke: scan → create draft → approve → run → timeline shows
      2/2 completed steps.
- [x] Full suite green (1,469 passed, 3 skipped); ruff, mypy, and pip check
      clean.
- [x] Visual QA at 1280px and 375px (no horizontal overflow).

## Phase 4 — Memory

- [x] Deliberate `memory add` CLI path — PR #39 merged (`--text`, type/source/
      provenance/confidence/session/expiry, hidden content by default).
- [x] Browse/search/filter memories (metadata-only list; type filter; literal
      search; semantic toggle when local embeddings are configured).
- [x] Reveal content only on an explicit action; edit content; delete with an
      explicit confirmation.
- [ ] Reindex action from the UI (CLI `memory reindex` exists).
- [x] Privacy notice; no automatic conversation storage.

### Phase 4 verification

- [x] Control-plane tests cover metadata-only lists, explicit reveal, add,
      update, and confirm-gated delete.
- [x] Found and fixed a real FTS bug during the smoke: searching with a
      `source` filter failed with `ambiguous column name: source` (filter
      clauses now qualify `memories.*`; regression test added).
- [x] Real-runtime smoke: add → search + source filter → reveal → update →
      confirm delete → 404.
- [x] Full suite green (1,473 passed, 3 skipped); ruff, mypy, and pip
      check clean.
- [x] Visual QA at 1280px and 375px.

## Phase 5 — Activity + System

- [x] Audit tail/search view (`GET /api/activity`; free-text search plus
      event/source filters).
- [x] Event/activity feed with filters. The audit log is the durable event
      store — every bus event is appended there — so the feed reads it rather
      than introducing a second history.
- [x] Log viewer with bounded tail (`GET /api/logs`; level filter, raw-line
      fallback, newest first).
- [x] Tools catalog and recent tool executions (redacted; `GET /api/tools`).
- [x] System info: CPU/RAM/GPU/VRAM, providers, models, storage
      (`GET /api/system`).
- [x] Read-only configuration summary with secrets redacted.

### Phase 5 verification

- [x] Control-plane tests cover audit search/filtering, redaction, missing
      audit/log files, malformed log lines, the tool catalog without schemas,
      and the system/config summary (`tests/unit/control/test_control_server.py`).
- [x] Real-runtime smoke: activity feed (50 entries), log tail (100 entries),
      tool catalog (registered tools, recent `Tool*` events), and system data
      (RTX 4050 Laptop GPU, 15.61 GiB RAM, local/NIM/OpenCode provider states,
      effective config with no secret values).
- [x] Visual QA at 1280px and 375px: no horizontal overflow, badges stay on
      one line, activity and log lists scroll inside their panels.
- [x] Full suite green (1,478 passed, 3 skipped); ruff, mypy, and pip check
      clean.

## Phase 6 — Voice / Vision / Delegation / Scheduler / Telegram

- [x] Fix `vision.capture`/`vision.locate` risk: now `medium`/ASK-gated,
      matching `docs/SECURITY_MODEL.md` §11 (PR #38).
- [~] Voice panel: health, explicit text transcript (mock STT only), TTS test.
      Microphone capture and model warmup stay CLI-only (`voice listen
      --audio-path`, `voice warmup`) because both are sensors/heavy actions.
- [x] Vision panel: health plus recent capture metadata. The dashboard never
      captures the screen; capture remains CLI/agent ASK-gated.
- [~] Delegation panel: health, task list, and cancel shipped. Starting a
      delegation still needs a scoped permission design, so it stays CLI-only.
- [x] Scheduler panel: list plus an explicit, confirm-gated one-pass tick, with
      clear “no daemon” wording. Tool schedules still pass the security
      pipeline; ASK-level calls fail closed.
- [x] Telegram panel: health and allowlist count; listening stays manual and
      the token is never displayed or returned.

### Phase 6 verification

- [x] Control-plane tests cover the service snapshot, explicit voice
      transcription/synthesis, confirm-gated scheduler ticks, and delegation
      cancellation (`tests/unit/control/test_control_server.py`).
- [x] Real-runtime smoke: voice `faster-whisper`/`piper` healthy with 10 recent
      transcripts, vision `gdi`/`ollama` healthy with 8 captures, scheduler
      healthy with no schedules, delegation/Telegram disabled, TTS produced a
      66 KB WAV, and a tick without `{"confirm": true}` was refused.
- [x] Visual QA at 1280px and 375px: no horizontal overflow; health badges,
      transcript/capture metadata, and the voice test forms render cleanly.
- [x] Full suite green (1,482 passed, 3 skipped); ruff, mypy, and pip check
      clean.

## Phase 7 — Polish

- [x] Accessibility audit: skip link, `:focus-visible` rings, `aria-current`
      nav state, `aria-live` toast, labelled controls, no-JavaScript fallback,
      and heading focus after keyboard navigation. Reduced motion was already
      covered.
- [x] Mobile layout pass and touch targets (44 px minimum on coarse pointers).
- [x] Performance pass: open run/plan/task details refetch at most every four
      seconds instead of on every one-second state poll; lists stay bounded
      (50–200 rows), so virtualized rendering is unnecessary.
- [x] Empty/loading/error state review: disabled subsystems render DISABLED;
      unavailable lists explain the subsystem instead of claiming no data.
- [x] Documentation: [`docs/DASHBOARD.md`](DASHBOARD.md) covers startup, views,
      workflows, safety boundaries, accessibility, and troubleshooting.

### Phase 7 verification

- [x] Visual QA at 1280px, 768px, and 375px: no horizontal overflow
      (`scrollWidth == innerWidth`), keyboard navigation moves focus to the
      view heading without a stray outline, and coarse-pointer controls render
      at 44 px.
- [x] Contrast audit: every foreground/background pair in both themes is at
      least 5.10:1 (normal text target 4.5:1) — dark muted 6.78, light muted
      5.18, light warn 5.10, light accent 5.31, danger 5.65/6.55.
- [x] Full suite green (1,484 passed, 3 skipped); ruff, mypy, and pip check
      clean.

## Phase 8 — Observatory redesign (implemented, pending merge)

Visual direction: “Sage’s Observatory” — near-black green/teal atmosphere,
sage and old-gold accents, serif display type, layered glass, and an
astrolabe/constellation motif. Static HTML/CSS/vanilla JS only; no external
assets, build step, or new execution path.

- [x] Global skin: palette, display serif, glass panels with edge highlights,
      gold hairlines, and illuminated navigation.
- [x] Sidebar: circular GS sigil, spaced wordmark, a quiet observation quote,
      and the loopback/token/audited footer.
- [x] Overview hero: time-aware greeting, health sentence, last-action /
      overall / components meta line, and a live astrolabe with six subsystem
      labels and a status arc.
- [x] Real wiring: hero and astrolabe state come from `/api/state`; polling,
      actions, approvals, and security boundaries are unchanged.
- [x] Responsive pass: astrolabe reorders above the greeting at phone width;
      the sidebar quote is hidden on compact layouts; no horizontal overflow.
- [x] Template tests cover the hero, astrolabe, sidebar quote, and greeting.
- [x] Grouped navigation (Observe / Operate / Know / System) and branded view
      headers across all nine views.
- [x] Port the same visual language to the other eight views:
      - Activity: matching audit/log panels with bounded scroll regions.
      - Services: live health cards, explicit sensor and no-daemon notes.
      - Agent: balanced command / run-state / history columns, scrollable runs.
      - Plans and Tasks: ledger lists with sticky detail panes.
      - Approvals: pending queue plus a plain-language gate guide.
      - Memory: stats, ledger list, and deliberate-save form kept intact.
      - System: component grid, scrollable tools/configuration, shared panels.
- [ ] Add screenshot-based visual regression checks for both themes.
- [ ] Final visual review, then merge to `main`.

### Phase 8 verification (current)

- [x] Full suite green (1,519 passed, 3 skipped).
- [x] `ruff check greatsage tests`, `mypy greatsage`, `pip check` clean.
- [x] Visual QA at 1280px dark/light, 768px dark, and 390px dark; no
      horizontal overflow.
- [x] Inline dashboard script passes `node --check`.

## Control-plane maturity additions (2026-12-17)

- [x] Agent run list/detail show bounded provider-reported token usage
      (`prompt_tokens`/`completion_tokens`/`total_tokens`) and ordered
      `tool_ids` (tool ids only; no arguments, prompts, or output text).
- [x] Memory view shows local embedding status (`embeddings_enabled` /
      `embedding_model`); `POST /api/memories/reindex` requires
      `{"confirm": true}`, returns metadata-only counts, and maps validation
      errors to clean messages.
- [x] System config summary shows the `skills` subsection (enabled flag,
      step/skill ceilings).
- [x] Tests cover the new views, reindex confirmation/errors, and dashboard
      inline script syntax (`node --check`).

## Dashboard chat (2026-12-17)

- [x] Tool-free Chat view in the Observatory shell (Operate group + Talk to
      Sage quick action): saved conversation list, multi-turn thread,
      composer, loading/error states, new chat/refresh, and explicit
      confirmation for deleting one conversation or clearing history.
- [x] `ControlChat` reuses the local `sage-chat.db` store lazily and falls
      back to a bounded in-memory store when history is corrupt/unavailable
      (the file is kept as-is); requests carry `tools=None` and
      `metadata.source="chat"` and never touch ToolService, MCP, agents, or
      memory.
- [x] Token-gated loopback routes: `GET /api/chat/sessions`,
      `GET /api/chat/sessions/<id>`, `POST /api/chat`,
      `POST /api/chat/sessions/<id>/delete`, `POST /api/chat/clear`; delete
      and clear require `{"confirm": true}`, and one reply generates at a
      time (`409` for concurrent send/history changes).
- [x] Tests cover tool-free requests, shared history reload, validation,
      failed-generation turn retention, RAM fallback, mid-exchange database
      failure, bounded history/context, busy/delete/clear confirmation,
      server auth/status mapping, and dashboard markup/client script checks.

## Separate workstreams (not in Phase 1)

- [x] Memory write path (CLI + API + UI) — PRs #39 and #43.
- [ ] Delegation start command and UI — see Phase 6.
- [ ] Background scheduler/Telegram execution (no daemon today).
- [x] Durable event/activity store — the append-only audit log already
      receives every bus event; the Activity view reads it (PR #44).
- [ ] Backup/archive service (Google Drive policy is docs-only today).
- [x] Session persistence and resume — `greatsage chat` and the dashboard
      Chat view store local transcripts (`sage-chat.db`); the CLI supports
      `--resume`, `--history`, `--show`, `--forget`, and `--clear-history`.
      It is never read as memory.
- [ ] Structured output implementation and token/context budgets.
- [ ] Real acoustic wake-word model (current wake check is transcript-based).
