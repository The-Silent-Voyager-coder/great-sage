"""Dashboard template: subsystem health, error surfacing, and failure summaries."""

from __future__ import annotations

from greatsage.control.web import INDEX_HTML


def test_dashboard_has_navigation_shell_and_overview() -> None:
    for view in (
        "overview",
        "activity",
        "services",
        "chat",
        "agent",
        "plans",
        "tasks",
        "approvals",
        "memory",
        "system",
    ):
        assert f'id="view-{view}"' in INDEX_HTML
        assert f'data-view="{view}"' in INDEX_HTML
    for target in (
        "ov-health",
        "ov-run",
        "ov-approvals",
        "ov-memory",
        "ov-workspace",
        "ov-delegation",
        "ov-plans",
        "ov-tasks",
        "memory-stats",
        "theme-toggle",
    ):
        assert f'id="{target}"' in INDEX_HTML
    assert "renderOverview(state);" in INDEX_HTML
    assert "renderMemoryView(state);" in INDEX_HTML
    assert 'sectionData(state, "memory")' in INDEX_HTML
    assert 'sectionData(state, "workspace")' in INDEX_HTML
    assert 'sectionData(state, "delegation")' in INDEX_HTML
    assert "showView(location.hash" in INDEX_HTML


def test_dashboard_observatory_overview_shell() -> None:
    assert 'class="hero"' in INDEX_HTML
    for target in ("hero-summary", "hero-last", "hero-health", "hero-components"):
        assert f'id="{target}"' in INDEX_HTML
    assert 'id="greeting"' in INDEX_HTML
    assert "hour < 12" in INDEX_HTML
    assert 'id="astrolabe"' in INDEX_HTML
    assert 'role="img"' in INDEX_HTML
    assert 'aria-label="Great Sage subsystem constellation"' in INDEX_HTML
    assert 'class="sidebar-quote"' in INDEX_HTML
    assert "The Sage does not hurry, yet everything is accomplished." in INDEX_HTML
    assert 'setText("hero-last"' in INDEX_HTML
    assert 'setText("astro-health"' in INDEX_HTML
    assert '"astrolabe " + badgeClass(overall)' in INDEX_HTML
    assert "--display:" in INDEX_HTML
    assert "--gold:" in INDEX_HTML
    assert ".hero h2:focus" in INDEX_HTML


def test_dashboard_observatory_view_system() -> None:
    assert INDEX_HTML.count('class="nav-group"') == 4
    for group in ("Observe", "Operate", "Know", "System"):
        assert f'class="nav-label">{group}</div>' in INDEX_HTML
    for name in (
        "ACTIVITY", "SERVICES", "AGENT", "PLANS", "TASKS",
        "APPROVALS", "MEMORY", "SYSTEM",
    ):
        assert f"THE SAGE'S OBSERVATORY · {name}" in INDEX_HTML
    assert 'class="agent-grid"' in INDEX_HTML
    assert 'class="ledger-grid"' in INDEX_HTML
    assert 'class="approvals-grid"' in INDEX_HTML
    assert 'class="ledger-scroll"' in INDEX_HTML
    assert "runNode.className" in INDEX_HTML


def test_dashboard_agent_view_has_timeline_and_run_filters() -> None:
    for target in (
        "timeline", "run-search", "run-state-filter", "runs-note", "retry",
        "memory-reindex",
    ):
        assert f'id="{target}"' in INDEX_HTML
    assert "function renderTimeline(run)" in INDEX_HTML
    assert "function runTokenSummary(run)" in INDEX_HTML
    assert "function filteredRuns()" in INDEX_HTML
    assert "No runs match the current filter." in INDEX_HTML
    assert '"Run " + taskId' in INDEX_HTML
    assert "renderTimeline(run);" in INDEX_HTML
    assert "requestSubmit()" in INDEX_HTML
    assert "/api/memories/reindex" in INDEX_HTML
    assert "function runTokenSummary(run)" in INDEX_HTML


def test_dashboard_skips_identical_state_renders() -> None:
    assert "const signature = JSON.stringify(state);" in INDEX_HTML
    assert "if (signature === lastStateSignature) return;" in INDEX_HTML


def test_dashboard_renders_subsystem_health_and_pending_badge() -> None:
    assert 'id="subsystems"' in INDEX_HTML
    assert 'id="approvals-count"' in INDEX_HTML
    assert "renderSubsystems(state);" in INDEX_HTML
    assert '"agent", "planning", "task"' in INDEX_HTML
    assert "approvalsBadge.hidden = pending === 0" in INDEX_HTML


