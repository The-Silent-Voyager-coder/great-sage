# Dashboard UI Plan & Progress

> Working plan for the browser control plane (`greatsage serve`).
> Branch: `feat/dashboard-overview` | PR #37.
> Last updated: 2026-12-09.

Legend: `[x]` done · `[~]` in progress · `[ ]` not started · `[!]` needs a decision.

## Phase 1 — Shell + Overview (current PR)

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
- [ ] Visual browser check at 1280px and 375px widths.
- [x] Update `docs/INTERFACES.md` section 13 and `README.md` if the surface changes.
- [x] Commit, push, and open PR #37.
- [ ] Wait for green CI, merge, return to `main`.

### Phase 1 acceptance criteria

- [x] The dashboard has one clear navigation shell and an Overview landing page.
- [x] Overview shows live health, current run, approvals, memory, workspace,
      delegation, plans, and tasks.
- [x] All previous agent/plan/task/approval actions still work.
- [x] No new execution path, tool bypass, or approval authority is introduced.
- [x] Loopback-only, token-gated, Host-checked behavior is unchanged.
- [x] No external assets, CDNs, or build step are required.

## Phase 2 — Agent + Approvals

- [ ] Live run timeline (steps, tool calls, approval gates, completion).
- [ ] Approval inbox grouped by run, with risk explanation and redacted previews.
- [ ] Run history filters/search; final answer for the current/last run.
- [ ] Provider/model/token usage display (metadata only).
- [ ] Server-sent events or incremental polling; no full-page re-render.
- [ ] Cancel and retry controls that preserve the existing gates.

## Phase 3 — Plans + Tasks + Workspace

- [ ] Create-plan wizard (goal → preview → approve → run).
- [ ] Workspace scan/browse and recent-workspace list.
- [ ] Plan detail with step graph and verification evidence.
- [ ] Task timeline with step results, retries, resume, and cancel.
- [ ] Filters, search, and pagination for plans/tasks.

## Phase 4 — Memory

- [ ] Add a deliberate `memory add/remember` CLI/API path (none exists today).
- [ ] Browse/search/filter memories.
- [ ] Edit, delete, and reveal content with explicit confirmation.
- [ ] Semantic-search toggle and reindex action.
- [ ] Privacy notice; no automatic conversation storage.

## Phase 5 — Activity + System

- [ ] Audit tail/search view.
- [ ] Event/activity feed with filters.
- [ ] Log viewer with bounded tail.
- [ ] Tools catalog and recent tool executions (redacted).
- [ ] System info: CPU/RAM/GPU/VRAM, providers, models, storage.
- [ ] Read-only configuration summary with secrets redacted.

## Phase 6 — Voice / Vision / Delegation / Scheduler / Telegram

- [!] Fix `vision.capture`/`vision.locate` risk: currently `SAFE`/auto-allowed,
      while `docs/SECURITY_MODEL.md` §11 requires screen capture to be
      at least `ASK`-gated.
- [ ] Voice panel: health, warmup, mic test, ephemeral transcript, TTS test.
- [ ] Vision panel: health, explicit capture, describe/locate/compare.
- [ ] Delegation panel: start, monitor, permission queue, cancel; requires
      an explicit approval design.
- [ ] Scheduler panel: list/add/tick, with clear “no daemon” wording.
- [ ] Telegram panel: health/allowlist/listen status (never expose the token).

## Phase 7 — Polish

- [ ] Accessibility audit (keyboard, screen reader, contrast, reduced motion).
- [ ] Mobile layout pass and touch targets.
- [ ] Performance pass (virtualized lists, cached detail views).
- [ ] Empty/loading/error state review.
- [ ] Visual QA at 1280px, 768px, and 375px.
- [ ] Documentation and screenshots.

## Separate workstreams (not in Phase 1)

- [ ] Memory write path (CLI + API + UI) — see Phase 4.
- [ ] Delegation start command and UI — see Phase 6.
- [ ] Background scheduler/Telegram execution (no daemon today).
- [ ] Durable event/activity store (only logs + audit today).
- [ ] Backup/archive service (Google Drive policy is docs-only today).
- [ ] Session persistence and resume (chat history is RAM-only today).
- [ ] Structured output implementation and token/context budgets.
- [ ] Real acoustic wake-word model (current wake check is transcript-based).
