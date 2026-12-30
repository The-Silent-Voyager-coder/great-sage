"""Dashboard client script kept out of the markup module."""

from __future__ import annotations

SCRIPT = r"""    const token = document.querySelector('meta[name="greatsage-token"]').content;
    const $ = (id) => document.getElementById(id);
    let refreshing = false;
    let openRunId = null;
    let openPlanId = null;
    let openTaskId = null;
    let runActive = false;
    let errorTimer = null;
    let lastStateSignature = "";
    let latestRuns = [];
    let latestAgentHealth = {};
    let runFilter = "";
    let runStateFilter = "";
    let timelineTaskId = null;
    let timelineSeq = 0;
    let workspaces = [];
    let workspacesSignature = "";
    let activitySignature = "";
    let logsSignature = "";
    let systemSignature = "";
    let toolsSignature = "";
    const DETAIL_REFRESH_MS = 4000;
    let lastRunDetailAt = 0;
    let lastPlanDetailAt = 0;
    let lastTaskDetailAt = 0;
    let chatSessions = [];
    let chatSessionId = null;
    let chatMessages = [];
    let chatLoaded = false;
    let chatLoading = false;
    let chatSending = false;
    let chatHistoryAvailable = true;
    let chatHistoryDetail = "";

    function showError(message) {
      const node = $("run-error");
      const toast = $("toast");
      node.textContent = message || "";
      if (toast) {
        toast.textContent = message || "";
        toast.classList.toggle("show", Boolean(message));
      }
      if (errorTimer) clearTimeout(errorTimer);
      if (message) errorTimer = setTimeout(() => {
        node.textContent = "";
        if (toast) toast.classList.remove("show");
      }, 8000);
    }

    async function api(path, options = {}) {
      const headers = Object.assign(
        {"X-GreatSage-Token": token, "Content-Type": "application/json"},
        options.headers || {}
      );
      const response = await fetch(path, Object.assign({}, options, {headers}));
      let body = null;
      try { body = await response.json(); } catch (_) {}
      if (!response.ok) {
        const detail = body && (body.error || body.detail)
          ? (body.error || body.detail) : response.statusText;
        throw new Error(detail || ("HTTP " + response.status));
      }
      return body;
    }

    function text(tag, value, className) {
      const node = document.createElement(tag);
      if (value !== undefined && value !== null) node.textContent = String(value);
      if (className) node.className = className;
      return node;
    }

    function badgeClass(status) {
      const value = String(status || "").toLowerCase();
      if (["ready", "completed", "healthy"].includes(value)) return "healthy";
      if (["draft", "paused", "pending", "running", "degraded", "disabled"].includes(value)) {
        return "degraded";
      }
      return "unhealthy";
    }

    function setText(id, value) {
      const node = $(id);
      if (node) node.textContent = value === undefined || value === null ? "—" : String(value);
    }

    function setNote(id, value) {
      const node = $(id);
      if (node) node.textContent = value || "";
    }

    function statCard(label, value, note) {
      const card = text("article", null, "card stat");
      card.appendChild(text("div", label, "stat-label"));
      card.appendChild(text("div", value, "stat-value"));
      if (note) card.appendChild(text("div", note, "stat-note muted"));
      return card;
    }

    function sectionData(state, name) {
      const sections = (state && state.hud && state.hud.sections) || {};
      return sections[name] || {available: false, error: "not reported"};
    }

    function typeSummary(byType) {
      if (!byType || typeof byType !== "object") return "none";
      const parts = Object.keys(byType).map((key) => key + ": " + byType[key]);
      return parts.length ? parts.join(" · ") : "none";
    }

    function renderOverview(state) {
      const status = state.status || {};
      const overall = String(status.overall || "unknown").toUpperCase();
      setText("ov-health", overall);
      const healthNode = $("ov-health");
      if (healthNode) healthNode.className = "stat-value " + badgeClass(overall);
      const components = status.components || [];
      setNote("ov-health-note", components.length
        ? components.length + " component" + (components.length === 1 ? "" : "s") + " reporting"
        : (status.health_error || "No component health available."));
      setText("hero-health", overall);
      setText("hero-components", components.length
        ? components.length + " reporting"
        : "—");
      const hour = new Date().getHours();
      const greeting = hour < 12
        ? "Good morning,"
        : hour < 18
          ? "Good afternoon,"
          : "Good evening,";
      setText("greeting", greeting);
      setText("astro-health", overall);
      const astrolabe = $("astrolabe");
      if (astrolabe) astrolabe.className = "astrolabe " + badgeClass(overall);
      setNote("hero-summary", overall === "HEALTHY"
        ? "All systems are calm. The Sage is listening."
        : overall === "DEGRADED"
          ? "One instrument needs attention. The Sage is watching."
          : "An instrument is out of alignment. The Sage is waiting.");

      const run = state.run || {};
      const current = (state.agent && state.agent.current) || {};
      if (run.active && run.kind === "task") {
        setText("ov-run", "Task running");
        setNote("ov-run-note", "plan " + (run.plan_id || "-") + " · task " + (run.task_id || "-"));
      } else if (run.active) {
        setText("ov-run", "Agent running");
        setNote("ov-run-note", "steps " + (current.steps || 0) +
          " · tools " + (current.tool_calls || 0) +
          " · failed " + (current.failed_tool_calls || 0));
      } else if (run.result) {
        setText("ov-run", "Last run: " + (run.result.state || "unknown"));
        setNote("ov-run-note", "kind " + (run.kind || "-") + " · " +
          Math.round(run.result.duration_ms || 0) + " ms");
      } else if (run.error) {
        setText("ov-run", "Failed");
        setNote("ov-run-note", run.error);
      } else {
        setText("ov-run", "Idle");
        setNote("ov-run-note", "No active run.");
      }

      const pending = (run.approvals || []).length;
      setText("ov-approvals", pending);
      setNote("ov-approvals-note", pending
        ? "Waiting for your decision."
        : "Nothing pending.");

      const memory = sectionData(state, "memory");
      if (memory.available) {
        const data = memory.data || {};
        setText("ov-memory", data.total || 0);
        setNote("ov-memory-note", typeSummary(data.by_type) +
          (data.fts_enabled ? " · FTS on" : " · FTS off"));
      } else {
        setText("ov-memory", "—");
        setNote("ov-memory-note", memory.error || "Memory unavailable.");
      }

      const workspace = sectionData(state, "workspace");
      if (workspace.available) {
        const data = workspace.data || {};
        const items = data.workspaces || [];
        setText("ov-workspace", data.count || 0);
        setNote("ov-workspace-note", items.length
          ? (items[0].name || items[0].root || items[0].id || "latest workspace")
          : "No workspace scanned yet.");
      } else {
        setText("ov-workspace", "—");
        setNote("ov-workspace-note", workspace.error || "Workspace unavailable.");
      }

      const delegation = sectionData(state, "delegation");
      if (delegation.available) {
        const data = delegation.data || {};
        const items = data.tasks || [];
        setText("ov-delegation", data.count || 0);
        setNote("ov-delegation-note", items.length
          ? (items[0].state || "recent task") + " · " + (items[0].provider || "provider")
          : "No delegated tasks.");
      } else {
        const delegationError = String(delegation.error || "");
        setText("ov-delegation", /disabled/i.test(delegationError) ? "Off" : "—");
        setNote("ov-delegation-note", delegationError || "Delegation unavailable.");
      }

      const plans = state.plans || [];
      setText("ov-plans", plans.length);
      setNote("ov-plans-note", plans.length ? (plans[0].goal || plans[0].id) : "No plans yet.");

      const tasks = state.tasks || [];
      setText("ov-tasks", tasks.length);
      setNote("ov-tasks-note", tasks.length ? (tasks[0].goal || tasks[0].id) : "No tasks yet.");

      setText("hero-last", run.active
        ? (run.kind === "task" ? "Task running" : "Agent running")
        : run.result
          ? "Last run: " + (run.result.state || "unknown")
          : run.error
            ? "Failed"
            : "Idle");
    }

    function renderMemoryView(state) {
      const root = $("memory-stats");
      if (!root) return;
      root.replaceChildren();
      const memory = sectionData(state, "memory");
      if (!memory.available) {
        root.className = "empty";
        root.textContent = memory.error || "Memory overview unavailable.";
        setNote("memory-note", "");
        return;
      }
      root.className = "overview-grid";
      const data = memory.data || {};
      root.appendChild(statCard(
        "Total memories", data.total || 0, "Stored locally in SQLite."
      ));
      root.appendChild(statCard(
        "By type", typeSummary(data.by_type),
        "Working · long-term · episodic · semantic"
      ));
      root.appendChild(statCard(
        "Lifecycle",
        (data.expired || 0) + " expired · " + (data.deleted || 0) + " deleted",
        "Soft-deleted entries remain auditable."
      ));
      root.appendChild(statCard(
        "Search",
        data.fts_enabled ? "FTS5" : "LIKE fallback",
        "Schema v" + (data.schema_version || "?")
      ));
      root.appendChild(statCard(
        "Embeddings",
        data.embeddings_enabled ? (data.embedding_model || "enabled") : "off",
        data.embeddings_enabled
          ? "Local Ollama embedding vectors."
          : "Enable memory.embeddings_enabled to use semantic recall."
      ));
      const reindex = $("memory-reindex");
      if (reindex) {
        reindex.disabled = !data.embeddings_enabled;
        reindex.title = data.embeddings_enabled
          ? "Backfill missing local embedding vectors"
          : "Embeddings are disabled in configuration";
      }
      setNote(
        "memory-note",
        "Content is never shown in lists; select a memory to reveal it explicitly."
      );
    }

    function memoryQueryString() {
      const params = new URLSearchParams();
      const query = $("memory-query").value.trim();
      if (query) params.set("query", query);
      const type = $("memory-type").value;
      if (type) params.set("type", type);
      if ($("memory-semantic").checked) params.set("semantic", "1");
      params.set("limit", "50");
      return params.toString();
    }

    async function loadMemories() {
      const root = $("memory-list");
      if (!root) return;
      root.className = "empty";
      root.textContent = "Loading memories...";
      try {
        renderMemoryList(await api("/api/memories?" + memoryQueryString()));
      } catch (err) {
        root.className = "empty";
        root.textContent = err.message;
      }
    }

    function renderMemoryList(data) {
      const root = $("memory-list");
      root.replaceChildren();
      const items = data.items || [];
      const total = data.total || 0;
      if (!items.length) {
        root.className = "empty";
        root.textContent = total ? "No results on this page." : "No memories match.";
        return;
      }
      root.className = "";
      root.appendChild(
        text(
          "div",
          total + (total === 1 ? " memory" : " memories") +
            (data.semantic ? " \u00b7 semantic" : ""),
          "group-head"
        )
      );
      for (const item of items) {
        const card = text("div", null, "item");
        const head = text("div", null, "item-head");
        head.appendChild(text("strong", item.id));
        head.appendChild(text("span", item.type || "-", "badge"));
        card.appendChild(head);
        card.appendChild(
          text(
            "div",
            (item.source || "-") + " \u00b7 " + (item.provenance || "-") +
              " \u00b7 confidence " + (item.confidence ?? "-"),
            "muted"
          )
        );
        card.appendChild(
          text(
            "div",
            "created " + (item.created_at || "-") +
              (item.expires_at ? " \u00b7 expires " + item.expires_at : "") +
              (item.match_reason && item.match_reason !== "listed"
                ? " \u00b7 " + item.match_reason
                : ""),
            "muted"
          )
        );
        card.addEventListener("click", () => showMemory(item.id, false));
        root.appendChild(card);
      }
    }

    async function showMemory(id, reveal) {
      memoryOpenId = id;
      const root = $("memory-detail");
      root.replaceChildren();
      root.className = "detail";
      root.appendChild(text("div", "Loading memory...", "muted"));
      try {
        const data = await api(
          "/api/memories/" + encodeURIComponent(id) + (reveal ? "?reveal=1" : "")
        );
        if (memoryOpenId !== id) return;
        renderMemoryDetail(data.memory || {}, reveal);
      } catch (err) {
        if (memoryOpenId === id) {
          root.replaceChildren(text("div", err.message, "error"));
        }
      }
    }

    function renderMemoryDetail(memory, revealed) {
      const root = $("memory-detail");
      root.replaceChildren();
      root.className = "detail";
      root.appendChild(text("div", memory.id || "memory", "mono"));
      const rows = [
        ["type", memory.type],
        ["source", memory.source],
        ["provenance", memory.provenance],
        ["confidence", memory.confidence],
        ["created", memory.created_at],
        ["updated", memory.updated_at],
        ["expires", memory.expires_at || "-"],
        ["session", memory.session_id || "-"],
      ];
      for (const [key, value] of rows) {
        if (value === undefined || value === null || value === "") continue;
        const row = text("div", null, "component");
        row.appendChild(text("span", key, "muted"));
        row.appendChild(text("span", value));
        root.appendChild(row);
      }
      if (revealed) {
        const content = memory.content;
        root.appendChild(
          text(
            "pre",
            typeof content === "string" ? content : JSON.stringify(content, null, 2),
            "mono"
          )
        );
        const actions = text("div", null, "actions");
        const edit = text("button", "Edit content", "");
        edit.addEventListener("click", () => startMemoryEdit(memory));
        const remove = text("button", "Delete memory", "danger");
        remove.addEventListener("click", () => deleteMemory(memory.id));
        actions.appendChild(edit);
        actions.appendChild(remove);
        root.appendChild(actions);
      } else {
        root.appendChild(
          text("div", "Content is hidden until you reveal it.", "muted")
        );
        const actions = text("div", null, "actions");
        const reveal = text("button", "Reveal content", "primary");
        reveal.addEventListener("click", () => showMemory(memory.id, true));
        const remove = text("button", "Delete memory", "danger");
        remove.addEventListener("click", () => deleteMemory(memory.id));
        actions.appendChild(reveal);
        actions.appendChild(remove);
        root.appendChild(actions);
      }
    }

    function startMemoryEdit(memory) {
      const root = $("memory-detail");
      root.replaceChildren();
      root.className = "detail";
      root.appendChild(text("div", "Editing " + memory.id, "mono"));
      const area = document.createElement("textarea");
      area.value = typeof memory.content === "string"
        ? memory.content
        : JSON.stringify(memory.content, null, 2);
      area.className = "memory-edit";
      root.appendChild(area);
      const actions = text("div", null, "actions");
      const save = text("button", "Save changes", "primary");
      const cancel = text("button", "Cancel", "");
      save.addEventListener("click", async () => {
        try {
          await api(
            "/api/memories/" + encodeURIComponent(memory.id) + "/update",
            {method: "POST", body: JSON.stringify({content: area.value})}
          );
          await loadMemories();
          await showMemory(memory.id, true);
          await refresh();
        } catch (err) {
          showError(err.message);
        }
      });
      cancel.addEventListener("click", () => showMemory(memory.id, true));
      actions.appendChild(save);
      actions.appendChild(cancel);
      root.appendChild(actions);
    }

    async function deleteMemory(id) {
      if (!confirm("Soft-delete this memory? It stays auditable but disappears from lists.")) {
        return;
      }
      try {
        await api(
          "/api/memories/" + encodeURIComponent(id) + "/delete",
          {method: "POST", body: JSON.stringify({confirm: true})}
        );
        memoryOpenId = null;
        $("memory-detail").replaceChildren();
        await loadMemories();
        await refresh();
      } catch (err) {
        showError(err.message);
      }
    }

    const VIEWS = [
      "overview", "activity", "services", "chat", "agent", "plans", "tasks",
      "approvals", "memory", "system",
    ];
    let activeView = "overview";
    let memoryOpenId = null;

    function showView(name, updateHash = true) {
      const view = VIEWS.includes(name) ? name : "overview";
      activeView = view;
      document.querySelectorAll(".view").forEach((node) => {
        node.classList.toggle("active", node.dataset.view === view);
      });
      document.querySelectorAll(".nav-item").forEach((node) => {
        const on = node.dataset.view === view;
        node.classList.toggle("active", on);
        if (on) node.setAttribute("aria-current", "page");
        else node.removeAttribute("aria-current");
      });
      if (updateHash) {
        try { history.replaceState(null, "", "#" + view); } catch (_) {}
        const section = document.getElementById("view-" + view);
        const heading = section ? section.querySelector("h2") : null;
        if (heading) {
          heading.setAttribute("tabindex", "-1");
          heading.focus({preventScroll: true});
        }
      }
      if (view === "agent" && openRunId) showRun(openRunId);
      if (view === "chat") loadChat();
      if (view === "activity") {
        loadActivity();
        loadLogs();
      }
      if (view === "services") loadServices();
      if (view === "plans") {
        loadWorkspaces();
        if (openPlanId) showPlan(openPlanId);
      }
      if (view === "tasks" && openTaskId) showTask(openTaskId);
      if (view === "memory") loadMemories();
      if (view === "system") {
        loadWorkspaces();
        loadSystem();
        loadTools();
      }
    }

    function storedTheme() {
      try { return localStorage.getItem("greatsage-theme"); } catch (_) { return null; }
    }

    function applyTheme(theme) {
      const value = theme === "light" ? "light" : "dark";
      document.documentElement.dataset.theme = value;
      try { localStorage.setItem("greatsage-theme", value); } catch (_) {}
      const button = $("theme-toggle");
      if (button) button.textContent = value === "light" ? "☾" : "☀";
    }

    applyTheme(storedTheme() || "dark");

    function filteredRuns() {
      const query = runFilter.trim().toLowerCase();
      return (latestRuns || []).filter((run) => {
        if (runStateFilter && String(run.state || "") !== runStateFilter) return false;
        if (!query) return true;
        return [run.task_id, run.session_id, run.provider, run.model,
                run.state, run.source, run.error]
          .some((value) => String(value || "").toLowerCase().includes(query));
      });
    }

    function timelineLabel(entry) {
      const kind = String(entry.event || "");
      if (kind === "AgentStarted") return "Run started";
      if (kind === "AgentStepStarted") return "Step " + (entry.step || "?") + " started";
      if (kind === "AgentToolCallRequested") {
        return "Tool " + (entry.tool_id || "-") + " requested";
      }
      if (kind === "AgentToolCallCompleted") {
        const outcome = entry.success === false ? "failed" : "succeeded";
        return "Tool " + (entry.tool_id || "-") + " " + outcome;
      }
      if (kind === "AgentStepCompleted") {
        return "Step " + (entry.step || "?") + " completed (" +
          (entry.tool_calls || 0) + " tool call" + ((entry.tool_calls || 0) === 1 ? "" : "s") + ")";
      }
      if (kind === "AgentCompleted") {
        return "Run completed" + (entry.content_length
          ? " · " + entry.content_length + " chars" : "");
      }
      if (kind === "AgentFailed") return "Run failed";
      if (kind === "AgentCancelled") return "Run cancelled";
      if (kind === "AgentTimedOut") return "Run timed out";
      if (kind === "AgentLimitReached") {
        return "Limit reached" + (entry.limit ? " · " + entry.limit : "");
      }
      return kind || "Event";
    }

    function timelineMeta(entry) {
      const parts = [];
      if (entry.step) parts.push("step " + entry.step);
      if (entry.sequence !== undefined) parts.push("call " + entry.sequence);
      if (entry.duration_ms) parts.push(Math.round(entry.duration_ms) + " ms");
      if (entry.steps) parts.push(entry.steps + " steps");
      if (entry.tool_calls) parts.push(entry.tool_calls + " tools");
      if (entry.provider) parts.push(entry.provider);
      if (entry.at) {
        const when = new Date(entry.at);
        if (!Number.isNaN(when.getTime())) parts.push(when.toLocaleTimeString());
      }
      return parts.join(" · ");
    }

    function renderTimeline(run) {
      const root = $("timeline");
      if (!root) return;
      const items = run.timeline || [];
      const runId = run.task_id || "run";
      if (timelineTaskId !== runId) {
        root.replaceChildren();
        root.className = "timeline";
        timelineTaskId = runId;
        timelineSeq = 0;
      }
      if (items.length === 0) {
        if (timelineSeq === 0) {
          root.className = "timeline empty";
          root.textContent = "No execution yet.";
        }
        return;
      }
      root.className = "timeline";
      for (const entry of items) {
        const seq = Number(entry.seq || 0);
        if (seq <= timelineSeq) continue;
        timelineSeq = seq;
        const failed = entry.success === false ||
          ["AgentFailed", "AgentTimedOut", "AgentLimitReached"].includes(entry.event);
        const card = text("div", null, failed ? "step bad" : "step ok");
        card.appendChild(text("div", timelineLabel(entry), ""));
        const meta = timelineMeta(entry);
        if (meta) card.appendChild(text("div", meta, "meta"));
        if (entry.error) {
          card.appendChild(text("div", String(entry.error).slice(0, 160), "error"));
        }
        root.appendChild(card);
      }
    }

    function runTokenSummary(run) {
      const prompt = Number(run.prompt_tokens || 0);
      const completion = Number(run.completion_tokens || 0);
      const total = Number(run.total_tokens || 0);
      if (!prompt && !completion && !total) return "";
      return "tokens " + prompt + " in / " + completion +
        " out / " + total + " total";
    }

    function renderRuns(items, health, total) {
      const note = $("runs-note");
      if (note) {
        note.textContent = total
          ? "Showing " + items.length + " of " + total + " runs."
          : "";
      }
      const root = $("runs");
      root.replaceChildren();
      if (!items || items.length === 0) {
        root.className = "empty";
        root.textContent = health && health.available === false
          ? (health.detail || "Agent history unavailable.")
          : (total ? "No runs match the current filter." : "No runs recorded.");
        return;
      }
      root.className = "";
      for (const run of items) {
        const item = text("div", null, "item");
        const head = text("div", null, "item-head");
        head.appendChild(text("strong", run.task_id || "run"));
        head.appendChild(
          text("span", run.state || "-", "badge " + badgeClass(run.state))
        );
        item.appendChild(head);
        const tokenSummary = runTokenSummary(run);
        item.appendChild(
          text(
            "div",
            (run.source || "agent") + " | steps " + (run.steps || 0) +
              " | tools " + (run.tool_calls || 0) + " | failed " +
              (run.failed_tool_calls || 0) + " | " +
              Math.round(run.duration_ms || 0) + " ms" +
              (tokenSummary ? " | " + tokenSummary : ""),
            "muted"
          )
        );
        if (run.error) {
          item.appendChild(text("div", String(run.error).slice(0, 160), "error"));
        }
        item.addEventListener("click", () => showRun(run.task_id));
        root.appendChild(item);
      }
    }

    async function showRun(id) {
      lastRunDetailAt = Date.now();
      if (!id) return;
      if (openRunId !== id) {
        openRunId = id;
        const loading = $("run-detail");
        loading.replaceChildren();
        loading.className = "detail";
        loading.appendChild(text("div", "Loading run...", "muted"));
      }
      try {
        const data = await api("/api/runs/" + encodeURIComponent(id));
        if (openRunId !== id) return;
        renderRunDetail(data.run || {});
      } catch (err) {
        if (openRunId === id) {
          $("run-detail").replaceChildren(text("div", err.message, "error"));
        }
      }
    }

    function renderRunDetail(run) {
      const root = $("run-detail");
      root.replaceChildren();
      root.className = "detail";
      root.appendChild(text("div", run.task_id || "run", "detail-title"));
      root.appendChild(
        text(
          "div",
          "state " + (run.state || "-") + " | source " + (run.source || "-"),
          "muted"
        )
      );
      root.appendChild(
        text(
          "div",
          "steps " + (run.steps || 0) + " | tools " + (run.tool_calls || 0) +
            " | failed " + (run.failed_tool_calls || 0) +
            " | " + Math.round(run.duration_ms || 0) + " ms",
          "muted"
        )
      );
      if (run.provider) {
        root.appendChild(
          text("div", "provider " + run.provider + " | model " + (run.model || "-"), "muted")
        );
      }
      const tokenSummary = runTokenSummary(run);
      if (tokenSummary) {
        root.appendChild(text("div", tokenSummary, "muted"));
      }
      if ((run.tool_ids || []).length) {
        root.appendChild(
          text("div", "tools: " + run.tool_ids.join(", "), "muted mono small")
        );
      }
      if (run.content_length) {
        root.appendChild(text("div", "output length " + run.content_length, "muted"));
      }
      if (run.finished_at) {
        root.appendChild(text("div", "finished " + run.finished_at, "muted"));
      }
      if (run.error) root.appendChild(text("div", run.error, "error"));
      if (run.reason) root.appendChild(text("div", run.reason, "muted"));
      root.appendChild(
        text("div", "Prompts and model output are not stored in run history.", "muted")
      );
    }

    function renderWorkspaces(items) {
      const root = $("workspaces");
      if (!root) return;
      root.replaceChildren();
      if (!items || items.length === 0) {
        root.className = "empty";
        root.textContent = "No workspaces scanned. Scan a root above.";
        return;
      }
      root.className = "";
      for (const item of items) {
        const card = text("div", null, "item");
        const head = text("div", null, "item-head");
        head.appendChild(text("strong", item.name || item.root || item.id));
        head.appendChild(text("span", item.project_type || "unknown", "badge"));
        card.appendChild(head);
        card.appendChild(text("div", item.root || "-", "muted mono"));
        card.appendChild(
          text(
            "div",
            (item.total_files || 0) + " files \u00b7 " +
              (item.total_dirs || 0) + " dirs \u00b7 " +
              (item.entry_points || 0) + " entry points",
            "muted"
          )
        );
        card.addEventListener("click", () => useWorkspace(item));
        root.appendChild(card);
      }
    }

    function renderWorkspaceOptions(items) {
      const select = $("plan-workspace");
      if (!select) return;
      const selected = select.value;
      select.replaceChildren();
      select.appendChild(text("option", "No workspace", ""));
      select.lastChild.value = "";
      for (const item of items || []) {
        const option = text("option", item.name || item.root || item.id, "");
        option.value = item.id;
        select.appendChild(option);
      }
      if (selected && Array.from(select.options).some((o) => o.value === selected)) {
        select.value = selected;
      }
    }

    function useWorkspace(item) {
      renderWorkspaceOptions(workspaces);
      const select = $("plan-workspace");
      if (select) select.value = item.id;
      showView("plans");
      $("plan-goal").focus();
    }

    async function loadWorkspaces(force = false) {
      try {
        const data = await api("/api/workspaces");
        const items = data.workspaces || [];
        const signature = JSON.stringify(items);
        if (!force && signature === workspacesSignature) return;
        workspacesSignature = signature;
        workspaces = items;
        renderWorkspaces(items);
        renderWorkspaceOptions(items);
      } catch (err) {
        const root = $("workspaces");
        if (root) {
          root.className = "empty";
          root.textContent = err.message;
        }
      }
    }

    function formatTime(value) {
      if (!value) return "";
      const date = new Date(value);
      if (Number.isNaN(date.getTime())) return String(value);
      return date.toLocaleString();
    }

    function formatBytes(value) {
      const number = Number(value);
      if (!Number.isFinite(number) || number < 0) return "—";
      const units = ["B", "KiB", "MiB", "GiB", "TiB"];
      let size = number;
      let unit = 0;
      while (size >= 1024 && unit < units.length - 1) {
        size /= 1024;
        unit += 1;
      }
      const digits = unit === 0 || size >= 100 ? 0 : 1;
      return size.toFixed(digits) + " " + units[unit];
    }

    function severityClass(value) {
      const key = String(value || "").toLowerCase();
      if (["allow", "allowed", "approved", "ok", "healthy", "completed",
           "ready", "safe", "info", "read"].includes(key)) return "healthy";
      if (["ask", "pending", "degraded", "running", "warning", "warn",
           "restricted", "medium", "low"].includes(key)) return "degraded";
      return "unhealthy";
    }

    function kvRow(label, value) {
      const row = text("div", null, "component");
      row.appendChild(text("span", label, "muted"));
      row.appendChild(
        text("span", value === undefined || value === null || value === ""
          ? "—" : value)
      );
      return row;
    }

    function renderActivity(data) {
      const entries = data.entries || [];
      const signature = JSON.stringify([entries, data.available, data.detail]);
      if (signature === activitySignature) return;
      activitySignature = signature;
      const root = $("activity-list");
      const note = $("activity-note");
      if (note) {
        note.textContent = data.available === false
          ? (data.detail || "Audit log unavailable.")
          : entries.length + " entr" + (entries.length === 1 ? "y" : "ies");
      }
      root.replaceChildren();
      if (data.available === false) {
        root.className = "empty";
        root.textContent = data.detail || "Audit log unavailable.";
        return;
      }
      if (!entries.length) {
        root.className = "empty";
        root.textContent = "No matching audit entries.";
        return;
      }
      root.className = "scroll-list";
      for (const entry of entries) {
        const item = text("div", null, "item static");
        const head = text("div", null, "item-head");
        head.appendChild(text("strong", entry.event || entry.action || "entry"));
        const severity = entry.decision || entry.risk_level || entry.level;
        const tone = severity || entry.source;
        if (tone) {
          head.appendChild(text(
            "span", tone, "badge " + (severity ? severityClass(severity) : "neutral")
          ));
        }
        item.appendChild(head);
        const meta = [
          formatTime(entry.timestamp),
          entry.source,
          entry.session_id ? "session " + entry.session_id : "",
          entry.task_id ? "task " + entry.task_id : "",
          entry.duration_ms ? Math.round(entry.duration_ms) + " ms" : "",
        ].filter(Boolean).join(" · ");
        if (meta) item.appendChild(text("div", meta, "muted"));
        if (entry.error) item.appendChild(text("div", entry.error, "error"));
        if (entry.payload && Object.keys(entry.payload).length) {
          item.appendChild(
            text("pre", JSON.stringify(entry.payload, null, 2), "mono small")
          );
        } else if (entry.raw) {
          item.appendChild(text("pre", entry.raw, "mono small"));
        }
        root.appendChild(item);
      }
    }

    async function loadActivity(force = false) {
      const params = new URLSearchParams();
      const query = $("activity-query").value.trim();
      const event = $("activity-event").value.trim();
      const source = $("activity-source").value.trim();
      if (query) params.set("query", query);
      if (event) params.set("event", event);
      if (source) params.set("source", source);
      params.set("limit", "50");
      try {
        const data = await api("/api/activity?" + params.toString());
        if (force) activitySignature = "";
        renderActivity(data);
      } catch (err) {
        const root = $("activity-list");
        root.className = "empty";
        root.textContent = err.message;
      }
    }

    function renderLogs(data) {
      const entries = data.entries || [];
      const signature = JSON.stringify([entries, data.available, data.detail]);
      if (signature === logsSignature) return;
      logsSignature = signature;
      const root = $("logs-list");
      const note = $("logs-note");
      if (note) {
        note.textContent = data.available === false
          ? (data.detail || "Runtime log unavailable.")
          : entries.length + " entr" + (entries.length === 1 ? "y" : "ies");
      }
      root.replaceChildren();
      if (data.available === false) {
        root.className = "empty";
        root.textContent = data.detail || "Runtime log unavailable.";
        return;
      }
      if (!entries.length) {
        root.className = "empty";
        root.textContent = "No matching log entries.";
        return;
      }
      root.className = "scroll-list";
      for (const entry of entries) {
        if (entry.raw) {
          root.appendChild(text("pre", entry.raw, "mono small"));
          continue;
        }
        const item = text("div", null, "item static");
        const head = text("div", null, "item-head");
        head.appendChild(text("strong", entry.logger || "greatsage"));
        head.appendChild(
          text("span", entry.level || "LOG", "badge " + severityClass(entry.level))
        );
        item.appendChild(head);
        const meta = [
          formatTime(entry.timestamp),
          entry.component,
          entry.event,
          entry.session_id ? "session " + entry.session_id : "",
          entry.task_id ? "task " + entry.task_id : "",
        ].filter(Boolean).join(" · ");
        if (meta) item.appendChild(text("div", meta, "muted"));
        if (entry.message) item.appendChild(text("div", entry.message, "mono small"));
        root.appendChild(item);
      }
    }

    async function loadLogs(force = false) {
      const params = new URLSearchParams();
      const level = $("logs-level").value;
      if (level) params.set("level", level);
      params.set("lines", $("logs-lines").value || "100");
      try {
        const data = await api("/api/logs?" + params.toString());
        if (force) logsSignature = "";
        renderLogs(data);
      } catch (err) {
        const root = $("logs-list");
        root.className = "empty";
        root.textContent = err.message;
      }
    }

    function renderHardware(data) {
      const root = $("hardware");
      root.replaceChildren();
      root.className = "";
      const platform = data.platform || {};
      root.appendChild(kvRow("Platform", [
        platform.system, platform.release, platform.machine,
      ].filter(Boolean).join(" ")));
      root.appendChild(kvRow("Python", platform.python));
      const cpu = data.cpu || {};
      root.appendChild(kvRow(
        "CPU", cpu.logical_cpus ? cpu.logical_cpus + " logical cores" : "—"
      ));
      const memory = data.memory || {};
      root.appendChild(kvRow(
        "RAM", memory.total_gib ? memory.total_gib + " GiB" : "—"
      ));
      const gpus = data.gpu || [];
      if (!gpus.length) {
        root.appendChild(kvRow("GPU", "No NVIDIA GPU detected"));
      } else {
        for (const gpu of gpus.slice(0, 4)) {
          const detail = [
            gpu.name,
            gpu.vram_total_mib ? gpu.vram_total_mib + " MiB VRAM" : "",
            gpu.driver_version ? "driver " + gpu.driver_version : "",
          ].filter(Boolean).join(" · ");
          root.appendChild(kvRow("GPU", detail));
        }
      }
      const storage = data.storage || [];
      if (!storage.length) {
        root.appendChild(kvRow("Storage", "—"));
      } else {
        for (const disk of storage.slice(0, 8)) {
          root.appendChild(kvRow(
            "Storage " + disk.mount,
            formatBytes(disk.free_bytes) + " free of " + formatBytes(disk.total_bytes)
          ));
        }
      }
      root.appendChild(kvRow("Great Sage", data.sage_version));
    }

    function renderProviders(data) {
      const root = $("providers");
      root.replaceChildren();
      const providers = data.providers || [];
      if (!providers.length) {
        root.className = "empty";
        root.textContent = "No AI providers registered.";
        return;
      }
      root.className = "";
      for (const provider of providers) {
        const row = text("div", null, "component");
        const label = document.createElement("div");
        const head = text("div", null, "item-head");
        head.appendChild(text("strong", provider.id));
        head.appendChild(
          text("span", provider.state || "unknown",
            "badge " + severityClass(provider.state))
        );
        label.appendChild(head);
        if ((provider.models || []).length) {
          label.appendChild(text(
            "div", provider.models.slice(0, 4).join(", "), "component-note"
          ));
        }
        if ((provider.capabilities || []).length) {
          label.appendChild(text(
            "div", provider.capabilities.join(", "), "component-note"
          ));
        }
        if (provider.detail) {
          label.appendChild(text("div", provider.detail, "component-note"));
        }
        row.appendChild(label);
        root.appendChild(row);
      }
    }

    function renderTools(data) {
      const tools = data.tools || [];
      const signature = JSON.stringify([
        tools, data.recent || [], data.available, data.detail,
      ]);
      if (signature === toolsSignature) return;
      toolsSignature = signature;
      const root = $("tools-list");
      root.replaceChildren();
      if (data.available === false) {
        root.className = "empty";
        root.textContent = data.detail || "Tool inventory unavailable.";
      } else if (!tools.length) {
        root.className = "empty";
        root.textContent = "No tools registered.";
      } else {
        root.className = "scroll-list";
        for (const tool of tools) {
          const row = text("div", null, "component");
          const label = document.createElement("div");
          const head = text("div", null, "item-head");
          head.appendChild(text("strong", tool.name || tool.id));
          head.appendChild(
            text("span", tool.risk_level || "unknown",
              "badge " + severityClass(tool.risk_level))
          );
          label.appendChild(head);
          label.appendChild(text(
            "div", tool.id + " · " + (tool.category || "other"), "component-note"
          ));
          if (tool.description) {
            label.appendChild(text("div", tool.description, "component-note"));
          }
          row.appendChild(label);
          root.appendChild(row);
        }
      }
      const recent = $("tool-recent");
      recent.replaceChildren();
      const items = data.recent || [];
      if (!items.length) {
        recent.className = "empty";
        recent.textContent = "No tool activity yet.";
        return;
      }
      recent.className = "scroll-list";
      for (const entry of items) {
        const item = text("div", null, "item static");
        const head = text("div", null, "item-head");
        head.appendChild(text("strong", entry.event || "ToolEvent"));
        if (entry.tool_id) head.appendChild(text("span", entry.tool_id, "muted"));
        if (entry.decision) {
          head.appendChild(
            text("span", entry.decision, "badge " + severityClass(entry.decision))
          );
        }
        item.appendChild(head);
        const meta = [
          formatTime(entry.timestamp),
          entry.risk_level ? "risk " + entry.risk_level : "",
          entry.source,
          entry.duration_ms ? Math.round(entry.duration_ms) + " ms" : "",
        ].filter(Boolean).join(" · ");
        if (meta) item.appendChild(text("div", meta, "muted"));
        if (entry.error) item.appendChild(text("div", entry.error, "error"));
        recent.appendChild(item);
      }
    }

    function renderConfig(data) {
      const root = $("config-summary");
      root.replaceChildren();
      const config = data.config || {};
      if (!Object.keys(config).length) {
        root.className = "empty";
        root.textContent = "Configuration unavailable.";
        return;
      }
      root.className = "";
      const core = config.core || {};
      const ai = config.ai || {};
      const memory = config.memory || {};
      const security = config.security || {};
      const tools = config.tools || {};
      const agent = config.agent || {};
      const voice = config.voice || {};
      const scheduler = config.scheduler || {};
      const skills = config.skills || {};
      const telegram = config.telegram || {};
      const mcp = config.mcp || {};
      root.appendChild(kvRow(
        "Instance",
        [core.name, core.timezone].filter(Boolean).join(" · ")
      ));
      root.appendChild(kvRow("Data directory", core.data_dir));
      root.appendChild(kvRow(
        "Default provider",
        [ai.default_provider,
         ai.fallback_provider ? "fallback " + ai.fallback_provider : ""]
          .filter(Boolean).join(" · ")
      ));
      for (const provider of ai.providers || []) {
        root.appendChild(kvRow(
          "Provider " + provider.name,
          [
            provider.enabled ? "enabled" : "disabled",
            provider.type,
            provider.model,
            provider.base_url,
          ].filter(Boolean).join(" · ")
        ));
      }
      root.appendChild(kvRow(
        "Memory",
        (memory.enabled ? "enabled" : "disabled") +
          (memory.embeddings_enabled
            ? " · embeddings " + memory.embedding_model
            : " · embeddings off")
      ));
      root.appendChild(kvRow(
        "Automatic memory writes",
        memory.auto_save_conversations
          ? "ENABLED"
          : "never (deliberate saves only)"
      ));
      root.appendChild(kvRow("Security mode", security.mode));
      root.appendChild(kvRow(
        "Auto-approve reads", security.auto_approve_read ? "yes" : "no"
      ));
      root.appendChild(kvRow("Audit log", security.audit_log));
      root.appendChild(kvRow("Working directory", tools.working_directory));
      root.appendChild(kvRow(
        "Allowed roots", (tools.allowed_roots || []).join(", ")
      ));
      root.appendChild(kvRow(
        "Denied roots", (tools.denied_roots || []).join(", ") || "none"
      ));
      root.appendChild(kvRow(
        "Execution timeout",
        tools.execution_timeout_seconds
          ? tools.execution_timeout_seconds + " s" : ""
      ));
      root.appendChild(kvRow(
        "Agent",
        [
          agent.enabled ? "enabled" : "disabled",
          agent.max_steps ? agent.max_steps + " steps" : "",
          agent.max_tool_calls ? agent.max_tool_calls + " tool calls" : "",
          agent.max_wall_time_seconds
            ? agent.max_wall_time_seconds + " s" : "",
        ].filter(Boolean).join(" · ")
      ));
      const stt = voice.stt || {};
      const tts = voice.tts || {};
      const wake = voice.wake_word || {};
      root.appendChild(kvRow(
        "Voice",
        [
          "STT " + (stt.engine || "?"),
          stt.model ? "(" + stt.model + ")" : "",
          "· TTS " + (tts.engine || "?"),
          tts.voice ? "(" + tts.voice + ")" : "",
          "· wake " + (wake.enabled ? (wake.model || "on") : "off"),
        ].join(" ")
      ));
      root.appendChild(kvRow(
        "Scheduler",
        scheduler.enabled ? "enabled (manual ticks, no daemon)" : "disabled"
      ));
      root.appendChild(kvRow(
        "Skills",
        [
          skills.enabled ? "enabled" : "disabled",
          skills.max_steps ? skills.max_steps + " steps" : "",
          skills.max_skills ? skills.max_skills + " skills" : "",
        ].filter(Boolean).join(" · ")
      ));
      root.appendChild(kvRow(
        "Telegram",
        (telegram.enabled ? "enabled" : "disabled") + " · " +
          (telegram.allowed_chat_count || 0) + " allowlisted chat(s)"
      ));
      root.appendChild(kvRow(
        "MCP",
        (mcp.enabled ? "enabled" : "disabled") + " · " +
          (mcp.allowed_tools || []).length + " allowed tool(s)"
      ));
    }

    function renderSystem(data) {
      const signature = JSON.stringify(data);
      if (signature === systemSignature) return;
      systemSignature = signature;
      renderHardware(data);
      renderProviders(data);
      renderConfig(data);
    }

    async function loadSystem(force = false) {
      try {
        const data = await api("/api/system");
        if (force) systemSignature = "";
        renderSystem(data);
      } catch (err) {
        const root = $("hardware");
        root.className = "empty";
        root.textContent = err.message;
      }
    }

    async function loadTools(force = false) {
      try {
        const data = await api("/api/tools");
        if (force) toolsSignature = "";
        renderTools(data);
      } catch (err) {
        const root = $("tools-list");
        root.className = "empty";
        root.textContent = err.message;
      }
    }

    function renderHealth(id, health) {
      const root = $(id);
      root.replaceChildren();
      root.className = "";
      const data = health || {};
      const status = subsystemStatus(data);
      const row = text("div", null, "component");
      row.appendChild(text("span", "Status"));
      row.appendChild(
        text("span", status.toUpperCase(), "badge " + badgeClass(status))
      );
      root.appendChild(row);
      if (data.detail) root.appendChild(kvRow("Detail", data.detail));
    }

    function renderVoice(data) {
      const section = data.voice || {};
      const health = section.health || {};
      renderHealth("voice-health", health);
      if (health.stt_backend) {
        $("voice-health").appendChild(kvRow(
          "STT",
          health.stt_backend + (health.stt_available ? " ready" : " unavailable")
        ));
      }
      if (health.tts_backend) {
        $("voice-health").appendChild(kvRow(
          "TTS",
          health.tts_backend + (health.tts_available ? " ready" : " unavailable")
        ));
      }
      const canText = health.stt_backend === "mock";
      const form = $("voice-transcribe-form");
      if (form) form.hidden = !canText;
      const hint = $("voice-transcribe-hint");
      if (hint) {
        hint.textContent = canText ? "" :
          "Configured STT (" + health.stt_backend +
          ") transcribes audio, not text. Use greatsage voice listen --audio-path.";
      }
      const root = $("voice-transcripts");
      root.replaceChildren();
      const items = section.transcripts || [];
      if (!items.length) {
        root.className = "empty scroll-list";
        root.textContent = "No transcripts.";
        return;
      }
      root.className = "scroll-list";
      for (const item of items) {
        const row = text("div", null, "component");
        row.appendChild(text(
          "span",
          (item.backend || "stt") + " · " + (item.text_chars || 0) + " chars",
          "muted"
        ));
        row.appendChild(text("span", formatTime(item.created_at)));
        root.appendChild(row);
      }
    }

    function renderVision(data) {
      const section = data.vision || {};
      const health = section.health || {};
      renderHealth("vision-health", health);
      if (health.backend) {
        $("vision-health").appendChild(kvRow(
          "Capture",
          health.backend + (health.backend_available ? " ready" : " unavailable")
        ));
      }
      if (health.grounding) {
        $("vision-health").appendChild(kvRow("Grounding", health.grounding));
      }
      const root = $("vision-captures");
      root.replaceChildren();
      const items = section.captures || [];
      if (!items.length) {
        root.className = "empty scroll-list";
        root.textContent = "No captures.";
        return;
      }
      root.className = "scroll-list";
      for (const item of items) {
        const row = text("div", null, "component");
        const label = document.createElement("div");
        label.appendChild(text("strong", item.id || "capture"));
        label.appendChild(text(
          "div",
          (item.width || "?") + "x" + (item.height || "?") + " · " +
            formatBytes(item.size_bytes) + " · " + (item.backend || "capture"),
          "component-note"
        ));
        row.appendChild(label);
        row.appendChild(text("span", formatTime(item.created_at), "muted"));
        root.appendChild(row);
      }
    }

    function renderDelegation(data) {
      const section = data.delegation || {};
      renderHealth("delegation-health", section.health || {});
      const root = $("delegation-tasks");
      root.replaceChildren();
      const items = section.tasks || [];
      if (!items.length) {
        root.className = "empty scroll-list";
        root.textContent = "No delegations.";
        return;
      }
      root.className = "scroll-list";
      for (const task of items) {
        const item = text("div", null, "item static");
        const head = text("div", null, "item-head");
        head.appendChild(text("strong", task.task_id || "delegation"));
        head.appendChild(
          text("span", task.state || "unknown", "badge " + badgeClass(task.state))
        );
        item.appendChild(head);
        const meta = [
          task.provider,
          task.files_changed !== undefined ? task.files_changed + " files" : "",
          task.elapsed_ms ? Math.round(task.elapsed_ms) + " ms" : "",
        ].filter(Boolean).join(" · ");
        if (meta) item.appendChild(text("div", meta, "muted"));
        if (task.error) item.appendChild(text("div", task.error, "error"));
        const state = String(task.state || "");
        if (["created", "starting", "running", "waiting_for_permission",
             "completing"].includes(state)) {
          const actions = text("div", null, "actions");
          const cancel = text("button", "Cancel delegation", "danger");
          cancel.addEventListener("click", () => cancelDelegation(task.task_id));
          actions.appendChild(cancel);
          item.appendChild(actions);
        }
        root.appendChild(item);
      }
    }

    function renderScheduler(data) {
      const section = data.scheduler || {};
      renderHealth("scheduler-health", section.health || {});
      const root = $("schedules");
      root.replaceChildren();
      const items = section.schedules || [];
      if (!items.length) {
        root.className = "empty scroll-list";
        root.textContent = "No schedules.";
        return;
      }
      root.className = "scroll-list";
      for (const item of items) {
        const row = text("div", null, "component");
        const label = document.createElement("div");
        const head = text("div", null, "item-head");
        head.appendChild(text("strong", item.name || item.id));
        head.appendChild(text("span", item.kind || "schedule", "badge neutral"));
        label.appendChild(head);
        const meta = [
          "every " + (item.interval_seconds || "?") + " s",
          item.next_run_at ? "next " + formatTime(item.next_run_at) : "",
          item.last_status ? "last " + item.last_status : "",
        ].filter(Boolean).join(" · ");
        label.appendChild(text("div", meta, "component-note"));
        if (item.last_summary) {
          label.appendChild(text("div", item.last_summary, "component-note"));
        }
        row.appendChild(label);
        root.appendChild(row);
      }
    }

    function renderTelegram(data) {
      const health = (data.telegram || {}).health || {};
      renderHealth("telegram-health", health);
      if (health.allowed_chats !== undefined) {
        $("telegram-health").appendChild(
          kvRow("Allowlisted chats", health.allowed_chats)
        );
      }
    }

    function renderServices(data) {
      renderVoice(data);
      renderVision(data);
      renderDelegation(data);
      renderScheduler(data);
      renderTelegram(data);
    }

    async function loadServices() {
      try {
        renderServices(await api("/api/services"));
      } catch (err) {
        for (const id of [
          "voice-health", "vision-health", "delegation-health",
          "scheduler-health", "telegram-health",
        ]) {
          const node = $(id);
          if (node) {
            node.className = "empty";
            node.textContent = err.message;
          }
        }
      }
    }

    async function cancelDelegation(taskId) {
      if (!taskId) return;
      if (!window.confirm("Cancel delegation " + taskId + "?")) return;
      try {
        await api(
          "/api/delegation/" + encodeURIComponent(taskId) + "/cancel",
          {method: "POST", body: "{}"}
        );
        await loadServices();
      } catch (err) {
        showError(err.message);
      }
    }

    async function tickSchedules() {
      if (!window.confirm(
        "Run every due schedule now? Tool schedules still pass the security pipeline."
      )) return;
      const note = $("schedules-note");
      $("schedules-tick").disabled = true;
      if (note) note.textContent = "Running due schedules...";
      try {
        const data = await api("/api/schedules/tick", {
          method: "POST",
          body: JSON.stringify({confirm: true}),
        });
        if (note) {
          note.textContent = (data.ran_count || 0) + " schedule(s) ran.";
        }
        await loadServices();
      } catch (err) {
        if (note) note.textContent = err.message;
        showError(err.message);
      } finally {
        $("schedules-tick").disabled = false;
      }
    }

    function renderPlans(items, health) {
      const root = $("plans");
      root.replaceChildren();
      if (!items || items.length === 0) {
        root.className = "empty";
        root.textContent = health && health.available === false
          ? (health.detail || "Planning unavailable.")
          : "No plans.";
        return;
      }
      root.className = "";
      for (const plan of items) {
        const item = text("div", null, "item");
        const head = text("div", null, "item-head");
        head.appendChild(text("strong", plan.goal || plan.id));
        head.appendChild(
          text("span", plan.status || "-", "badge " + badgeClass(plan.status))
        );
        item.appendChild(head);
        item.appendChild(
          text(
            "div",
            (plan.step_count || 0) + " steps | " + plan.id +
              (plan.task_id ? " | task " + plan.task_id : ""),
            "muted"
          )
        );
        item.addEventListener("click", () => showPlan(plan.id));
        root.appendChild(item);
      }
    }

    async function showPlan(id) {
      lastPlanDetailAt = Date.now();
      if (openPlanId !== id) {
        openPlanId = id;
        const loading = $("plan-detail");
        loading.replaceChildren();
        loading.className = "detail";
        loading.appendChild(text("div", "Loading plan...", "muted"));
      }
      try {
        const data = await api("/api/plans/" + encodeURIComponent(id));
        if (openPlanId !== id) return;
        renderPlanDetail(data.plan || {});
      } catch (err) {
        if (openPlanId === id) {
          $("plan-detail").replaceChildren(text("div", err.message, "error"));
        }
      }
    }

    function renderPlanDetail(plan) {
      const root = $("plan-detail");
      root.replaceChildren();
      root.className = "detail";
      root.appendChild(text("div", plan.goal || plan.id, "detail-title"));
      root.appendChild(
        text(
          "div",
          "status " + (plan.status || "-") + " | " +
            ((plan.steps || []).length) + " step(s)",
          "muted"
        )
      );
      if (plan.workspace_root) {
        root.appendChild(text("div", "workspace " + plan.workspace_root, "muted"));
      }
      if (plan.task_id) {
        root.appendChild(text("div", "task " + plan.task_id, "muted"));
      }
      for (const step of plan.steps || []) {
        const card = text("div", null, "step");
        card.appendChild(
          text(
            "div",
            "#" + step.sequence + " " + (step.description || step.tool_id)
          )
        );
        card.appendChild(
          text(
            "div",
            (step.tool_id || "-") + " | risk " + (step.risk_estimate || "-"),
            "meta"
          )
        );
        if (step.depends_on && step.depends_on.length) {
          card.appendChild(
            text("div", "depends on " + step.depends_on.join(", "), "meta")
          );
        }
        if (step.arguments_preview) {
          card.appendChild(text("pre", step.arguments_preview, "mono"));
        }
        root.appendChild(card);
      }
      const actions = text("div", null, "actions");
      if (plan.status === "draft") {
        const approve = text("button", "Approve plan", "primary");
        approve.addEventListener("click", () => approvePlan(plan.id));
        actions.appendChild(approve);
      } else if (plan.status === "ready") {
        const run = text("button", "Approve and run", "primary");
        run.disabled = runActive;
        run.addEventListener("click", () => runPlan(plan.id));
        actions.appendChild(run);
      }
      root.appendChild(actions);
    }

    async function approvePlan(id) {
      try {
        await api(
          "/api/plans/" + encodeURIComponent(id) + "/approve",
          {method: "POST", body: JSON.stringify({approved: true})}
        );
        await refresh();
      } catch (err) {
        showError(err.message);
      }
    }

    async function runPlan(id) {
      if (runActive) return;
      if (!confirm("Run this READY plan through TaskService?")) return;
      try {
        await api(
          "/api/plans/" + encodeURIComponent(id) + "/run",
          {method: "POST", body: JSON.stringify({approved: true})}
        );
        await refresh();
      } catch (err) {
        showError(err.message);
      }
    }

    function renderTasks(items, health) {
      const root = $("tasks");
      root.replaceChildren();
      if (!items || items.length === 0) {
        root.className = "empty";
        root.textContent = health && health.available === false
          ? (health.detail || "Task subsystem unavailable.")
          : "No tasks.";
        return;
      }
      root.className = "";
      for (const task of items) {
        const item = text("div", null, "item");
        const head = text("div", null, "item-head");
        head.appendChild(text("strong", task.goal || task.id));
        head.appendChild(
          text("span", task.state || "-", "badge " + badgeClass(task.state))
        );
        item.appendChild(head);
        item.appendChild(
          text(
            "div",
            (task.completed_steps || 0) + "/" + (task.total_steps || 0) +
              " steps | failed " + (task.failed_steps || 0) + " | " + task.id,
            "muted"
          )
        );
        if (task.error) {
          item.appendChild(text("div", String(task.error).slice(0, 160), "error"));
        }
        item.addEventListener("click", () => showTask(task.id));
        root.appendChild(item);
      }
    }

    async function showTask(id) {
      lastTaskDetailAt = Date.now();
      if (openTaskId !== id) {
        openTaskId = id;
        const loading = $("task-detail");
        loading.replaceChildren();
        loading.className = "detail";
        loading.appendChild(text("div", "Loading task...", "muted"));
      }
      try {
        const data = await api("/api/tasks/" + encodeURIComponent(id));
        if (openTaskId !== id) return;
        renderTaskDetail(data.task || {});
      } catch (err) {
        if (openTaskId === id) {
          $("task-detail").replaceChildren(text("div", err.message, "error"));
        }
      }
    }

    function renderTaskDetail(task) {
      const root = $("task-detail");
      root.replaceChildren();
      root.className = "detail";
      root.appendChild(text("div", task.goal || task.id, "detail-title"));
      root.appendChild(
        text(
          "div",
          "state " + (task.state || "-") + " | plan " + (task.plan_id || "-"),
          "muted"
        )
      );
      root.appendChild(
        text(
          "div",
          "progress " + (task.completed_steps || 0) + "/" +
            (task.total_steps || 0) + " | failed " + (task.failed_steps || 0),
          "muted"
        )
      );
      if (task.error) root.appendChild(text("div", task.error, "error"));
      const timeline = task.timeline || [];
      if (timeline.length) {
        root.appendChild(text("div", "Step timeline", "group-head"));
        const list = text("div", null, "timeline");
        for (const step of timeline) {
          const card = text("div", null, "step " + badgeClass(step.status));
          const head = text("div", null, "item-head");
          head.appendChild(
            text(
              "span",
              "#" + step.sequence + " " + (step.tool_id || "-")
            )
          );
          head.appendChild(
            text("span", step.status || "-", "badge " + badgeClass(step.status))
          );
          card.appendChild(head);
          if (step.description) {
            card.appendChild(text("div", step.description, "meta"));
          }
          const meta = [];
          if (step.risk_estimate) meta.push("risk " + step.risk_estimate);
          if (step.duration_ms !== null && step.duration_ms !== undefined) {
            meta.push(Math.round(step.duration_ms) + " ms");
          }
          if (meta.length) card.appendChild(text("div", meta.join(" | "), "meta"));
          if (step.error) card.appendChild(text("div", step.error, "error"));
          if (step.artifacts && step.artifacts.length) {
            card.appendChild(
              text("div", "artifacts: " + step.artifacts.join(", "), "meta")
            );
          }
          list.appendChild(card);
        }
        root.appendChild(list);
      }
      for (const result of (timeline.length ? [] : task.step_results || [])) {
        const card = text("div", null, "step " + (result.success ? "ok" : "bad"));
        card.appendChild(
          text(
            "div",
            "#" + result.sequence + " " + (result.tool_id || "-") +
              " | " + (result.success ? "ok" : "failed")
          )
        );
        if (result.error) card.appendChild(text("div", result.error, "error"));
        root.appendChild(card);
      }
      const actions = text("div", null, "actions");
      if (task.plan_id) {
        const view = text("button", "View plan", "");
        view.addEventListener("click", () => showPlan(task.plan_id));
        actions.appendChild(view);
      }
      if (["failed", "timed_out", "paused"].includes(task.state)) {
        const resume = text("button", "Approve and resume", "primary");
        resume.disabled = runActive;
        resume.addEventListener("click", () => resumeTask(task.id));
        actions.appendChild(resume);
      }
      if (["pending", "running", "paused"].includes(task.state)) {
        const cancel = text("button", "Cancel task", "danger");
        cancel.addEventListener("click", () => cancelTask(task.id));
        actions.appendChild(cancel);
      }
      root.appendChild(actions);
    }

    async function resumeTask(id) {
      if (runActive) return;
      if (!confirm("Resume this task with explicit approval?")) return;
      try {
        await api(
          "/api/tasks/" + encodeURIComponent(id) + "/resume",
          {method: "POST", body: JSON.stringify({approved: true})}
        );
        await refresh();
      } catch (err) {
        showError(err.message);
      }
    }

    async function cancelTask(id) {
      try {
        await api(
          "/api/tasks/" + encodeURIComponent(id) + "/cancel",
          {method: "POST", body: "{}"}
        );
        await refresh();
      } catch (err) {
        showError(err.message);
      }
    }

    function renderApprovals(items) {
      const root = $("approvals");
      root.replaceChildren();
      if (!items || items.length === 0) {
        root.className = "empty";
        root.textContent = "No pending approvals.";
        return;
      }
      root.className = "";
      const groups = new Map();
      for (const item of items) {
        const key = item.task_id || "unscoped";
        if (!groups.has(key)) groups.set(key, []);
        groups.get(key).push(item);
      }
      for (const [taskId, group] of groups) {
        if (taskId !== "unscoped") {
          root.appendChild(
            text("div", "Run " + taskId + " · " + group.length +
              (group.length === 1 ? " request" : " requests"), "group-head")
          );
        }
        for (const item of group) {
          const card = text("div", null, "approval");
          const head = text("div", null, "head");
          const title = document.createElement("div");
          title.appendChild(text("strong", item.tool_id));
          title.appendChild(text("span", "  " + (item.tool_name || ""), "muted"));
          head.appendChild(title);
          head.appendChild(text("span", item.risk_level, "risk"));
          card.appendChild(head);
          if (item.description) {
            card.appendChild(text("div", item.description, "muted"));
          }
          card.appendChild(
            text("div", "Risk: " + (item.risk_level || "unknown") + " · " +
              (item.reason || "approval required"), "muted")
          );
          if (item.session_id) {
            card.appendChild(text("div", "Session " + item.session_id, "muted"));
          }
          card.appendChild(text("pre", item.arguments_preview || "(no arguments)", "mono"));
          const actions = text("div", null, "actions");
          const approve = text("button", "Approve", "primary");
          const reject = text("button", "Reject", "danger");
          approve.addEventListener("click", () => decide(item.request_id, true));
          reject.addEventListener("click", () => decide(item.request_id, false));
          actions.appendChild(approve);
          actions.appendChild(reject);
          card.appendChild(actions);
          root.appendChild(card);
        }
      }
    }

    async function decide(requestId, approve) {
      try {
        const decision = approve ? "approve" : "reject";
        const path = "/api/approvals/" + encodeURIComponent(requestId) + "/" + decision;
        await api(path, {method: "POST"});
        await refresh();
      } catch (err) {
        showError(err.message);
      }
    }

    function subsystemStatus(health) {
      if (!health || Object.keys(health).length === 0) return "unknown";
      if (health.enabled === false) return "disabled";
      if (health.available === false) return "unavailable";
      return health.status || "unknown";
    }

    function renderSubsystems(state) {
      const root = $("subsystems");
      root.replaceChildren();
      root.className = "";
      for (const name of ["agent", "planning", "task"]) {
        const health = state[name] || {};
        const status = subsystemStatus(health);
        const row = text("div", null, "component");
        const label = document.createElement("div");
        label.appendChild(text("span", name));
        if (health.detail) {
          label.appendChild(text("div", health.detail, "component-note"));
        } else if (health.enabled === false) {
          label.appendChild(text("div", "disabled by configuration", "component-note"));
        }
        row.appendChild(label);
        row.appendChild(text("span", status.toUpperCase(), "badge " + badgeClass(status)));
        root.appendChild(row);
      }
    }

    function renderResult(result, kind, error) {
      const root = $("result");
      root.replaceChildren();
      if (!result) {
        if (error) {
          root.className = "";
          root.appendChild(text("div", error, "error"));
          return;
        }
        root.className = "empty";
        root.textContent = "No execution yet.";
        return;
      }
      root.className = "";
      const state = text("div", null, "component");
      state.appendChild(text("strong", "State"));
      state.appendChild(text("span", result.state || "-"));
      root.appendChild(state);
      const keys = kind === "task"
        ? ["task_id", "plan_id", "goal", "total_steps", "completed_steps",
           "failed_steps", "duration_ms", "summary"]
        : ["task_id", "provider", "model", "tool_calls", "failed_tool_calls",
           "duration_ms"];
      for (const key of keys) {
        if (result[key] === undefined || result[key] === null) continue;
        const row = text("div", null, "component");
        row.appendChild(text("span", key, "muted"));
        const value = key === "duration_ms" ? Math.round(result[key]) + " ms" : result[key];
        row.appendChild(text("span", value));
        root.appendChild(row);
      }
      const tokenSummary = runTokenSummary(result);
      if (tokenSummary) {
        const row = text("div", null, "component");
        row.appendChild(text("span", "usage", "muted"));
        row.appendChild(text("span", tokenSummary));
        root.appendChild(row);
      }
      for (const step of result.step_results || []) {
        const card = text("div", null, "step " + (step.success ? "ok" : "bad"));
        card.appendChild(
          text(
            "div",
            "#" + step.sequence + " " + (step.tool_id || "-") +
              " | " + (step.success ? "ok" : "failed")
          )
        );
        if (step.error) card.appendChild(text("div", step.error, "error"));
        root.appendChild(card);
      }
      if (result.final_text) root.appendChild(text("pre", result.final_text, "mono"));
      if (result.error) root.appendChild(text("div", result.error, "error"));
      if (error && error !== result.error) {
        root.appendChild(text("div", error, "error"));
      }
    }

    function render(state) {
      const signature = JSON.stringify(state);
      if (signature === lastStateSignature) return;
      lastStateSignature = signature;
      const status = state.status || {};
      const overall = (status.overall || "unknown").toUpperCase();
      const badge = $("overall");
      badge.textContent = overall;
      badge.className = "badge " + overall.toLowerCase();
      $("version").textContent = status.version ? ("v" + status.version) : "";
      const components = $("components");
      components.replaceChildren();
      if (!status.components || status.components.length === 0) {
        components.className = "empty";
        components.textContent = status.health_error || "No component health available.";
      } else {
        components.className = "";
        for (const item of status.components) {
          const row = text("div", null, "component");
          row.appendChild(text("span", item.component));
          row.appendChild(text("span", item.status, "badge " + String(item.status).toLowerCase()));
          components.appendChild(row);
        }
      }
      const run = state.run || {};
      runActive = !!run.active;
      $("run").disabled = runActive;
      $("retry").disabled = runActive;
      $("cancel").disabled = !runActive;
      const pending = (run.approvals || []).length;
      const approvalsBadge = $("approvals-count");
      approvalsBadge.hidden = pending === 0;
      approvalsBadge.textContent = pending + (pending === 1 ? " approval" : " approvals");
      const current = (state.agent && state.agent.current) || {};
      if (run.active && run.kind === "task") {
        $("run-state").textContent = "running task | plan " +
          (run.plan_id || "-") + " | task " + (run.task_id || "-");
      } else if (run.active) {
        const provider = current.provider
          ? " · " + current.provider + (current.model ? "/" + current.model : "")
          : "";
        $("run-state").textContent = "running · " + (current.state || "starting") +
          " · steps " + (current.steps || 0) + " · tools " + (current.tool_calls || 0) +
          " · failed " + (current.failed_tool_calls || 0) + provider;
      } else if (run.result) {
        const resultProvider = run.result.provider
          ? " · " + run.result.provider + (run.result.model ? "/" + run.result.model : "")
          : "";
        $("run-state").textContent = "finished · " +
          (run.result.state || "unknown") + resultProvider;
      } else if (run.error) {
        $("run-state").textContent = "failed · " + run.error;
      } else {
        $("run-state").textContent = "idle";
      }
      const runNode = $("run-state");
      if (runNode) {
        runNode.className = "muted run-state" +
          (run.active ? " running" : run.error ? " failed" : "");
      }
      renderOverview(state);
      renderMemoryView(state);
      latestRuns = state.runs || [];
      latestAgentHealth = state.agent || {};
      renderRuns(filteredRuns(), latestAgentHealth, latestRuns.length);
      renderPlans(state.plans || [], state.planning || {});
      renderTasks(state.tasks || [], state.task || {});
      renderSubsystems(state);
      renderApprovals(run.approvals || []);
      renderResult(run.result, run.kind, run.error);
      renderTimeline(run);
      if (activeView === "agent" && openRunId &&
          Date.now() - lastRunDetailAt > DETAIL_REFRESH_MS) {
        showRun(openRunId);
      }
      if (activeView === "plans" && openPlanId &&
          Date.now() - lastPlanDetailAt > DETAIL_REFRESH_MS) {
        showPlan(openPlanId);
      }
      if (activeView === "tasks" && openTaskId &&
          Date.now() - lastTaskDetailAt > DETAIL_REFRESH_MS) {
        showTask(openTaskId);
      }
    }

    function chatNote(message, isError) {
      const note = $("chat-note");
      if (!note) return;
      note.textContent = message || "";
      note.className = isError ? "error" : "muted";
    }

    function scrollChatToBottom() {
      const thread = $("chat-messages");
      if (thread) thread.scrollTop = thread.scrollHeight;
    }

    function renderChatSessions() {
      const root = $("chat-sessions");
      if (!root) return;
      root.replaceChildren();
      if (!chatSessions.length) {
        root.className = "empty chat-session-list";
        root.textContent = chatHistoryAvailable
          ? "No saved conversations yet."
          : "History unavailable — chatting in RAM only.";
        return;
      }
      root.className = "chat-session-list";
      for (const session of chatSessions) {
        const row = text(
          "div", null,
          "chat-session-row" + (session.id === chatSessionId ? " active" : "")
        );
        const open = text("button", null, "chat-session-open");
        open.type = "button";
        open.appendChild(text("strong", session.title || "Untitled conversation"));
        const when = session.updated_at
          ? String(session.updated_at).replace("T", " ").slice(0, 16)
          : "";
        const turns = session.turns || 0;
        open.appendChild(text(
          "span",
          turns + " turn" + (turns === 1 ? "" : "s") + (when ? " · " + when : ""),
          "muted"
        ));
        open.addEventListener("click", () => openChatSession(session.id));
        const remove = text("button", "×", "chat-session-delete");
        remove.type = "button";
        remove.setAttribute(
          "aria-label", "Delete conversation " + (session.title || "Untitled")
        );
        remove.title = "Delete conversation";
        remove.addEventListener("click", (event) => {
          event.stopPropagation();
          deleteChatSession(session);
        });
        row.appendChild(open);
        row.appendChild(remove);
        root.appendChild(row);
      }
    }

    function renderChat() {
      const root = $("chat-messages");
      if (!root) return;
      root.replaceChildren();
      if (!chatMessages.length) {
        const empty = text("div", null, "chat-empty");
        empty.appendChild(text("div", "GS", "chat-empty-mark"));
        empty.appendChild(text("p", "Say something to Great Sage."));
        empty.appendChild(text(
          "span",
          "Replies come from your configured AI provider. " +
            "No tools are attached to this conversation.",
          "muted"
        ));
        root.appendChild(empty);
      } else {
        for (const message of chatMessages) {
          const isUser = message.role === "user";
          const bubble = text(
            "div", null,
            "chat-bubble " + (isUser ? "user" : "assistant")
          );
          const head = text("div", null, "chat-bubble-head");
          head.appendChild(text("strong", isUser ? "You" : "Great Sage"));
          if (message.created_at) {
            const when = new Date(message.created_at);
            if (!Number.isNaN(when.getTime())) {
              head.appendChild(text(
                "span", when.toLocaleTimeString(), "muted"
              ));
            }
          }
          bubble.appendChild(head);
          bubble.appendChild(text(
            "div", message.content || "", "chat-bubble-body"
          ));
          root.appendChild(bubble);
        }
      }
      const active = chatSessions.find((item) => item.id === chatSessionId);
      setText(
        "chat-title",
        (active && active.title) ||
          (chatMessages.length ? "Conversation" : "New conversation")
      );
      setText(
        "chat-meta",
        chatHistoryAvailable
          ? "Tool-free · transcripts stay in local sage-chat.db"
          : "Tool-free · history unavailable, this session is RAM-only"
      );
      renderChatSessions();
      scrollChatToBottom();
    }

    function startNewChat() {
      if (chatSending) return;
      chatSessionId = null;
      chatMessages = [];
      chatLoaded = true;
      chatNote("", false);
      renderChat();
      const input = $("chat-input");
      if (input) input.focus();
    }

    async function loadChatSessions() {
      if (chatLoading) return null;
      chatLoading = true;
      try {
        const data = await api("/api/chat/sessions");
        chatSessions = data.sessions || [];
        chatHistoryAvailable = data.history_available !== false;
        chatHistoryDetail = data.history_detail || "";
        const note = $("chat-history-note");
        if (note) {
          note.textContent = chatHistoryAvailable
            ? ""
            : (chatHistoryDetail || "History storage unavailable; this session is RAM-only.");
        }
        renderChatSessions();
        return data;
      } catch (err) {
        chatNote(err.message, true);
        return null;
      } finally {
        chatLoading = false;
      }
    }

    async function fetchChatSession(id) {
      const data = await api("/api/chat/sessions/" + encodeURIComponent(id));
      chatSessionId = (data.session && data.session.id) || id;
      chatMessages = data.messages || [];
      chatHistoryAvailable = data.history_available !== false;
      chatHistoryDetail = data.history_detail || "";
      chatLoaded = true;
      return data;
    }

    async function openChatSession(id) {
      if (chatSending || chatLoading) return;
      chatLoading = true;
      try {
        await fetchChatSession(id);
        renderChat();
      } catch (err) {
        if (/not found/i.test(err.message)) {
          startNewChat();
          await loadChatSessions();
        } else {
          chatNote(err.message, true);
        }
      } finally {
        chatLoading = false;
      }
    }

    async function loadChat() {
      if (chatSending) return;
      const wasLoaded = chatLoaded;
      const data = await loadChatSessions();
      if (!data) return;
      if (!wasLoaded) {
        chatLoaded = true;
        if (chatSessions.length) {
          await openChatSession(chatSessions[0].id);
        } else {
          startNewChat();
        }
      } else {
        renderChat();
      }
    }

    async function refreshChat() {
      if (chatSending) return;
      const data = await loadChatSessions();
      if (!data) return;
      if (chatSessionId && chatSessions.some((item) => item.id === chatSessionId)) {
        await openChatSession(chatSessionId);
      } else if (chatSessions.length) {
        await openChatSession(chatSessions[0].id);
      } else {
        startNewChat();
      }
    }

    async function deleteChatSession(session) {
      if (chatSending) return;
      if (!confirm(
        "Delete saved conversation \"" +
          (session.title || "Untitled conversation") + "\"?"
      )) {
        return;
      }
      try {
        await api(
          "/api/chat/sessions/" + encodeURIComponent(session.id) + "/delete",
          {method: "POST", body: JSON.stringify({confirm: true})}
        );
        if (chatSessionId === session.id) {
          chatSessionId = null;
          chatMessages = [];
          chatNote("", false);
        }
        await loadChatSessions();
        renderChat();
      } catch (err) {
        chatNote(err.message, true);
        showError(err.message);
      }
    }

    async function clearChatHistory() {
      if (chatSending) return;
      if (!confirm(
        "Clear all saved conversations from this machine? This cannot be undone."
      )) {
        return;
      }
      try {
        await api("/api/chat/clear", {
          method: "POST", body: JSON.stringify({confirm: true}),
        });
        chatSessionId = null;
        chatMessages = [];
        chatSessions = [];
        chatNote("", false);
        await loadChatSessions();
        renderChat();
        const input = $("chat-input");
        if (input) input.focus();
      } catch (err) {
        chatNote(err.message, true);
        showError(err.message);
      }
    }

    async function refresh() {
      if (refreshing || document.hidden) return;
      refreshing = true;
      try {
        render(await api("/api/state"));
      } catch (err) {
        showError(err.message);
      } finally {
        refreshing = false;
      }
    }

    $("plan-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const goal = $("plan-goal").value.trim();
      const note = $("plan-create-note");
      if (!goal) {
        if (note) note.textContent = "Goal must not be empty.";
        return;
      }
      const payload = {goal};
      const workspaceId = $("plan-workspace").value;
      if (workspaceId) payload.workspace_id = workspaceId;
      $("plan-create").disabled = true;
      if (note) note.textContent = "Creating draft plan...";
      try {
        const data = await api("/api/plans", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        const plan = data.plan || {};
        $("plan-goal").value = "";
        if (note) note.textContent = "Draft plan created. Review and approve it.";
        openPlanId = plan.id || null;
        await refresh();
        if (openPlanId) showPlan(openPlanId);
      } catch (err) {
        if (note) note.textContent = err.message;
        showError(err.message);
      } finally {
        $("plan-create").disabled = false;
      }
    });

    $("workspace-scan-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const root = $("workspace-root").value.trim();
      const note = $("workspace-note");
      if (!root) {
        if (note) note.textContent = "Root must not be empty.";
        return;
      }
      $("workspace-scan").disabled = true;
      if (note) note.textContent = "Scanning...";
      try {
        const data = await api("/api/workspaces/scan", {
          method: "POST",
          body: JSON.stringify({root}),
        });
        const workspace = data.workspace || {};
        if (note) {
          note.textContent = "Scanned " + (workspace.name || workspace.root || "workspace") + ".";
        }
        $("workspace-root").value = "";
        await loadWorkspaces(true);
        await refresh();
      } catch (err) {
        if (note) note.textContent = err.message;
        showError(err.message);
      } finally {
        $("workspace-scan").disabled = false;
      }
    });

    $("run-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      showError("");
      const prompt = $("prompt").value.trim();
      if (!prompt) {
        showError("Prompt must not be empty.");
        return;
      }
      const payload = {prompt};
      const fields = [
        ["session_id", "session"],
        ["provider", "provider"],
        ["model", "model"],
      ];
      for (const [key, id] of fields) {
        const value = $(id).value.trim();
        if (value) payload[key] = value;
      }
      const steps = $("steps").value.trim();
      if (steps) payload.max_steps = Number(steps);
      $("run").disabled = true;
      try {
        await api("/api/agent", {method: "POST", body: JSON.stringify(payload)});
        await refresh();
      } catch (err) {
        showError(err.message);
        $("run").disabled = false;
      }
    });

    $("cancel").addEventListener("click", async () => {
      try {
        await api("/api/run/cancel", {method: "POST", body: "{}"});
        await refresh();
      } catch (err) {
        showError(err.message);
      }
    });

    $("retry").addEventListener("click", () => {
      if (!$("prompt").value.trim()) {
        showError("Prompt must not be empty.");
        return;
      }
      $("run-form").requestSubmit();
    });

    $("run-search").addEventListener("input", (event) => {
      runFilter = event.target.value;
      renderRuns(filteredRuns(), latestAgentHealth, latestRuns.length);
    });
    $("run-state-filter").addEventListener("change", (event) => {
      runStateFilter = event.target.value;
      renderRuns(filteredRuns(), latestAgentHealth, latestRuns.length);
    });

    document.querySelectorAll(".nav-item").forEach((button) => {
      button.addEventListener("click", () => showView(button.dataset.view, true));
    });

    $("quick-chat").addEventListener("click", () => {
      showView("chat");
      $("chat-input").focus();
    });
    $("quick-run").addEventListener("click", () => {
      showView("agent");
      $("prompt").focus();
    });
    $("quick-approvals").addEventListener("click", () => showView("approvals"));
    $("approvals-count").addEventListener("click", () => showView("approvals"));
    $("chat-new").addEventListener("click", () => startNewChat());
    $("chat-refresh").addEventListener("click", () => refreshChat());
    $("chat-clear").addEventListener("click", () => clearChatHistory());
    $("chat-input").addEventListener("keydown", (event) => {
      if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        $("chat-form").requestSubmit();
      }
    });
    $("chat-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      if (chatSending) return;
      const input = $("chat-input");
      const message = input.value.trim();
      if (!message) {
        chatNote("Message must not be empty.", true);
        return;
      }
      const previousId = chatSessionId;
      const priorSessionIds = new Set(chatSessions.map((item) => item.id));
      const optimistic = {
        role: "user",
        content: message,
        created_at: new Date().toISOString(),
      };
      chatMessages = chatMessages.concat([optimistic]);
      chatSending = true;
      $("chat-send").disabled = true;
      chatNote("Great Sage is thinking...", false);
      renderChat();
      const payload = {message};
      if (previousId) payload.session_id = previousId;
      try {
        const data = await api("/api/chat", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        chatSessionId = (data.session && data.session.id) || previousId;
        chatMessages = data.messages || [];
        chatHistoryAvailable = data.history_available !== false;
        chatHistoryDetail = data.history_detail || "";
        chatLoaded = true;
        input.value = "";
        chatNote("", false);
        await loadChatSessions();
        renderChat();
      } catch (err) {
        // A failed generation may still have saved the user's turn locally.
        chatMessages = chatMessages.filter((item) => item !== optimistic);
        await loadChatSessions();
        let targetId = previousId;
        if (!targetId) {
          const added = chatSessions.find((item) => !priorSessionIds.has(item.id));
          targetId = added ? added.id : null;
        }
        if (targetId) {
          try {
            await fetchChatSession(targetId);
          } catch (_) {
            if (!previousId) {
              chatSessionId = null;
              chatMessages = [];
            }
          }
        } else {
          chatSessionId = null;
          chatMessages = [];
        }
        chatNote(err.message, true);
        renderChat();
        showError(err.message);
      } finally {
        chatSending = false;
        $("chat-send").disabled = false;
        input.focus();
      }
    });
    $("memory-refresh").addEventListener("click", () => {
      loadMemories();
      refresh();
    });
    $("memory-reindex").addEventListener("click", async () => {
      const note = $("memory-note");
      const button = $("memory-reindex");
      if (!confirm(
        "Backfill missing embedding vectors for live memories using the " +
        "configured local Ollama embedding model?"
      )) {
        return;
      }
      button.disabled = true;
      if (note) note.textContent = "Reindexing embeddings locally...";
      try {
        const data = await api("/api/memories/reindex", {
          method: "POST",
          body: JSON.stringify({confirm: true, limit: 50}),
        });
        await refresh();
        await loadMemories();
        if (note) {
          note.textContent = "Reindexed " + (data.embedded || 0) +
            " memories (" + (data.failed || 0) + " failed) with " +
            (data.model || "embedding model") + ".";
        }
      } catch (err) {
        if (note) note.textContent = err.message;
        showError(err.message);
        button.disabled = false;
      }
    });

    $("memory-search-form").addEventListener("submit", (event) => {
      event.preventDefault();
      loadMemories();
    });

    $("activity-refresh").addEventListener("click", () => {
      loadActivity(true);
      loadLogs(true);
    });
    $("activity-form").addEventListener("submit", (event) => {
      event.preventDefault();
      loadActivity(true);
    });
    $("logs-form").addEventListener("submit", (event) => {
      event.preventDefault();
      loadLogs(true);
    });
    $("system-refresh").addEventListener("click", () => {
      loadSystem(true);
      loadTools(true);
      loadWorkspaces(true);
      refresh();
    });

    $("memory-add-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const content = $("memory-new-content").value.trim();
      const note = $("memory-add-note");
      if (!content) {
        if (note) note.textContent = "Content must not be empty.";
        return;
      }
      const payload = {
        content,
        type: $("memory-new-type").value,
        source: $("memory-new-source").value.trim() || "dashboard",
        provenance: $("memory-new-provenance").value.trim() || "user_explicit",
      };
      const confidence = $("memory-new-confidence").value.trim();
      if (confidence) payload.confidence = Number(confidence);
      const expires = $("memory-new-expires").value.trim();
      if (expires) payload.expires_at = expires;
      $("memory-add").disabled = true;
      try {
        const data = await api("/api/memories", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        $("memory-new-content").value = "";
        if (note) {
          note.textContent = "Saved " + (data.memory ? data.memory.id : "memory") + ".";
        }
        await loadMemories();
        await refresh();
      } catch (err) {
        if (note) note.textContent = err.message;
        showError(err.message);
      } finally {
        $("memory-add").disabled = false;
      }
    });
    $("theme-toggle").addEventListener("click", () => {
      applyTheme(document.documentElement.dataset.theme === "light" ? "dark" : "light");
    });

    $("services-refresh").addEventListener("click", () => loadServices());

    $("voice-transcribe-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const text = $("voice-transcribe-text").value.trim();
      const note = $("voice-note");
      if (!text) {
        if (note) note.textContent = "Text must not be empty.";
        return;
      }
      $("voice-transcribe").disabled = true;
      if (note) note.textContent = "Transcribing...";
      try {
        const data = await api("/api/voice/transcribe", {
          method: "POST",
          body: JSON.stringify({text}),
        });
        const transcript = data.transcript || {};
        if (note) {
          note.textContent = "Transcribed: " + (transcript.text || "") +
            " (" + (transcript.backend || "stt") + ", " +
            (transcript.text_chars || 0) + " chars)";
        }
        $("voice-transcribe-text").value = "";
        await loadServices();
      } catch (err) {
        if (note) note.textContent = err.message;
        showError(err.message);
      } finally {
        $("voice-transcribe").disabled = false;
      }
    });

    $("voice-speak-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const text = $("voice-speak-text").value.trim();
      const note = $("voice-speak-note");
      if (!text) {
        if (note) note.textContent = "Text must not be empty.";
        return;
      }
      $("voice-speak").disabled = true;
      if (note) note.textContent = "Synthesizing...";
      try {
        const data = await api("/api/voice/speak", {
          method: "POST",
          body: JSON.stringify({text}),
        });
        const speech = data.speech || {};
        if (note) {
          note.textContent = "Synthesized " + formatBytes(speech.size_bytes) +
            " (" + (speech.backend || "tts") + ", " +
            (speech.format || "wav") + "), stored locally.";
        }
        $("voice-speak-text").value = "";
        await loadServices();
      } catch (err) {
        if (note) note.textContent = err.message;
        showError(err.message);
      } finally {
        $("voice-speak").disabled = false;
      }
    });

    $("schedules-tick").addEventListener("click", tickSchedules);

    window.addEventListener("hashchange", () => {
      showView(location.hash.replace("#", ""), false);
    });
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) refresh();
    });

    showView(location.hash.replace("#", "") || "overview", false);
    refresh();
    setInterval(refresh, 1000);"""