def test_dashboard_approval_cards_show_request_description() -> None:
    assert "if (item.description) {" in INDEX_HTML
    assert 'card.appendChild(text("div", item.description, "muted"));' in INDEX_HTML


def test_dashboard_errors_are_transient_and_do_not_stick() -> None:
    assert "function showError(message)" in INDEX_HTML
    assert "clearTimeout(errorTimer)" in INDEX_HTML
    assert "}, 8000);" in INDEX_HTML
    assert '$("run-error").textContent = err.message' not in INDEX_HTML
    assert 'if (run.error) $("run-error").textContent = run.error;' not in INDEX_HTML
    assert "renderResult(run.result, run.kind, run.error);" in INDEX_HTML


def test_dashboard_empty_lists_explain_unavailable_subsystems() -> None:
    assert "Agent history unavailable." in INDEX_HTML
    assert "Planning unavailable." in INDEX_HTML
    assert "Task subsystem unavailable." in INDEX_HTML


def test_dashboard_lists_show_failure_summaries() -> None:
    assert "if (run.error) {" in INDEX_HTML
    assert "String(run.error).slice(0, 160)" in INDEX_HTML
    assert "String(task.error).slice(0, 160)" in INDEX_HTML
    assert '" steps | failed " + (task.failed_steps || 0)' in INDEX_HTML


def test_dashboard_result_panel_surfaces_execution_errors() -> None:
    assert "function renderResult(result, kind, error)" in INDEX_HTML
    assert "if (error && error !== result.error)" in INDEX_HTML


def test_dashboard_accessibility_and_local_only_assets() -> None:
    assert 'class="skip-link"' in INDEX_HTML
    assert "<noscript>" in INDEX_HTML
    assert 'lang="en"' in INDEX_HTML
    assert 'aria-live="polite"' in INDEX_HTML
    assert "@media (prefers-reduced-motion: reduce)" in INDEX_HTML
    assert ":focus-visible" in INDEX_HTML
    assert "@media (pointer: coarse)" in INDEX_HTML
    assert "heading.focus({preventScroll: true});" in INDEX_HTML
    assert "http://" not in INDEX_HTML
    assert "https://" not in INDEX_HTML


def test_dashboard_throttles_open_detail_refetches() -> None:
    assert "DETAIL_REFRESH_MS = 4000" in INDEX_HTML
    for name in ("lastRunDetailAt", "lastPlanDetailAt", "lastTaskDetailAt"):
        assert f"Date.now() - {name} > DETAIL_REFRESH_MS" in INDEX_HTML


def test_dashboard_chat_view_is_local_tool_free_and_confirmed() -> None:
    assert 'data-view="chat"' in INDEX_HTML
    assert '<button class="nav-item" type="button" data-view="chat">Chat</button>' in INDEX_HTML
    assert "OBSERVATORY \u00b7 CHAT" in INDEX_HTML
    for target in (
        "quick-chat",
        "chat-title",
        "chat-meta",
        "chat-history-note",
        "chat-sessions",
        "chat-clear",
        "chat-new",
        "chat-refresh",
        "chat-messages",
        "chat-form",
        "chat-input",
        "chat-send",
        "chat-note",
    ):
        assert f'id="{target}"' in INDEX_HTML
    assert "Conversation only" in INDEX_HTML
    assert "No tools are attached to this conversation." in INDEX_HTML
    assert "Saved locally in sage-chat.db. Never memory." in INDEX_HTML

    assert "function renderChat()" in INDEX_HTML
    assert "function renderChatSessions()" in INDEX_HTML
    assert "function fetchChatSession(id)" in INDEX_HTML
    assert 'api("/api/chat/sessions")' in INDEX_HTML
    assert 'api("/api/chat/sessions/" + encodeURIComponent(id))' in INDEX_HTML
    assert 'api("/api/chat", {' in INDEX_HTML
    assert '"/api/chat/sessions/" + encodeURIComponent(session.id) + "/delete"' in INDEX_HTML
    assert 'api("/api/chat/clear", {' in INDEX_HTML
    assert "JSON.stringify({confirm: true})" in INDEX_HTML
    assert "Delete saved conversation" in INDEX_HTML
    assert "Clear all saved conversations from this machine?" in INDEX_HTML
    assert "chatSessions = data.sessions || [];" in INDEX_HTML
    assert "chatMessages = data.messages || [];" in INDEX_HTML
    assert "innerHTML" not in INDEX_HTML
