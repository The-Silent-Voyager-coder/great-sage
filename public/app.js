    const tokenMeta = document.querySelector('meta[name="greatsage-token"]');
    let token = tokenMeta ? tokenMeta.content : "";
    let tokenRefreshPromise = null;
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
    let chatProviders = [];
    let chatDefaultProvider = "mock";
    let latestPlans = [];
    let latestTasks = [];
    let latestPlanningHealth = {};
    let latestTaskHealth = {};
    let planQuery = "";
    let planStatusFilter = "";
    let planPage = 1;
    let planViewMode = "graph";
    let selectedPlanStepId = null;
    let lastRenderedPlan = null;
    let taskQuery = "";
    let taskStatusFilter = "";
    let taskPage = 1;
    const LEDGER_PAGE_SIZE = 6;
    const syncedRunIds = new Set();
    const syncedTaskSigs = new Map();
    const syncedPlanSigs = new Map();
    let syncBooted = false;
    let syncInProgress = false;

    function syncClient() {
      return window.GreatSageSync || null;
    }

    function syncIsActive() {
      const s = syncClient();
      return Boolean(s && s.isSignedIn());
    }

    function askConfirm(message, options = {}) {
      const backdrop = $("confirm-backdrop");
      const titleEl = $("confirm-title");
      const msgEl = $("confirm-message");
      const okBtn = $("confirm-ok");
      const cancelBtn = $("confirm-cancel");
      if (!backdrop || !titleEl || !msgEl || !okBtn || !cancelBtn) {
        return Promise.resolve(false);
      }
      const prevFocus = document.activeElement;
      titleEl.textContent = options.title || "Please confirm";
      msgEl.textContent = message || "Are you sure you want to continue?";
      okBtn.textContent = options.confirmLabel || "Confirm";
      okBtn.className = options.danger ? "danger" : "primary";
      cancelBtn.textContent = options.cancelLabel || "Cancel";
      backdrop.hidden = false;

      return new Promise((resolve) => {
        let settled = false;
        function cleanup(result) {
          if (settled) return;
          settled = true;
          backdrop.hidden = true;
          okBtn.removeEventListener("click", onOk);
          cancelBtn.removeEventListener("click", onCancel);
          backdrop.removeEventListener("click", onBackdrop);
          document.removeEventListener("keydown", onKey);
          if (prevFocus && typeof prevFocus.focus === "function") {
            try { prevFocus.focus(); } catch (_) {}
          }
          resolve(result);
        }
        function onOk() { cleanup(true); }
        function onCancel() { cleanup(false); }
        function onBackdrop(event) {
          if (event.target === backdrop) cleanup(false);
        }
        function onKey(event) {
          if (event.key === "Escape") {
            event.preventDefault();
            cleanup(false);
          } else if (event.key === "Tab") {
            const focusables = [cancelBtn, okBtn];
            const idx = focusables.indexOf(document.activeElement);
            if (event.shiftKey) {
              if (idx <= 0) {
                event.preventDefault();
                focusables[focusables.length - 1].focus();
              }
            } else if (idx === focusables.length - 1) {
              event.preventDefault();
              focusables[0].focus();
            }
          }
        }
        okBtn.addEventListener("click", onOk);
        cancelBtn.addEventListener("click", onCancel);
        backdrop.addEventListener("click", onBackdrop);
        document.addEventListener("keydown", onKey);
        cancelBtn.focus();
      });
    }

    let toastPaused = false;
    function hideToast() {
      if (errorTimer) { clearTimeout(errorTimer); errorTimer = null; }
      const toast = $("toast");
      if (toast) toast.classList.remove("show");
    }

    function showToast(message, kind = "error", durationMs = 6000) {
      const toast = $("toast");
      const msgEl = $("toast-msg");
      if (!toast || !msgEl) return;
      if (!message) {
        hideToast();
        return;
      }
      msgEl.textContent = message;
      toast.className = "toast show " + kind;
      if (errorTimer) clearTimeout(errorTimer);
      errorTimer = setTimeout(function tick() {
        if (toastPaused) {
          errorTimer = setTimeout(tick, 1200);
          return;
        }
        hideToast();
      }, durationMs);
    }

    function showError(message, options = {}) {
      if (options.inAgent) {
        const node = $("run-error");
        if (node) node.textContent = message || "";
      }
      showToast(message || "", "error", 8000);
    }

    function showSuccess(message) {
      showToast(message || "", "success", 3600);
    }

    async function refreshSessionToken() {
      if (tokenRefreshPromise) return tokenRefreshPromise;
      tokenRefreshPromise = (async () => {
        const res = await fetch("/api/token", {
          method: "GET",
          headers: {"X-GreatSage-Client": "observatory"},
          cache: "no-store",
        });
        if (!res.ok) throw new Error("Unable to refresh session token (HTTP " + res.status + ")");
        const data = await res.json();
        if (!data || typeof data.token !== "string" || !data.token) {
          throw new Error("Server returned an invalid session token.");
        }
        token = data.token;
        if (tokenMeta) tokenMeta.content = token;
        return token;
      })();
      try {
        return await tokenRefreshPromise;
      } finally {
        tokenRefreshPromise = null;
      }
    }

    async function api(path, options = {}, retriedToken = false) {
      if (!token || token === "__GREATSAGE_TOKEN__") {
        await refreshSessionToken();
      }
      const headers = Object.assign(
        {"X-GreatSage-Token": token, "Content-Type": "application/json"},
        options.headers || {}
      );
      const response = await fetch(path, Object.assign({}, options, {headers}));
      let body = null;
      try { body = await response.json(); } catch (_) {}
      if (
        response.status === 403 &&
        !retriedToken &&
        body &&
        (body.code === "token_mismatch" || body.error === "forbidden")
      ) {
        try {
          await refreshSessionToken();
          return await api(path, options, true);
        } catch (_) {
          // Fall through to report the original 403 error clearly.
        }
      }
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
        if (total) {
          root.textContent = "No results on this page.";
        } else if (data.recall_reason === "query_only_stopwords") {
          root.textContent = "Query only contained stopwords; no memories scored.";
        } else if (Number(data.gated_out || 0) > 0) {
          root.textContent = "No memories passed recall gating (" + data.gated_out + " gated out).";
        } else {
          root.textContent = "No memories match.";
        }
        return;
      }
      root.className = "";
      const gatedOut = Number(data.gated_out || 0);
      const headerParts = [
        total + (total === 1 ? " memory" : " memories"),
        data.semantic ? "semantic" : "",
        gatedOut ? gatedOut + " gated out" : "",
        data.recall_reason === "query_only_stopwords" ? "query had only stopwords" : "",
      ].filter(Boolean);
      root.appendChild(text("div", headerParts.join(" \u00b7 "), "group-head"));
      for (const item of items) {
        const card = text("div", null, "item");
        const head = text("div", null, "item-head");
        head.appendChild(text("strong", item.id));
        if (typeof item.score === "number") {
          head.appendChild(text("span", "score " + item.score.toFixed(2), "memory-score"));
        }
        head.appendChild(text("span", item.type || "-", "badge"));
        card.appendChild(head);
        card.appendChild(
          text(
            "div",
            (item.source || "-") + " \u00b7 " + (item.provenance || "-") +
              " \u00b7 confidence " + (item.confidence ?? "-") +
              (item.metadata && Number.isInteger(item.metadata.chunk_index)
                ? " \u00b7 chunk " + (item.metadata.chunk_index + 1) + "/" + (item.metadata.chunk_count || "?") +
                  (item.metadata.short_hash ? " \u00b7 " + item.metadata.short_hash : "")
                : ""),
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
        ["document", memory.metadata && memory.metadata.document_name],
        ["chunk", memory.metadata && Number.isInteger(memory.metadata.chunk_index)
          ? (memory.metadata.chunk_index + 1) + " / " + (memory.metadata.chunk_count || "?")
          : null],
        ["sha256", memory.metadata && memory.metadata.short_hash],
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
          const updated = await api(
            "/api/memories/" + encodeURIComponent(memory.id) + "/update",
            {method: "POST", body: JSON.stringify({content: area.value})}
          );
          if (syncIsActive() && updated?.memory) {
            syncClient().saveMemory({...memory, ...updated.memory, content: area.value}).catch((e) => showError("Cloud sync failed: " + e.message));
          }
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
      const ok = await askConfirm(
        "Soft-delete this memory? It stays auditable but disappears from lists.",
        {title: "Delete memory", confirmLabel: "Delete", danger: true}
      );
      if (!ok) return;
      try {
        await api(
          "/api/memories/" + encodeURIComponent(id) + "/delete",
          {method: "POST", body: JSON.stringify({confirm: true})}
        );
        if (syncIsActive()) {
          syncClient().softDeleteMemory(id).catch((e) => showError("Cloud sync failed: " + e.message));
        }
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
      if (view === "overview") loadEvolution();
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
        loadTraces();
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

    let allToolsData = null;
    function renderFilteredTools() {
      const data = allToolsData || { tools: [], recent: [] };
      const all = Array.isArray(data.tools) ? data.tools : [];
      const q = ($("tools-search")?.value || "").trim().toLowerCase();
      const cat = ($("tools-category")?.value || "").trim().toLowerCase();
      const filtered = all.filter((t) => {
        if (cat && String(t.category || "other").toLowerCase() !== cat) return false;
        if (q) {
          const hay = `${t.id || ""} ${t.name || ""} ${t.category || ""} ${t.description || ""}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      });
      const summaryEl = $("tools-summary");
      if (summaryEl) {
        const risks = data.risks || {};
        const safeLow = (risks.safe || 0) + (risks.low || 0);
        const askGated = (risks.medium || 0) + (risks.high || 0);
        const tok = data.est_tokens ? " \u00b7 ~" + data.est_tokens + " tok full catalog" : "";
        summaryEl.textContent = filtered.length + " of " + all.length + " executable tools \u00b7 " +
          safeLow + " safe/low \u00b7 " + askGated + " ASK-gated" + tok;
      }
      const root = $("tools-list");
      if (!root) return;
      root.replaceChildren();
      if (data.available === false) {
        root.className = "empty";
        root.textContent = data.detail || "Tool inventory unavailable.";
      } else if (!filtered.length) {
        root.className = "empty";
        root.textContent = all.length ? "No tools match your filter." : "No tools registered.";
      } else {
        root.className = "scroll-list";
        for (const tool of filtered) {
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
            "div", tool.id + " \u00b7 " + (tool.category || "other"), "component-note"
          ));
          if (tool.description) {
            label.appendChild(text("div", tool.description, "component-note"));
          }
          row.appendChild(label);
          root.appendChild(row);
        }
      }
    }

    function renderTools(data) {
      allToolsData = data;
      const tools = data.tools || [];
      const signature = JSON.stringify([
        tools, data.recent || [], data.available, data.detail,
      ]);
      if (signature === toolsSignature) return;
      toolsSignature = signature;
      const catSelect = $("tools-category");
      if (catSelect) {
        const prev = catSelect.value;
        const cats = Array.from(new Set(tools.map((t) => String(t.category || "other")))).sort();
        catSelect.replaceChildren();
        const allOpt = document.createElement("option");
        allOpt.value = "";
        allOpt.textContent = "All categories (" + cats.length + ")";
        catSelect.appendChild(allOpt);
        for (const c of cats) {
          const opt = document.createElement("option");
          opt.value = c;
          opt.textContent = c + " (" + tools.filter((t) => String(t.category || "other") === c).length + ")";
          catSelect.appendChild(opt);
        }
        catSelect.value = cats.includes(prev) ? prev : "";
      }
      renderFilteredTools();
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
      if (health.bounds_validator) {
        $("vision-health").appendChild(kvRow("Bounds validator", health.bounds_validator));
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
      const ok = await askConfirm(
        "Cancel delegation " + taskId + "?",
        {title: "Cancel delegation", confirmLabel: "Cancel delegation", danger: true}
      );
      if (!ok) return;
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
      const ok = await askConfirm(
        "Run every due schedule now? Tool schedules still pass the security pipeline.",
        {title: "Run due schedules", confirmLabel: "Run now"}
      );
      if (!ok) return;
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

    function filteredPlans() {
      const q = planQuery.trim().toLowerCase();
      return latestPlans.filter((plan) => {
        if (planStatusFilter && String(plan.status || "").toLowerCase() !== planStatusFilter) {
          return false;
        }
        if (q) {
          const hay = [plan.goal, plan.id, plan.task_id, plan.workspace_root].join(" ").toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      });
    }

    function renderPlans(items, health) {
      const root = $("plans");
      const meta = $("plans-meta");
      const pager = $("plans-pager");
      const pageInfo = $("plans-page-info");
      const prevBtn = $("plans-prev");
      const nextBtn = $("plans-next");
      root.replaceChildren();

      const totalAll = latestPlans.length;
      const list = items || [];
      const totalFiltered = list.length;
      const totalPages = Math.max(1, Math.ceil(totalFiltered / LEDGER_PAGE_SIZE));
      if (planPage > totalPages) planPage = totalPages;
      if (planPage < 1) planPage = 1;
      const start = (planPage - 1) * LEDGER_PAGE_SIZE;
      const slice = list.slice(start, start + LEDGER_PAGE_SIZE);

      if (meta) {
        meta.textContent = totalAll === 0
          ? ""
          : "Showing " + slice.length + " of " + totalFiltered +
            (totalFiltered !== totalAll ? " matching (" + totalAll + " total)" : " plan(s)");
      }
      if (pager && pageInfo && prevBtn && nextBtn) {
        pager.hidden = totalFiltered <= LEDGER_PAGE_SIZE;
        pageInfo.textContent = "Page " + planPage + " of " + totalPages;
        prevBtn.disabled = planPage <= 1;
        nextBtn.disabled = planPage >= totalPages;
      }

      if (totalFiltered === 0) {
        root.className = "empty";
        if (totalAll > 0 && (planQuery.trim() || planStatusFilter)) {
          root.appendChild(text("div", "No plans match your current filter.", "muted"));
          const reset = text("button", "Reset filters", "");
          reset.type = "button";
          reset.addEventListener("click", () => {
            planQuery = "";
            planStatusFilter = "";
            planPage = 1;
            const input = $("plan-search");
            if (input) input.value = "";
            document.querySelectorAll("#plan-status-tabs .seg-btn").forEach((b) => {
              const active = b.dataset.status === "";
              b.classList.toggle("active", active);
              b.setAttribute("aria-selected", active ? "true" : "false");
            });
            renderPlans(filteredPlans(), latestPlanningHealth);
          });
          const actions = text("div", null, "actions");
          actions.appendChild(reset);
          root.appendChild(actions);
        } else {
          root.textContent = health && health.available === false
            ? (health.detail || "Planning unavailable.")
            : "No plans yet. Create a draft plan above to get started.";
        }
        return;
      }
      root.className = "";
      for (const plan of slice) {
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
            "muted tabular"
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
        selectedPlanStepId = null;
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

    function buildStepGraphSvg(steps, statusByStepId) {
      const SVG_NS = "http://www.w3.org/2000/svg";
      const el = (tag, attrs = {}) => {
        const node = document.createElementNS(SVG_NS, tag);
        for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
        return node;
      };
      const nodeW = 148;
      const nodeH = 62;
      const gapX = 28;
      const pad = 12;
      const cols = Math.min(4, Math.max(1, steps.length));
      const rows = Math.ceil(steps.length / cols);
      const totalW = pad * 2 + cols * nodeW + (cols - 1) * gapX;
      const gapY = 26;
      const totalH = pad * 2 + rows * nodeH + (rows - 1) * gapY;

      const wrap = text("div", null, "step-graph-wrap");
      const svg = el("svg", {
        viewBox: "0 0 " + totalW + " " + totalH,
        class: "step-graph-svg",
        role: "img",
        "aria-label": "Plan step dependency graph",
      });

      const coords = new Map();
      steps.forEach((step, idx) => {
        const row = Math.floor(idx / cols);
        const colInRow = idx % cols;
        const x = pad + colInRow * (nodeW + gapX);
        const y = pad + row * (nodeH + gapY);
        coords.set(step.id, {x, y, cx: x + nodeW / 2, cy: y + nodeH / 2, row, idx});
      });

      steps.forEach((step, idx) => {
        const to = coords.get(step.id);
        const deps = Array.isArray(step.depends_on) && step.depends_on.length
          ? step.depends_on
          : (idx > 0 ? [steps[idx - 1].id] : []);
        deps.forEach((depId) => {
          const from = coords.get(depId);
          if (!from || !to) return;
          let d;
          if (from.row === to.row) {
            d = "M" + (from.x + nodeW) + "," + from.cy + " L" + to.x + "," + to.cy;
          } else {
            const midY = from.y + nodeH + gapY / 2;
            d = "M" + from.cx + "," + (from.y + nodeH) +
              " L" + from.cx + "," + midY +
              " L" + to.cx + "," + midY +
              " L" + to.cx + "," + to.y;
          }
          svg.appendChild(el("path", {d, class: "sg-edge"}));
        });
      });

      steps.forEach((step) => {
        const pos = coords.get(step.id);
        const stepStatus = statusByStepId.get(step.id) || "";
        const risk = String(step.risk_estimate || "low").toLowerCase();
        const cls = "sg-node risk-" + risk +
          (stepStatus ? " status-" + stepStatus : "") +
          (selectedPlanStepId === step.id ? " selected" : "");
        const g = el("g", {
          class: cls,
          tabindex: "0",
          role: "button",
          "aria-label": "Step " + step.sequence + " " + (step.tool_id || "") + " risk " + risk + (stepStatus ? " status " + stepStatus : ""),
        });
        g.appendChild(el("rect", {x: pos.x, y: pos.y, width: nodeW, height: nodeH, rx: 8, class: "sg-rect"}));
        const t1 = el("text", {x: pos.x + 10, y: pos.y + 18, class: "sg-title"});
        t1.textContent = "#" + step.sequence + " · " + String(step.tool_id || "step").slice(0, 18);
        g.appendChild(t1);
        const t2 = el("text", {x: pos.x + 10, y: pos.y + 34, class: "sg-sub"});
        t2.textContent = String(step.description || "").slice(0, 22);
        g.appendChild(t2);
        const t3 = el("text", {x: pos.x + 10, y: pos.y + 50, class: "sg-risk"});
        t3.textContent = stepStatus ? (risk + " · " + stepStatus) : ("risk: " + risk);
        g.appendChild(t3);

        const selectNode = () => {
          selectedPlanStepId = step.id;
          if (lastRenderedPlan) renderPlanDetail(lastRenderedPlan);
          const card = document.querySelector('.step[data-step-id="' + CSS.escape(step.id) + '"]');
          if (card) card.scrollIntoView({behavior: "smooth", block: "nearest"});
        };
        g.addEventListener("click", selectNode);
        g.addEventListener("keydown", (event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            selectNode();
          }
        });
        svg.appendChild(g);
      });

      wrap.appendChild(svg);
      return wrap;
    }

    function renderPlanDetail(plan) {
      lastRenderedPlan = plan;
      const root = $("plan-detail");
      root.replaceChildren();
      root.className = "detail";
      root.appendChild(text("div", plan.goal || plan.id, "detail-title"));
      root.appendChild(
        text(
          "div",
          "status " + (plan.status || "-") + " | " +
            ((plan.steps || []).length) + " step(s)",
          "muted tabular"
        )
      );
      if (plan.workspace_root) {
        root.appendChild(text("div", "workspace " + plan.workspace_root, "muted"));
      }
      if (plan.task_id) {
        root.appendChild(text("div", "task " + plan.task_id, "muted"));
      }

      const statusByStepId = new Map();
      if (plan.task_id) {
        const linkedTask = latestTasks.find((t) => t.id === plan.task_id);
        for (const r of linkedTask?.step_results || []) {
          statusByStepId.set(r.step_id, r.success ? "completed" : "failed");
        }
      }

      const steps = plan.steps || [];
      if (planViewMode === "graph" && steps.length) {
        root.appendChild(buildStepGraphSvg(steps, statusByStepId));
      }

      for (const step of steps) {
        const card = text("div", null, "step" + (selectedPlanStepId === step.id ? " selected" : ""));
        card.dataset.stepId = step.id || "";
        card.appendChild(
          text(
            "div",
            "#" + step.sequence + " " + (step.description || step.tool_id)
          )
        );
        const stepStatus = statusByStepId.get(step.id);
        card.appendChild(
          text(
            "div",
            (step.tool_id || "-") + " | risk " + (step.risk_estimate || "-") +
              (stepStatus ? " | " + stepStatus : ""),
            "meta tabular"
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
        if (step.rollback_hint) {
          card.appendChild(text("div", "rollback: " + step.rollback_hint, "meta"));
        }
        card.addEventListener("click", () => {
          selectedPlanStepId = step.id;
          renderPlanDetail(plan);
        });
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
        const data = await api(
          "/api/plans/" + encodeURIComponent(id) + "/approve",
          {method: "POST", body: JSON.stringify({approved: true})}
        );
        if (syncIsActive() && data?.plan) {
          syncClient().savePlan(data.plan).catch((e) => showError("Cloud sync failed: " + e.message));
        }
        await refresh();
      } catch (err) {
        showError(err.message);
      }
    }

    async function runPlan(id) {
      if (runActive) return;
      const ok = await askConfirm(
        "Run this READY plan through the secure tool pipeline? Medium and high-risk steps will pause for approval.",
        {title: "Run approved plan", confirmLabel: "Run plan"}
      );
      if (!ok) return;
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

    function filteredTasks() {
      const q = taskQuery.trim().toLowerCase();
      return latestTasks.filter((task) => {
        if (taskStatusFilter && String(task.state || "").toLowerCase() !== taskStatusFilter) {
          return false;
        }
        if (q) {
          const hay = [task.goal, task.id, task.plan_id, task.error].join(" ").toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      });
    }

    function renderTasks(items, health) {
      const root = $("tasks");
      const meta = $("tasks-meta");
      const pager = $("tasks-pager");
      const pageInfo = $("tasks-page-info");
      const prevBtn = $("tasks-prev");
      const nextBtn = $("tasks-next");
      root.replaceChildren();

      const totalAll = latestTasks.length;
      const list = items || [];
      const totalFiltered = list.length;
      const totalPages = Math.max(1, Math.ceil(totalFiltered / LEDGER_PAGE_SIZE));
      if (taskPage > totalPages) taskPage = totalPages;
      if (taskPage < 1) taskPage = 1;
      const start = (taskPage - 1) * LEDGER_PAGE_SIZE;
      const slice = list.slice(start, start + LEDGER_PAGE_SIZE);

      if (meta) {
        meta.textContent = totalAll === 0
          ? ""
          : "Showing " + slice.length + " of " + totalFiltered +
            (totalFiltered !== totalAll ? " matching (" + totalAll + " total)" : " task(s)");
      }
      if (pager && pageInfo && prevBtn && nextBtn) {
        pager.hidden = totalFiltered <= LEDGER_PAGE_SIZE;
        pageInfo.textContent = "Page " + taskPage + " of " + totalPages;
        prevBtn.disabled = taskPage <= 1;
        nextBtn.disabled = taskPage >= totalPages;
      }

      if (totalFiltered === 0) {
        root.className = "empty";
        if (totalAll > 0 && (taskQuery.trim() || taskStatusFilter)) {
          root.appendChild(text("div", "No tasks match your current filter.", "muted"));
          const reset = text("button", "Reset filters", "");
          reset.type = "button";
          reset.addEventListener("click", () => {
            taskQuery = "";
            taskStatusFilter = "";
            taskPage = 1;
            const input = $("task-search");
            if (input) input.value = "";
            document.querySelectorAll("#task-status-tabs .seg-btn").forEach((b) => {
              const active = b.dataset.status === "";
              b.classList.toggle("active", active);
              b.setAttribute("aria-selected", active ? "true" : "false");
            });
            renderTasks(filteredTasks(), latestTaskHealth);
          });
          const actions = text("div", null, "actions");
          actions.appendChild(reset);
          root.appendChild(actions);
        } else {
          root.textContent = health && health.available === false
            ? (health.detail || "Task subsystem unavailable.")
            : "No tasks yet. Approve and run a plan to create one.";
        }
        return;
      }
      root.className = "";
      for (const task of slice) {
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
            "muted tabular"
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
          "muted tabular"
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
          if (meta.length) card.appendChild(text("div", meta.join(" | "), "meta tabular"));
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
        view.addEventListener("click", () => {
          showView("plans", true);
          showPlan(task.plan_id);
        });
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
      const ok = await askConfirm(
        "Resume this task with explicit approval?",
        {title: "Resume task", confirmLabel: "Resume"}
      );
      if (!ok) return;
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
      const navApprovals = $("nav-badge-approvals");
      if (navApprovals) {
        navApprovals.hidden = pending === 0;
        navApprovals.textContent = String(pending);
      }
      const approvalBanner = $("agent-approval-banner");
      const approvalBannerText = $("agent-approval-banner-text");
      if (approvalBanner) {
        approvalBanner.hidden = pending === 0;
        if (approvalBannerText && pending > 0) {
          approvalBannerText.textContent = pending === 1
            ? "Paused — 1 action is waiting for your approval."
            : "Paused — " + pending + " actions are waiting for your approval.";
        }
      }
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
      latestPlans = state.plans || [];
      latestTasks = state.tasks || [];
      latestPlanningHealth = state.planning || {};
      latestTaskHealth = state.task || {};
      const activePlans = latestPlans.filter((p) => p.status === "ready" || p.status === "running").length;
      const navPlans = $("nav-badge-plans");
      if (navPlans) {
        navPlans.hidden = activePlans === 0;
        navPlans.textContent = String(activePlans);
      }
      const runningTasks = latestTasks.filter((t) => t.state === "running").length;
      const navTasks = $("nav-badge-tasks");
      if (navTasks) {
        navTasks.hidden = runningTasks === 0;
        navTasks.textContent = String(runningTasks);
      }
      renderRuns(filteredRuns(), latestAgentHealth, latestRuns.length);
      renderPlans(filteredPlans(), latestPlanningHealth);
      renderTasks(filteredTasks(), latestTaskHealth);
      renderSubsystems(state);
      renderApprovals(run.approvals || []);
      renderResult(run.result, run.kind, run.error);
      renderTimeline(run);
      // Persist newly finished terminal runs / tasks / plan transitions once when signed in
      if (syncIsActive()) {
        for (const r of latestRuns) {
          if (r.task_id && !syncedRunIds.has(r.task_id) && ["completed", "failed", "cancelled", "timed_out", "limit_reached"].includes(r.state)) {
            syncedRunIds.add(r.task_id);
            syncClient().saveAgentRun(r).catch(() => {});
          }
        }
        for (const p of latestPlans) {
          const sig = p.status + ":" + (p.task_id || "");
          if (syncedPlanSigs.get(p.id) !== sig) {
            syncedPlanSigs.set(p.id, sig);
            syncClient().savePlan(p).catch(() => {});
          }
        }
        for (const t of latestTasks) {
          const sig = t.state + ":" + (t.completed_steps || 0) + ":" + (t.failed_steps || 0);
          if (syncedTaskSigs.get(t.id) !== sig && ["completed", "failed", "cancelled", "timed_out"].includes(t.state)) {
            syncedTaskSigs.set(t.id, sig);
            const parentPlan = latestPlans.find((p) => p.id === t.plan_id) || null;
            syncClient().saveTask(t, parentPlan).catch(() => {});
          }
        }
      }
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

    function autoSizeChatInput() {
      const el = $("chat-input");
      if (!el) return;
      el.style.height = "auto";
      const next = Math.min(220, Math.max(74, el.scrollHeight));
      el.style.height = next + "px";
      const counter = $("chat-char-count");
      if (counter) {
        const len = el.value.length;
        counter.hidden = len < 6500;
        counter.textContent = len + " / 8000";
        counter.classList.toggle("near-limit", len >= 7500);
      }
    }

    async function copyTextSafe(value, button) {
      const str = String(value || "");
      if (!str) return;
      try {
        await navigator.clipboard.writeText(str);
        if (button) {
          const prev = button.textContent;
          button.textContent = "Copied";
          setTimeout(() => { button.textContent = prev; }, 1400);
        }
      } catch (_) {
        showToast("Clipboard unavailable in this browser context.", "info", 3200);
      }
    }

    const CHAT_STARTERS = [
      "What can you help me with here?",
      "Help me break down a feature into safe steps",
      "Explain how approvals and tool risk levels work",
    ];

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
          "Replies come from your selected AI provider. " +
            "Conversation only — no tools are attached.",
          "muted"
        ));
        const chips = text("div", null, "quick-prompts");
        for (const starter of CHAT_STARTERS) {
          const chip = text("button", starter, "prompt-chip");
          chip.type = "button";
          chip.addEventListener("click", () => {
            const input = $("chat-input");
            if (!input) return;
            input.value = starter;
            autoSizeChatInput();
            input.focus();
          });
          chips.appendChild(chip);
        }
        empty.appendChild(chips);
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
          const headRight = text("div", null, "chat-bubble-actions");
          if (message.created_at) {
            const when = new Date(message.created_at);
            if (!Number.isNaN(when.getTime())) {
              headRight.appendChild(text(
                "span", when.toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"}), "muted"
              ));
            }
          }
          if (!isUser && message.content) {
            const copyBtn = text("button", "Copy", "chat-copy-btn");
            copyBtn.type = "button";
            copyBtn.setAttribute("aria-label", "Copy reply");
            copyBtn.addEventListener("click", () => copyTextSafe(message.content, copyBtn));
            headRight.appendChild(copyBtn);
          }
          head.appendChild(headRight);
          bubble.appendChild(head);
          if (isUser && ((Array.isArray(message.attachments) && message.attachments.length) || (Array.isArray(message.media) && message.media.length))) {
            const attRow = text("div", null, "bubble-attachments");
            for (const att of (message.attachments || [])) {
              const label = (att.name || "file") +
                (att.lines ? " \u00b7 " + att.lines + "L" : "") +
                (att.redacted ? " \u00b7 redacted" : "") +
                (att.truncated ? " \u00b7 truncated" : "");
              attRow.appendChild(text("span", label, "attach-chip"));
            }
            for (const m of (message.media || [])) {
              const chip = text("span", null, "attach-chip" + (m.preview_url ? " media-chip" : ""));
              if (m.preview_url && /^data:image\/(?:png|jpeg|webp|gif);base64,/.test(m.preview_url)) {
                const img = document.createElement("img");
                img.src = m.preview_url;
                img.alt = m.name || "media";
                img.className = "attach-thumb";
                chip.appendChild(img);
              }
              const label = m.kind === "video"
                ? (m.name || "video") + " \u00b7 VIDEO \u00b7 " + (m.frame_count || 0) + " frames" + (m.duration_sec != null ? " \u00b7 " + m.duration_sec + "s" : "")
                : (m.name || "photo") + " \u00b7 PHOTO" + (m.width && m.height ? " \u00b7 " + m.width + "x" + m.height : "");
              chip.appendChild(text("span", label));
              attRow.appendChild(chip);
            }
            bubble.appendChild(attRow);
          }
          bubble.appendChild(text(
            "div", message.content || "", "chat-bubble-body"
          ));
          if (!isUser && (message.provider || message.model)) {
            const parts = [];
            parts.push((message.provider || "provider") + (message.model ? " / " + message.model : ""));
            if (message.usage && typeof message.usage === "object") {
              if (Number.isFinite(message.usage.total_tokens)) {
                parts.push(message.usage.total_tokens + " tokens");
              } else if (Number.isFinite(message.usage.prompt_tokens) || Number.isFinite(message.usage.completion_tokens)) {
                parts.push(
                  (message.usage.prompt_tokens ?? "?") + " in · " +
                  (message.usage.completion_tokens ?? "?") + " out"
                );
              }
            }
            bubble.appendChild(text("div", parts.join(" · "), "chat-bubble-meta"));
          }
          root.appendChild(bubble);
        }
        if (chatSending) {
          const thinking = text("div", null, "chat-bubble assistant thinking");
          const head = text("div", null, "chat-bubble-head");
          head.appendChild(text("strong", "Great Sage"));
          thinking.appendChild(head);
          const body = text("div", null, "chat-bubble-body");
          body.setAttribute("aria-label", "Generating reply");
          for (let i = 0; i < 3; i++) body.appendChild(text("span", null, "thinking-dot"));
          thinking.appendChild(body);
          root.appendChild(thinking);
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
        syncIsActive()
          ? "Tool-free · synced to your cloud account"
          : "Tool-free · session memory (sign in to persist)"
      );
      renderChatSessions();
      scrollChatToBottom();
    }

    function syncChatModelOptions() {
      const providerSel = $("chat-provider");
      const modelSel = $("chat-model");
      if (!providerSel || !modelSel) return;
      const pid = providerSel.value === "auto" ? chatDefaultProvider : (providerSel.value || chatDefaultProvider);
      const info = chatProviders.find((p) => p.id === pid);
      const models = info && Array.isArray(info.models) ? info.models : (info && info.model ? [info.model] : []);
      const storageKey = "greatsage-chat-model:" + pid;
      let saved = "";
      try { saved = localStorage.getItem(storageKey) || ""; } catch (_) {}
      modelSel.replaceChildren();
      const defOpt = document.createElement("option");
      defOpt.value = "";
      defOpt.textContent = info && info.model ? "Default (" + info.model + ")" : "Provider default";
      modelSel.appendChild(defOpt);
      for (const m of models) {
        if (!m || m === (info && info.model)) continue;
        const opt = document.createElement("option");
        opt.value = m;
        opt.textContent = m;
        modelSel.appendChild(opt);
      }
      const valid = new Set(["", ...models]);
      modelSel.value = valid.has(saved) ? saved : "";
    }

    function updateChatProviderHint() {
      const select = $("chat-provider");
      const hint = $("chat-provider-hint");
      if (!select || !hint) return;
      const val = select.value || "auto";
      if (val === "auto") {
        hint.textContent = "Active default: " + chatDefaultProvider;
        return;
      }
      const info = chatProviders.find((p) => p.id === val);
      if (!info) {
        hint.textContent = "";
        return;
      }
      hint.textContent = info.state === "ready" ? "Ready" : (info.detail || "Unavailable");
    }

    function startNewChat() {
      if (chatSending) return;
      chatSessionId = null;
      chatMessages = [];
      chatLoaded = true;
      try { localStorage.removeItem("greatsage-chat-session"); } catch (_) {}
      chatNote("", false);
      renderChat();
      const input = $("chat-input");
      if (input) input.focus();
    }

    function syncChatProviderOptions() {
      const select = $("chat-provider");
      if (!select || !Array.isArray(chatProviders) || !chatProviders.length) return;
      const saved = (() => {
        try { return localStorage.getItem("greatsage-chat-provider") || ""; } catch { return ""; }
      })();
      const current = select.value || saved || "auto";
      select.replaceChildren();
      const autoOpt = document.createElement("option");
      autoOpt.value = "auto";
      autoOpt.textContent = "Auto (" + chatDefaultProvider + ")";
      select.appendChild(autoOpt);
      for (const p of chatProviders) {
        const opt = document.createElement("option");
        opt.value = p.id;
        opt.textContent = (p.label || p.id) + (p.state === "ready" ? " \u2713" : " (key unset)");
        select.appendChild(opt);
      }
      const validIds = new Set(["auto", ...chatProviders.map((p) => p.id)]);
      select.value = validIds.has(current) ? current : (validIds.has(saved) ? saved : "auto");
      syncChatModelOptions();
    }

    async function loadChatSessions() {
      if (chatLoading) return null;
      chatLoading = true;
      try {
        const data = await api("/api/chat/sessions");
        chatSessions = data.sessions || [];
        chatHistoryAvailable = data.history_available !== false;
        chatHistoryDetail = data.history_detail || "";
        if (Array.isArray(data.providers)) chatProviders = data.providers;
        if (data.default_provider) chatDefaultProvider = data.default_provider;
        syncChatProviderOptions();
        updateChatProviderHint();
        const note = $("chat-history-note");
        if (note) {
          note.textContent = syncIsActive()
            ? ""
            : (chatHistoryDetail || "Sign in via Cloud Sync to persist conversations across restarts.");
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
        try { localStorage.setItem("greatsage-chat-session", id); } catch (_) {}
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
        let savedId = null;
        try { savedId = localStorage.getItem("greatsage-chat-session"); } catch (_) {}
        const preferred = savedId && chatSessions.some((s) => s.id === savedId)
          ? savedId
          : (chatSessions.length ? chatSessions[0].id : null);
        if (preferred) {
          await openChatSession(preferred);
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
      const ok = await askConfirm(
        "Delete saved conversation \"" + (session.title || "Untitled conversation") + "\"?",
        {title: "Delete conversation", confirmLabel: "Delete", danger: true}
      );
      if (!ok) return;
      try {
        await api(
          "/api/chat/sessions/" + encodeURIComponent(session.id) + "/delete",
          {method: "POST", body: JSON.stringify({confirm: true})}
        );
        if (syncIsActive()) {
          syncClient().deleteChatSession(session.id).catch((e) => showError("Cloud sync failed: " + e.message));
        }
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
      const ok = await askConfirm(
        "Clear all saved conversations? This cannot be undone.",
        {title: "Clear chat history", confirmLabel: "Clear all", danger: true}
      );
      if (!ok) return;
      const oldIds = chatSessions.map((s) => s.id);
      try {
        await api("/api/chat/clear", {
          method: "POST", body: JSON.stringify({confirm: true}),
        });
        if (syncIsActive()) {
          syncClient().clearChatSessions(oldIds).catch((e) => showError("Cloud sync failed: " + e.message));
        }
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
        if (syncIsActive() && plan.id) {
          syncedPlanSigs.set(plan.id, plan.status + ":" + (plan.task_id || ""));
          syncClient().savePlan(plan).catch((e) => showError("Cloud sync failed: " + e.message));
        }
        $("plan-goal").value = "";
        if (note) note.textContent = "Draft plan created. Review and approve it.";
        showSuccess("Draft plan created.");
        openPlanId = plan.id || null;
        await refresh();
        if (openPlanId) {
          showPlan(openPlanId);
          const detail = $("plan-detail");
          if (detail && window.innerWidth <= 980) {
            detail.scrollIntoView({behavior: "smooth", block: "nearest"});
          }
        }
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
        if (syncIsActive() && workspace.id) {
          syncClient().saveWorkspace(workspace).catch(() => {});
        }
        if (note) {
          note.textContent = "Scanned " + (workspace.name || workspace.root || "workspace") + ".";
        }
        showSuccess("Scanned " + (workspace.name || "workspace") + ".");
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
      const errNode = $("run-error");
      if (errNode) errNode.textContent = "";
      const prompt = $("prompt").value.trim();
      if (!prompt) {
        showError("Prompt must not be empty.", {inAgent: true});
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
      const rawMessage = input.value.trim();
      const pendingAttachments = chatPendingAttachments.slice();
      const pendingMedia = chatPendingMedia.slice();
      if (!rawMessage && !pendingAttachments.length && !pendingMedia.length) {
        chatNote("Message or attached file, photo, or video required.", true);
        return;
      }
      const message = rawMessage || (pendingMedia.length
        ? (pendingAttachments.length ? "Analyze the attached files, photos, and/or video frames." : "Describe and analyze the attached photo(s) or video.")
        : "Read and summarize the attached file(s).");
      const previousId = chatSessionId;
      const priorSessionIds = new Set(chatSessions.map((item) => item.id));
      const optimistic = {
        role: "user",
        content: message,
        attachments: pendingAttachments.map((a) => ({ name: a.name, lines: a.content.split(/\r?\n/).length })),
        media: pendingMedia.map((m) => ({
          kind: m.kind,
          name: m.name,
          width: m.width,
          height: m.height,
          duration_sec: m.duration_sec,
          frame_count: m.kind === "video" ? (m.frames ? m.frames.length : 0) : 1,
          preview_url: m.preview_url,
        })),
        created_at: new Date().toISOString(),
      };
      chatMessages = chatMessages.concat([optimistic]);
      chatSending = true;
      input.value = "";
      chatPendingAttachments = [];
      chatPendingMedia = [];
      renderChatAttachments();
      autoSizeChatInput();
      $("chat-send").disabled = true;
      chatNote(
        pendingMedia.length
          ? "Analyzing photo(s)/video frames..."
          : pendingAttachments.length ? "Reading attached file(s)..." : "Great Sage is thinking...",
        false
      );
      renderChat();
      const payload = {message};
      if (pendingAttachments.length) payload.attachments = pendingAttachments;
      if (pendingMedia.length) {
        payload.media = pendingMedia.map((m) => m.kind === "video"
          ? { kind: "video", name: m.name, mime: m.mime, bytes: m.bytes, duration_sec: m.duration_sec, frames: m.frames }
          : { kind: "image", name: m.name, mime: m.mime, bytes: m.bytes, width: m.width, height: m.height, data_url: m.data_url }
        );
      }
      if (previousId) payload.session_id = previousId;
      const providerEl = $("chat-provider");
      if (providerEl && providerEl.value) payload.provider = providerEl.value;
      const modelEl = $("chat-model");
      if (modelEl && modelEl.value) payload.model = modelEl.value;
      try {
        const data = await api("/api/chat", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        chatSessionId = (data.session && data.session.id) || previousId;
        chatMessages = data.messages || [];
        chatHistoryAvailable = data.history_available !== false;
        chatHistoryDetail = data.history_detail || "";
        if (Array.isArray(data.providers)) chatProviders = data.providers;
        if (data.default_provider) chatDefaultProvider = data.default_provider;
        updateChatProviderHint();
        chatLoaded = true;
        if (chatSessionId) {
          try { localStorage.setItem("greatsage-chat-session", chatSessionId); } catch (_) {}
        }
        const replyMs = data.last_reply_meta && Number.isFinite(data.last_reply_meta.duration_ms)
          ? data.last_reply_meta.duration_ms
          : null;
        chatNote(replyMs !== null ? "Replied in " + (replyMs / 1000).toFixed(2) + "s" : "", false);
        if (syncIsActive() && data.session) {
          syncClient().saveChatSession(data.session, chatMessages).catch((e) => showError("Cloud sync failed: " + e.message));
        }
        await loadChatSessions();
        chatSending = false;
        renderChat();
      } catch (err) {
        // A failed generation may still have saved the user's turn locally.
        chatMessages = chatMessages.filter((item) => item !== optimistic);
        if (!input.value) {
          input.value = message;
          autoSizeChatInput();
        }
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
      const ok = await askConfirm(
        "Backfill missing embedding vectors for live memories using the configured local Ollama embedding model?",
        {title: "Reindex memory embeddings", confirmLabel: "Reindex"}
      );
      if (!ok) return;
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
        if (syncIsActive() && data?.memory) {
          syncClient().saveMemory({...payload, ...data.memory}).catch((e) => showError("Cloud sync failed: " + e.message));
        }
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

    // --- Shared text-file reader helper (client-side pre-checks) ---
    let chatPendingAttachments = [];
    let chatPendingMedia = [];
    let ingestQueuedFiles = [];
    let ingestMode = "upload";
    let ingestCurrentPreview = null;

    function formatByteSize(bytes) {
      if (!Number.isFinite(bytes) || bytes < 1024) return (bytes || 0) + " B";
      if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " KiB";
      return (bytes / (1024 * 1024)).toFixed(2) + " MiB";
    }

    function readTextFilesFromList(fileList, maxFiles, maxBytes) {
      const files = Array.from(fileList || []).slice(0, maxFiles);
      return Promise.all(files.map(async (file) => {
        if (file.size > maxBytes) {
          return { ok: false, name: file.name, reason: "exceeds " + formatByteSize(maxBytes) };
        }
        try {
          const content = await file.text();
          if (content.slice(0, 4096).includes("\u0000")) {
            return { ok: false, name: file.name, reason: "binary file rejected" };
          }
          return { ok: true, name: file.name, content, size_bytes: file.size };
        } catch {
          return { ok: false, name: file.name, reason: "could not read file" };
        }
      }));
    }

    function compressImageToDataUrl(file, maxDim = 1280, quality = 0.85) {
      return new Promise((resolve) => {
        const mime = (file.type || "").toLowerCase();
        if (!/^image\/(png|jpeg|webp|gif)$/.test(mime)) {
          resolve({ ok: false, name: file.name, reason: "use PNG, JPEG, WebP, or GIF" });
          return;
        }
        const url = URL.createObjectURL(file);
        const img = new Image();
        img.onload = () => {
          try {
            let w = img.naturalWidth || 1;
            let h = img.naturalHeight || 1;
            const scale = Math.min(1, maxDim / Math.max(w, h));
            w = Math.max(1, Math.round(w * scale));
            h = Math.max(1, Math.round(h * scale));
            // Keep small GIFs intact when unscaled
            if (mime === "image/gif" && file.size <= 1.5 * 1024 * 1024 && scale === 1) {
              const reader = new FileReader();
              reader.onload = () => resolve({
                ok: true,
                kind: "image",
                name: file.name,
                mime,
                bytes: file.size,
                width: img.naturalWidth,
                height: img.naturalHeight,
                data_url: reader.result,
                preview_url: reader.result,
              });
              reader.onerror = () => resolve({ ok: false, name: file.name, reason: "could not read GIF" });
              reader.readAsDataURL(file);
              return;
            }
            const canvas = document.createElement("canvas");
            canvas.width = w;
            canvas.height = h;
            const ctx = canvas.getContext("2d");
            ctx.drawImage(img, 0, 0, w, h);
            const outMime = mime === "image/png" && file.size <= 800 * 1024 ? "image/png" : "image/jpeg";
            const dataUrl = outMime === "image/png" ? canvas.toDataURL("image/png") : canvas.toDataURL("image/jpeg", quality);
            resolve({
              ok: true,
              kind: "image",
              name: file.name,
              mime: outMime,
              bytes: Math.round((dataUrl.length * 3) / 4),
              width: w,
              height: h,
              data_url: dataUrl,
              preview_url: dataUrl,
            });
          } catch {
            resolve({ ok: false, name: file.name, reason: "image processing failed" });
          } finally {
            URL.revokeObjectURL(url);
          }
        };
        img.onerror = () => {
          URL.revokeObjectURL(url);
          resolve({ ok: false, name: file.name, reason: "could not decode image" });
        };
        img.src = url;
      });
    }

    function extractVideoKeyframes(file, maxFrames = 6, maxDim = 768) {
      return new Promise((resolve) => {
        if (file.size > 100 * 1024 * 1024) {
          resolve({ ok: false, name: file.name, reason: "video exceeds 100 MiB browser limit" });
          return;
        }
        const url = URL.createObjectURL(file);
        const video = document.createElement("video");
        video.muted = true;
        video.playsInline = true;
        video.preload = "auto";
        let settled = false;
        const finish = (result) => {
          if (settled) return;
          settled = true;
          video.pause();
          video.removeAttribute("src");
          video.load();
          URL.revokeObjectURL(url);
          resolve(result);
        };
        const timer = setTimeout(() => finish({ ok: false, name: file.name, reason: "video decode timed out" }), 20000);
        video.onerror = () => {
          clearTimeout(timer);
          finish({ ok: false, name: file.name, reason: "browser could not decode this video format" });
        };
        video.onloadedmetadata = async () => {
          try {
            const duration = Number.isFinite(video.duration) && video.duration > 0 ? video.duration : 0;
            const targetCount = duration > 0 ? Math.min(maxFrames, Math.max(2, Math.ceil(duration / 3))) : 1;
            const timestamps = [];
            if (duration <= 0.4) {
              timestamps.push(0);
            } else {
              for (let i = 0; i < targetCount; i += 1) {
                timestamps.push(Number((((i + 0.5) / targetCount) * duration).toFixed(2)));
              }
            }
            const vw = video.videoWidth || 640;
            const vh = video.videoHeight || 360;
            const scale = Math.min(1, maxDim / Math.max(vw, vh));
            const canvas = document.createElement("canvas");
            canvas.width = Math.max(1, Math.round(vw * scale));
            canvas.height = Math.max(1, Math.round(vh * scale));
            const ctx = canvas.getContext("2d");
            const frames = [];
            for (const ts of timestamps) {
              await new Promise((resSeek) => {
                const onSeek = () => { video.removeEventListener("seeked", onSeek); resSeek(); };
                video.addEventListener("seeked", onSeek);
                video.currentTime = Math.min(Math.max(0, ts), Math.max(0, duration - 0.05));
              });
              ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
              frames.push({
                timestamp_sec: ts,
                mime: "image/jpeg",
                data_url: canvas.toDataURL("image/jpeg", 0.78),
              });
            }
            clearTimeout(timer);
            finish({
              ok: true,
              kind: "video",
              name: file.name,
              mime: file.type || "video/mp4",
              bytes: file.size,
              duration_sec: Number(duration.toFixed(1)),
              frames,
              preview_url: frames[0] ? frames[0].data_url : null,
            });
          } catch {
            clearTimeout(timer);
            finish({ ok: false, name: file.name, reason: "failed extracting video keyframes" });
          }
        };
        video.src = url;
      });
    }

    function renderChatAttachments() {
      const root = $("chat-attachments");
      const btn = $("chat-attach-btn");
      const countEl = $("chat-attach-count");
      const totalCount = chatPendingAttachments.length + chatPendingMedia.length;
      if (btn) {
        btn.classList.toggle("has-files", totalCount > 0);
        btn.setAttribute("aria-label", totalCount > 0 ? "Attach files, photos, or videos (" + totalCount + " attached)" : "Attach files, photos, or videos");
      }
      if (countEl) {
        countEl.textContent = String(totalCount);
        countEl.hidden = totalCount === 0;
      }
      if (!root) return;
      root.replaceChildren();
      if (!totalCount) {
        root.hidden = true;
        return;
      }
      root.hidden = false;
      chatPendingAttachments.forEach((file, idx) => {
        const chip = text("span", null, "attach-chip");
        chip.appendChild(text("span", file.name + " \u00b7 " + formatByteSize(file.size_bytes)));
        const rm = document.createElement("button");
        rm.type = "button";
        rm.textContent = "\u00d7";
        rm.setAttribute("aria-label", "Remove " + file.name);
        rm.addEventListener("click", () => {
          chatPendingAttachments.splice(idx, 1);
          renderChatAttachments();
        });
        chip.appendChild(rm);
        root.appendChild(chip);
      });
      chatPendingMedia.forEach((media, idx) => {
        const chip = text("span", null, "attach-chip media-chip");
        if (media.preview_url) {
          const img = document.createElement("img");
          img.src = media.preview_url;
          img.alt = media.name;
          img.className = "attach-thumb";
          chip.appendChild(img);
        }
        const meta = media.kind === "video"
          ? media.name + " \u00b7 VIDEO \u00b7 " + media.frames.length + " frames" + (media.duration_sec ? " \u00b7 " + media.duration_sec + "s" : "")
          : media.name + " \u00b7 PHOTO \u00b7 " + media.width + "x" + media.height;
        chip.appendChild(text("span", meta));
        const rm = document.createElement("button");
        rm.type = "button";
        rm.textContent = "\u00d7";
        rm.setAttribute("aria-label", "Remove " + media.name);
        rm.addEventListener("click", () => {
          chatPendingMedia.splice(idx, 1);
          renderChatAttachments();
        });
        chip.appendChild(rm);
        root.appendChild(chip);
      });
      root.appendChild(text("span", "For this turn only \u00b7 not saved to Memory", "muted"));
    }

    async function addChatFiles(fileList) {
      const files = Array.from(fileList || []);
      const textFiles = [];
      const imageFiles = [];
      const videoFiles = [];
      for (const f of files) {
        const t = (f.type || "").toLowerCase();
        const name = (f.name || "").toLowerCase();
        if (t.startsWith("image/") || /\.(png|jpe?g|webp|gif|svg)$/.test(name)) {
          imageFiles.push(f);
        } else if (t.startsWith("video/") || /\.(mp4|webm|mov|m4v)$/.test(name)) {
          videoFiles.push(f);
        } else {
          textFiles.push(f);
        }
      }
      const skipped = [];
      if (textFiles.length) {
        const remText = 5 - chatPendingAttachments.length;
        if (remText <= 0) {
          skipped.push("text file limit (5) reached");
        } else {
          const results = await readTextFilesFromList(textFiles, remText, 200 * 1024);
          for (const r of results) {
            if (r.ok) chatPendingAttachments.push({ name: r.name, content: r.content, size_bytes: r.size_bytes });
            else skipped.push(r.name + " (" + r.reason + ")");
          }
        }
      }
      if (imageFiles.length) {
        chatNote("Preparing photo(s)...", false);
        for (const f of imageFiles) {
          if (chatPendingMedia.length >= 6) {
            skipped.push(f.name + " (max 6 media items)");
            break;
          }
          const res = await compressImageToDataUrl(f);
          if (res.ok) chatPendingMedia.push(res);
          else skipped.push(res.name + " (" + res.reason + ")");
        }
      }
      if (videoFiles.length) {
        chatNote("Extracting video keyframes...", false);
        for (const f of videoFiles) {
          if (chatPendingMedia.length >= 6) {
            skipped.push(f.name + " (max 6 media items)");
            break;
          }
          const res = await extractVideoKeyframes(f, 6, 768);
          if (res.ok) chatPendingMedia.push(res);
          else skipped.push(res.name + " (" + res.reason + ")");
        }
      }
      renderChatAttachments();
      const total = chatPendingAttachments.length + chatPendingMedia.length;
      if (skipped.length) {
        chatNote("Skipped: " + skipped.join(", "), true);
      } else if (total) {
        chatNote(total + " item(s) ready for Great Sage.", false);
      }
    }

    const chatAttachBtn = $("chat-attach-btn");
    const chatFileInput = $("chat-file-input");
    const chatFormEl = $("chat-form");
    const chatDropHint = $("chat-drop-hint");
    if (chatAttachBtn && chatFileInput) {
      chatAttachBtn.addEventListener("click", () => chatFileInput.click());
      chatFileInput.addEventListener("change", () => {
        if (chatFileInput.files && chatFileInput.files.length) addChatFiles(chatFileInput.files);
        chatFileInput.value = "";
      });
    }
    if (chatFormEl) {
      chatFormEl.addEventListener("dragover", (event) => {
        event.preventDefault();
        chatFormEl.classList.add("drag-over");
        if (chatDropHint) chatDropHint.hidden = false;
      });
      chatFormEl.addEventListener("dragleave", (event) => {
        if (event.relatedTarget && chatFormEl.contains(event.relatedTarget)) return;
        chatFormEl.classList.remove("drag-over");
        if (chatDropHint) chatDropHint.hidden = true;
      });
      chatFormEl.addEventListener("drop", (event) => {
        event.preventDefault();
        chatFormEl.classList.remove("drag-over");
        if (chatDropHint) chatDropHint.hidden = true;
        if (event.dataTransfer && event.dataTransfer.files && event.dataTransfer.files.length) {
          addChatFiles(event.dataTransfer.files);
        }
      });
    }

    // --- Memory gated document ingestion ---
    function renderIngestQueue() {
      const root = $("ingest-queued-files");
      if (!root) return;
      root.replaceChildren();
      if (!ingestQueuedFiles.length) {
        root.hidden = true;
        return;
      }
      root.hidden = false;
      ingestQueuedFiles.forEach((file, idx) => {
        const chip = text("span", null, "attach-chip");
        chip.appendChild(text("span", file.name + " \u00b7 " + formatByteSize(file.size_bytes)));
        const rm = document.createElement("button");
        rm.type = "button";
        rm.textContent = "\u00d7";
        rm.setAttribute("aria-label", "Remove " + file.name);
        rm.addEventListener("click", () => {
          ingestQueuedFiles.splice(idx, 1);
          renderIngestQueue();
        });
        chip.appendChild(rm);
        root.appendChild(chip);
      });
    }

    async function addIngestFiles(fileList) {
      const note = $("ingest-note");
      const remaining = 50 - ingestQueuedFiles.length;
      if (remaining <= 0) {
        if (note) note.textContent = "Queue limit reached (50 files max).";
        return;
      }
      const results = await readTextFilesFromList(fileList, remaining, 512 * 1024);
      const skipped = [];
      for (const r of results) {
        if (r.ok) {
          ingestQueuedFiles.push({ name: r.name, source: r.name, content: r.content, size_bytes: r.size_bytes });
        } else {
          skipped.push(r.name + " (" + r.reason + ")");
        }
      }
      renderIngestQueue();
      if (note) {
        note.textContent = skipped.length
          ? "Skipped: " + skipped.join(", ")
          : ingestQueuedFiles.length + " file(s) queued for preview.";
      }
    }

    function setIngestMode(mode) {
      ingestMode = mode === "path" ? "path" : "upload";
      const upSec = $("ingest-upload-section");
      const pathSec = $("ingest-path-section");
      const upTab = $("ingest-tab-upload");
      const pathTab = $("ingest-tab-path");
      if (upSec) upSec.hidden = ingestMode !== "upload";
      if (pathSec) pathSec.hidden = ingestMode !== "path";
      if (upTab) {
        upTab.classList.toggle("active", ingestMode === "upload");
        upTab.setAttribute("aria-selected", String(ingestMode === "upload"));
      }
      if (pathTab) {
        pathTab.classList.toggle("active", ingestMode === "path");
        pathTab.setAttribute("aria-selected", String(ingestMode === "path"));
      }
    }

    function renderIngestPreview(preview) {
      const box = $("ingest-preview-box");
      if (!box) return;
      box.replaceChildren();
      ingestCurrentPreview = preview;
      if (!preview) {
        box.hidden = true;
        return;
      }
      box.hidden = false;
      const stats = text("div", null, "overview-grid");
      const tiles = [
        ["Files scanned", String(preview.files_scanned || 0)],
        ["New chunks", String(preview.new_chunks || 0)],
        ["Unchanged skipped", String(preview.skipped_unchanged || 0)],
        ["Will replace", String(preview.replaced_chunks || 0)],
        ["Projected memory", (preview.projected_memories || 0) + " / " + (preview.memory_cap || 500)],
      ];
      for (const [k, v] of tiles) {
        const card = text("div", null, "stat");
        card.appendChild(text("div", k, "stat-label"));
        card.appendChild(text("div", v, "stat-value tabular"));
        stats.appendChild(card);
      }
      box.appendChild(stats);

      const skipEntries = Object.entries(preview.skip_reasons || {}).filter(([, c]) => c > 0);
      if (skipEntries.length) {
        const row = text("div", null, "ingest-skip-row");
        row.appendChild(text("span", "Skipped:", "muted"));
        for (const [reason, count] of skipEntries) {
          row.appendChild(text("span", reason + ": " + count, "badge neutral"));
        }
        box.appendChild(row);
      }

      if (preview.secret_warnings > 0) {
        box.appendChild(text(
          "div",
          preview.redacted
            ? "Detected and redacted " + preview.secret_warnings + " secret-like pattern(s) in preview chunks."
            : "Warning: " + preview.secret_warnings + " secret-like pattern(s) detected and NOT redacted.",
          "ingest-warning"
        ));
      }
      if (preview.exceeds_cap) {
        box.appendChild(text(
          "div",
          "Projected memory count exceeds the " + preview.memory_cap + " entry cap. Lower max chunks or delete older memories first.",
          "ingest-warning"
        ));
      }
      if (preview.truncated) {
        box.appendChild(text("div", "Scan truncated by max files, total bytes, or chunk budget.", "muted"));
      }

      const chunks = Array.isArray(preview.chunk_previews) ? preview.chunk_previews : [];
      if (chunks.length) {
        const details = document.createElement("details");
        details.open = chunks.length <= 6;
        const summary = document.createElement("summary");
        summary.textContent = "Inspect " + chunks.length + " chunk preview(s)";
        details.appendChild(summary);
        const list = text("div", null, "ingest-chunk-list");
        for (const c of chunks) {
          const item = text("div", null, "ingest-chunk-item");
          const head = text("div", null, "item-head");
          head.appendChild(text("strong", c.document_name + " \u00b7 " + (c.chunk_index + 1) + "/" + c.chunk_count));
          head.appendChild(text("span", c.short_hash + " \u00b7 " + c.chars + " chars" + (c.redacted ? " \u00b7 redacted" : ""), "badge neutral"));
          item.appendChild(head);
          item.appendChild(text("pre", c.excerpt || "", "ingest-chunk-excerpt"));
          list.appendChild(item);
        }
        details.appendChild(list);
        box.appendChild(details);
      } else {
        box.appendChild(text("div", "No new chunks to write (everything was unchanged or skipped).", "muted"));
      }

      const actions = text("div", null, "actions");
      const approveBtn = text("button", "Approve & ingest (" + preview.new_chunks + " chunks)", "primary");
      approveBtn.type = "button";
      approveBtn.disabled = preview.exceeds_cap || (preview.new_chunks === 0 && preview.replaced_chunks === 0);
      approveBtn.addEventListener("click", async () => {
        const ok = await askConfirm(
          "Commit " + preview.new_chunks + " semantic chunk(s) from " + preview.files_scanned +
            " document(s) into Memory?" +
            (preview.replaced_chunks ? " This will soft-delete " + preview.replaced_chunks + " prior chunk(s)." : ""),
          { title: "Approve medium-risk ingestion", confirmLabel: "Approve & commit", danger: false }
        );
        if (!ok) return;
        approveBtn.disabled = true;
        const note = $("ingest-note");
        try {
          const committed = await api("/api/memories/ingest/commit", {
            method: "POST",
            body: JSON.stringify({ preview_id: preview.preview_id, confirm: true, approved: true }),
          });
          if (syncIsActive() && Array.isArray(committed.sync_items)) {
            for (const item of committed.sync_items) {
              syncClient().saveMemory(item).catch((e) => showError("Cloud sync failed: " + e.message));
            }
          }
          renderIngestPreview(null);
          if (note) {
            note.textContent = "Committed " + (committed.new_chunks || 0) + " chunk(s)" +
              (committed.replaced_chunks ? " (replaced " + committed.replaced_chunks + ")" : "") + ".";
          }
          await loadMemories();
          await refresh();
        } catch (err) {
          if (note) note.textContent = err.message;
          showError(err.message);
          approveBtn.disabled = false;
        }
      });
      const cancelBtn = text("button", "Discard preview", "");
      cancelBtn.type = "button";
      cancelBtn.addEventListener("click", () => {
        renderIngestPreview(null);
        const note = $("ingest-note");
        if (note) note.textContent = "Preview discarded. Zero memories written.";
      });
      actions.appendChild(approveBtn);
      actions.appendChild(cancelBtn);
      box.appendChild(actions);
    }

    const ingestTabUpload = $("ingest-tab-upload");
    const ingestTabPath = $("ingest-tab-path");
    const ingestDropZone = $("ingest-drop-zone");
    const ingestFileInput = $("ingest-file-input");
    const ingestForm = $("memory-ingest-form");
    const ingestResetBtn = $("ingest-reset-btn");
    if (ingestTabUpload) ingestTabUpload.addEventListener("click", () => setIngestMode("upload"));
    if (ingestTabPath) ingestTabPath.addEventListener("click", () => setIngestMode("path"));
    if (ingestDropZone && ingestFileInput) {
      ingestDropZone.addEventListener("click", () => ingestFileInput.click());
      ingestDropZone.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          ingestFileInput.click();
        }
      });
      ingestDropZone.addEventListener("dragover", (event) => {
        event.preventDefault();
        ingestDropZone.classList.add("drag-over");
      });
      ingestDropZone.addEventListener("dragleave", () => ingestDropZone.classList.remove("drag-over"));
      ingestDropZone.addEventListener("drop", (event) => {
        event.preventDefault();
        ingestDropZone.classList.remove("drag-over");
        if (event.dataTransfer && event.dataTransfer.files && event.dataTransfer.files.length) {
          addIngestFiles(event.dataTransfer.files);
        }
      });
      ingestFileInput.addEventListener("change", () => {
        if (ingestFileInput.files && ingestFileInput.files.length) addIngestFiles(ingestFileInput.files);
        ingestFileInput.value = "";
      });
    }
    if (ingestResetBtn) {
      ingestResetBtn.addEventListener("click", () => {
        ingestQueuedFiles = [];
        renderIngestQueue();
        if ($("ingest-paste-text")) $("ingest-paste-text").value = "";
        if ($("ingest-paste-name")) $("ingest-paste-name").value = "";
        renderIngestPreview(null);
        if ($("ingest-note")) $("ingest-note").textContent = "";
      });
    }
    if (ingestForm) {
      ingestForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        const note = $("ingest-note");
        const btn = $("ingest-preview-btn");
        const payload = {
          mode: ingestMode,
          chunk_chars: Number($("ingest-chunk-chars").value) || 1200,
          max_chunks: Number($("ingest-max-chunks").value) || 50,
          confidence: Number($("ingest-confidence").value),
          replace: Boolean($("ingest-replace").checked),
          redact_secrets: Boolean($("ingest-redact").checked),
        };
        if (ingestMode === "path") {
          payload.path = ($("ingest-path-input").value || "").trim();
          if (!payload.path) {
            if (note) note.textContent = "Enter a workspace path.";
            return;
          }
        } else {
          const files = ingestQueuedFiles.slice();
          const pastedText = ($("ingest-paste-text").value || "").trim();
          if (pastedText) {
            const pastedName = ($("ingest-paste-name").value || "").trim() || "pasted-note.md";
            files.push({ name: pastedName, source: pastedName, content: pastedText });
          }
          if (!files.length) {
            if (note) note.textContent = "Drop at least one file or paste document text first.";
            return;
          }
          payload.files = files;
        }
        if (btn) btn.disabled = true;
        if (note) note.textContent = "Validating and chunking (no writes yet)...";
        try {
          const preview = await api("/api/memories/ingest/preview", {
            method: "POST",
            body: JSON.stringify(payload),
          });
          renderIngestPreview(preview);
          if (note) note.textContent = "Preview ready. Review and approve to commit.";
        } catch (err) {
          renderIngestPreview(null);
          if (note) note.textContent = err.message;
          showError(err.message);
        } finally {
          if (btn) btn.disabled = false;
        }
      });
    }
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

    // Chat provider hint + persistence listener
    const chatProviderSelect = $("chat-provider");
    if (chatProviderSelect) {
      try {
        const savedProvider = localStorage.getItem("greatsage-chat-provider");
        if (savedProvider && Array.from(chatProviderSelect.options).some((o) => o.value === savedProvider)) {
          chatProviderSelect.value = savedProvider;
        }
      } catch (_) {}
      chatProviderSelect.addEventListener("change", () => {
        try { localStorage.setItem("greatsage-chat-provider", chatProviderSelect.value); } catch (_) {}
        syncChatModelOptions();
        updateChatProviderHint();
      });
    }
    const chatModelSelect = $("chat-model");
    if (chatModelSelect) {
      chatModelSelect.addEventListener("change", () => {
        const pSel = $("chat-provider");
        const pid = pSel && pSel.value === "auto" ? chatDefaultProvider : ((pSel && pSel.value) || chatDefaultProvider);
        try { localStorage.setItem("greatsage-chat-model:" + pid, chatModelSelect.value); } catch (_) {}
      });
    }
    const chatInputEl = $("chat-input");
    if (chatInputEl) {
      chatInputEl.addEventListener("input", autoSizeChatInput);
    }

    // Toast dismiss & pause-on-hover
    const toastEl = $("toast");
    const toastCloseBtn = $("toast-close");
    if (toastCloseBtn) toastCloseBtn.addEventListener("click", hideToast);
    if (toastEl) {
      toastEl.addEventListener("mouseenter", () => { toastPaused = true; });
      toastEl.addEventListener("mouseleave", () => { toastPaused = false; });
    }

    // Interactive Overview cards
    document.querySelectorAll(".stat-link[data-goto]").forEach((card) => {
      const go = () => showView(card.dataset.goto, true);
      card.addEventListener("click", go);
      card.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          go();
        }
      });
    });

    // Agent approval banner jump
    const agentApprovalJump = $("agent-approval-jump");
    if (agentApprovalJump) {
      agentApprovalJump.addEventListener("click", () => showView("approvals", true));
    }

    // Plan starter chips
    document.querySelectorAll(".prompt-chip[data-plan-example]").forEach((chip) => {
      chip.addEventListener("click", () => {
        const goalEl = $("plan-goal");
        if (!goalEl) return;
        goalEl.value = chip.dataset.planExample || "";
        goalEl.focus();
      });
    });

    // Workspace quick-fill current folder
    const wsUseCurrent = $("workspace-use-current");
    if (wsUseCurrent) {
      wsUseCurrent.addEventListener("click", () => {
        const input = $("workspace-root");
        if (input) {
          input.value = ".";
          input.focus();
        }
      });
    }

    // Ctrl+Enter / Cmd+Enter submit for multiline forms
    for (const [textareaId, formId] of [
      ["prompt", "run-form"],
      ["plan-goal", "plan-form"],
      ["memory-new-content", "memory-add-form"],
    ]) {
      const ta = $(textareaId);
      const fm = $(formId);
      if (ta && fm) {
        ta.addEventListener("keydown", (event) => {
          if (event.key === "Enter" && (event.ctrlKey || event.metaKey) && !event.isComposing) {
            event.preventDefault();
            fm.requestSubmit();
          }
        });
      }
    }

    // Quick-jump Command Palette (Ctrl+K / Cmd+K)
    let paletteItems = [];
    let paletteIndex = 0;
    let palettePrevFocus = null;

    function buildPaletteItems(query) {
      const q = String(query || "").trim().toLowerCase();
      const base = [
        { label: "Overview", meta: "View", run: () => showView("overview") },
        { label: "Chat", meta: "View", run: () => { showView("chat"); const i = $("chat-input"); if (i) i.focus(); } },
        { label: "New chat conversation", meta: "Action", run: () => { showView("chat"); startNewChat(); } },
        { label: "Agent", meta: "View", run: () => { showView("agent"); const i = $("prompt"); if (i) i.focus(); } },
        { label: "Plans", meta: "View", run: () => showView("plans") },
        { label: "Tasks", meta: "View", run: () => showView("tasks") },
        { label: "Approvals", meta: "View", run: () => showView("approvals") },
        { label: "Memory", meta: "View", run: () => showView("memory") },
        { label: "Activity", meta: "View", run: () => showView("activity") },
        { label: "Services", meta: "View", run: () => showView("services") },
        { label: "System", meta: "View", run: () => showView("system") },
        { label: "Toggle light / dark theme", meta: "Action", run: () => applyTheme(document.documentElement.dataset.theme === "light" ? "dark" : "light") },
      ];
      if (syncIsActive()) {
        base.push({ label: "Sync with cloud now", meta: "Action", run: () => hydrateFromCloud() });
      }
      for (const p of (latestPlans || []).slice(0, 8)) {
        base.push({
          label: "Plan: " + (p.goal || p.id).slice(0, 56),
          meta: p.status || "plan",
          run: () => { openPlanId = p.id; showView("plans"); showPlan(p.id); },
        });
      }
      for (const t of (latestTasks || []).slice(0, 8)) {
        base.push({
          label: "Task: " + (t.goal || t.id).slice(0, 56),
          meta: t.state || "task",
          run: () => { openTaskId = t.id; showView("tasks"); showTask(t.id); },
        });
      }
      for (const c of (chatSessions || []).slice(0, 8)) {
        base.push({
          label: "Chat: " + (c.title || "Conversation").slice(0, 56),
          meta: "Conversation",
          run: () => { showView("chat"); openChatSession(c.id); },
        });
      }
      if (!q) return base;
      return base.filter((it) => (it.label + " " + it.meta).toLowerCase().includes(q));
    }

    function renderPaletteList() {
      const list = $("palette-list");
      if (!list) return;
      list.replaceChildren();
      if (!paletteItems.length) {
        list.appendChild(text("div", "No matching views, actions, or items.", "palette-empty"));
        return;
      }
      paletteItems.forEach((item, idx) => {
        const btn = text("button", null, "palette-item" + (idx === paletteIndex ? " active" : ""));
        btn.type = "button";
        btn.setAttribute("role", "option");
        btn.setAttribute("aria-selected", idx === paletteIndex ? "true" : "false");
        btn.appendChild(text("strong", item.label));
        btn.appendChild(text("span", item.meta, "muted"));
        btn.addEventListener("click", () => {
          closePalette();
          item.run();
        });
        list.appendChild(btn);
      });
    }

    function openPalette() {
      const backdrop = $("palette-backdrop");
      const input = $("palette-input");
      const confirmBackdrop = $("confirm-backdrop");
      if (!backdrop || !input || (confirmBackdrop && !confirmBackdrop.hidden)) return;
      palettePrevFocus = document.activeElement;
      input.value = "";
      paletteItems = buildPaletteItems("");
      paletteIndex = 0;
      backdrop.hidden = false;
      renderPaletteList();
      input.focus();
    }

    function closePalette() {
      const backdrop = $("palette-backdrop");
      if (!backdrop || backdrop.hidden) return;
      backdrop.hidden = true;
      if (palettePrevFocus && typeof palettePrevFocus.focus === "function") {
        try { palettePrevFocus.focus(); } catch (_) {}
      }
      palettePrevFocus = null;
    }

    const cmdOpenBtn = $("cmd-open-btn");
    if (cmdOpenBtn) cmdOpenBtn.addEventListener("click", openPalette);
    const paletteCloseBtn = $("palette-close");
    if (paletteCloseBtn) paletteCloseBtn.addEventListener("click", closePalette);
    const paletteBackdrop = $("palette-backdrop");
    const paletteInput = $("palette-input");
    if (paletteBackdrop) {
      paletteBackdrop.addEventListener("click", (event) => {
        if (event.target === paletteBackdrop) closePalette();
      });
    }
    function focusActivePaletteItem() {
      const list = $("palette-list");
      if (!list) return;
      const activeEl = list.querySelector(".palette-item.active");
      if (activeEl && typeof activeEl.scrollIntoView === "function") {
        activeEl.scrollIntoView({block: "nearest"});
      }
    }
    if (paletteInput) {
      paletteInput.addEventListener("input", () => {
        paletteItems = buildPaletteItems(paletteInput.value);
        paletteIndex = 0;
        renderPaletteList();
      });
      paletteInput.addEventListener("keydown", (event) => {
        if (event.key === "Escape" || event.key === "Esc") {
          event.preventDefault();
          event.stopPropagation();
          closePalette();
        } else if (event.key === "ArrowDown") {
          event.preventDefault();
          if (paletteItems.length) {
            paletteIndex = (paletteIndex + 1) % paletteItems.length;
            renderPaletteList();
            focusActivePaletteItem();
          }
        } else if (event.key === "ArrowUp") {
          event.preventDefault();
          if (paletteItems.length) {
            paletteIndex = (paletteIndex - 1 + paletteItems.length) % paletteItems.length;
            renderPaletteList();
            focusActivePaletteItem();
          }
        } else if (event.key === "Enter") {
          event.preventDefault();
          const chosen = paletteItems[paletteIndex];
          if (chosen) {
            closePalette();
            chosen.run();
          }
        }
      });
    }
    document.addEventListener("keydown", (event) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        const backdrop = $("palette-backdrop");
        if (backdrop && !backdrop.hidden) closePalette();
        else openPalette();
        return;
      }
      if (event.key === "Escape" || event.key === "Esc") {
        const backdrop = $("palette-backdrop");
        if (backdrop && !backdrop.hidden) {
          event.preventDefault();
          event.stopPropagation();
          closePalette();
        }
      }
    }, true);

    // Plans & Tasks search / status filter / pagination / view mode listeners
    const planSearchEl = $("plan-search");
    if (planSearchEl) {
      planSearchEl.addEventListener("input", (event) => {
        planQuery = event.target.value;
        planPage = 1;
        renderPlans(filteredPlans(), latestPlanningHealth);
      });
    }
    document.querySelectorAll("#plan-status-tabs .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        planStatusFilter = btn.dataset.status || "";
        planPage = 1;
        document.querySelectorAll("#plan-status-tabs .seg-btn").forEach((b) => {
          const active = b === btn;
          b.classList.toggle("active", active);
          b.setAttribute("aria-selected", active ? "true" : "false");
        });
        renderPlans(filteredPlans(), latestPlanningHealth);
      });
    });
    const plansPrev = $("plans-prev");
    const plansNext = $("plans-next");
    if (plansPrev) plansPrev.addEventListener("click", () => { planPage -= 1; renderPlans(filteredPlans(), latestPlanningHealth); });
    if (plansNext) plansNext.addEventListener("click", () => { planPage += 1; renderPlans(filteredPlans(), latestPlanningHealth); });
    document.querySelectorAll("#plan-view-toggle .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        planViewMode = btn.dataset.mode === "list" ? "list" : "graph";
        document.querySelectorAll("#plan-view-toggle .seg-btn").forEach((b) => {
          b.classList.toggle("active", b === btn);
        });
        if (lastRenderedPlan) renderPlanDetail(lastRenderedPlan);
      });
    });

    const taskSearchEl = $("task-search");
    if (taskSearchEl) {
      taskSearchEl.addEventListener("input", (event) => {
        taskQuery = event.target.value;
        taskPage = 1;
        renderTasks(filteredTasks(), latestTaskHealth);
      });
    }
    document.querySelectorAll("#task-status-tabs .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        taskStatusFilter = btn.dataset.status || "";
        taskPage = 1;
        document.querySelectorAll("#task-status-tabs .seg-btn").forEach((b) => {
          const active = b === btn;
          b.classList.toggle("active", active);
          b.setAttribute("aria-selected", active ? "true" : "false");
        });
        renderTasks(filteredTasks(), latestTaskHealth);
      });
    });
    const tasksPrev = $("tasks-prev");
    const tasksNext = $("tasks-next");
    if (tasksPrev) tasksPrev.addEventListener("click", () => { taskPage -= 1; renderTasks(filteredTasks(), latestTaskHealth); });
    if (tasksNext) tasksNext.addEventListener("click", () => { taskPage += 1; renderTasks(filteredTasks(), latestTaskHealth); });

    // Cloud Sync (Firebase Firestore free tier) wiring
    function updateSyncUi(state) {
      const statusEl = $("sync-status");
      const authBtn = $("sync-auth-btn");
      const nowBtn = $("sync-now-btn");
      if (!statusEl || !authBtn || !nowBtn) return;
      if (!state || !state.ready) {
        statusEl.textContent = "Local session only";
        authBtn.hidden = true;
        nowBtn.hidden = true;
        return;
      }
      authBtn.hidden = false;
      if (state.user) {
        statusEl.textContent = "Synced · " + (state.user.email || state.user.displayName || "account");
        authBtn.textContent = "Sign out";
        nowBtn.hidden = false;
      } else {
        statusEl.textContent = "Local session";
        authBtn.textContent = "Sign in to sync";
        nowBtn.hidden = true;
      }
    }

    async function hydrateFromCloud() {
      if (!syncIsActive() || syncInProgress) return;
      syncInProgress = true;
      const statusEl = $("sync-status");
      if (statusEl) statusEl.textContent = "Syncing...";
      try {
        const snapshot = await syncClient().pullAll();
        if (snapshot) {
          for (const r of snapshot.agentRuns || []) syncedRunIds.add(r.task_id);
          for (const p of snapshot.plans || []) syncedPlanSigs.set(p.id, p.status + ":" + (p.task_id || ""));
          for (const t of snapshot.tasks || []) syncedTaskSigs.set(t.id, t.state + ":" + (t.completed_steps || 0) + ":" + (t.failed_steps || 0));
          await api("/api/sync/import", {
            method: "POST",
            body: JSON.stringify(snapshot),
          });
          await refresh();
          if (activeView === "chat") await loadChatSessions();
          if (activeView === "memory") await loadMemories();
        }
        updateSyncUi({ready: true, user: syncClient().getUser()});
      } catch (err) {
        showError("Cloud sync error: " + err.message);
        updateSyncUi({ready: true, user: syncClient().getUser()});
      } finally {
        syncInProgress = false;
      }
    }

    function bootSyncBridge(attempt = 0) {
      if (syncBooted) return;
      const s = syncClient();
      if (!s) {
        if (attempt < 20) setTimeout(() => bootSyncBridge(attempt + 1), 250);
        return;
      }
      syncBooted = true;
      s.init((state) => {
        updateSyncUi(state);
        if (state && state.user) {
          hydrateFromCloud();
        }
        if (activeView === "chat") renderChat();
      });
    }

    const syncAuthBtn = $("sync-auth-btn");
    if (syncAuthBtn) {
      syncAuthBtn.addEventListener("click", async () => {
        const s = syncClient();
        if (!s) return;
        syncAuthBtn.disabled = true;
        try {
          if (s.isSignedIn()) {
            await s.logOut();
            syncedRunIds.clear();
            syncedPlanSigs.clear();
            syncedTaskSigs.clear();
            updateSyncUi({ready: true, user: null});
          } else {
            await s.signInWithGoogle();
          }
        } catch (err) {
          showError(err.message || "Sign-in cancelled.");
        } finally {
          syncAuthBtn.disabled = false;
        }
      });
    }

    const syncNowBtn = $("sync-now-btn");
    if (syncNowBtn) {
      syncNowBtn.addEventListener("click", () => hydrateFromCloud());
    }

    // Raphael Readiness gate tracker
    function gateBadgeMeta(status) {
      if (status === "verified") return { label: "Verified", cls: "ok" };
      if (status === "verified_local_doc") return { label: "Local doc verified", cls: "ok" };
      if (status === "partial") return { label: "Partial", cls: "warn" };
      if (status === "in_progress") return { label: "In progress", cls: "warn" };
      return { label: String(status || "Pending"), cls: "muted" };
    }

    function renderEvolution(data) {
      const root = $("raphael-gates");
      if (!root) return;
      root.replaceChildren();
      const gates = Array.isArray(data?.gates) ? data.gates : [];
      setText(
        "raphael-summary",
        (data?.verified_gates ?? 0) + "/" + (data?.total_gates ?? gates.length) +
          " gates verified \u00b7 " + (data?.promotion_ready ? "Ready" : "Not promotion-ready")
      );
      setNote("raphael-honest-note", data?.honest_note || "");
      if (!gates.length) {
        root.appendChild(text("div", "No gates reported.", "empty"));
        return;
      }
      for (const gate of gates) {
        const row = text("div", null, "gate-row");
        const main = text("div", null, "gate-main");
        const titleRow = text("div", null, "gate-title-row");
        titleRow.appendChild(text("strong", gate.name || gate.id));
        const meta = gateBadgeMeta(gate.status);
        titleRow.appendChild(text("span", meta.label, "badge " + meta.cls));
        titleRow.appendChild(
          text("span", gate.scope === "local_windows" ? "local Windows" : "web plane", "gate-scope")
        );
        main.appendChild(titleRow);
        if (gate.evidence) main.appendChild(text("div", gate.evidence, "gate-meta muted"));
        if (gate.remaining && gate.remaining !== "None for this gate.") {
          main.appendChild(text("div", "Remaining: " + gate.remaining, "gate-remaining"));
        }
        row.appendChild(main);
        root.appendChild(row);
      }
    }

    async function loadEvolution() {
      const root = $("raphael-gates");
      if (!root) return;
      try {
        renderEvolution(await api("/api/evolution"));
      } catch (err) {
        setText("raphael-summary", "Unable to load gates");
        root.replaceChildren(text("div", err.message || "Request failed.", "error"));
      }
    }

    const raphaelRefreshBtn = $("raphael-refresh");
    if (raphaelRefreshBtn) {
      raphaelRefreshBtn.addEventListener("click", () => loadEvolution());
    }

    // Vision Bounds & Grounding Inspector (never clamps, never fabricates coordinates)
    let visionPreviewObjectUrl = null;
    function renderVisionSvgOverlay(accepted) {
      const svg = $("vision-preview-svg");
      if (!svg) return;
      while (svg.firstChild) svg.removeChild(svg.firstChild);
      const ns = "http://www.w3.org/2000/svg";
      for (const box of accepted || []) {
        const rect = document.createElementNS(ns, "rect");
        rect.setAttribute("x", String(box.x * 100));
        rect.setAttribute("y", String(box.y * 100));
        rect.setAttribute("width", String(box.width * 100));
        rect.setAttribute("height", String(box.height * 100));
        rect.setAttribute("class", "vbox-ok");
        svg.appendChild(rect);

        const dot = document.createElementNS(ns, "circle");
        dot.setAttribute("cx", String(box.center_x * 100));
        dot.setAttribute("cy", String(box.center_y * 100));
        dot.setAttribute("r", "1.1");
        dot.setAttribute("class", "vbox-center");
        svg.appendChild(dot);

        const label = document.createElementNS(ns, "text");
        label.setAttribute("x", String(Math.min(96, box.x * 100 + 0.8)));
        label.setAttribute("y", String(Math.max(4, box.y * 100 + 3.6)));
        label.setAttribute("class", "vbox-label");
        label.textContent = box.label || box.id;
        svg.appendChild(label);
      }
    }

    function renderVisionBoundsResult(data) {
      const root = $("vision-bounds-result");
      if (!root) return;
      root.replaceChildren();
      const accepted = Array.isArray(data?.accepted) ? data.accepted : [];
      const dropped = Array.isArray(data?.dropped) ? data.dropped : [];
      renderVisionSvgOverlay(accepted);
      if (!accepted.length && !dropped.length) {
        root.className = "empty scroll-list";
        root.textContent = "No boxes submitted.";
        return;
      }
      root.className = "scroll-list";
      root.appendChild(text(
        "div",
        accepted.length + " accepted \u00b7 " + dropped.length + " dropped \u00b7 clamped: false",
        "group-head"
      ));
      for (const box of accepted) {
        const item = text("div", null, "item static vision-accepted-item");
        const head = text("div", null, "item-head");
        head.appendChild(text("strong", box.label || box.id));
        head.appendChild(text("span", "accepted", "badge ok"));
        item.appendChild(head);
        item.appendChild(text(
          "div",
          "center (" + box.px_center_x + ", " + box.px_center_y + ") px \u00b7 " +
            box.px_width + "x" + box.px_height + " px" +
            (box.confidence !== null ? " \u00b7 conf " + box.confidence : ""),
          "muted"
        ));
        root.appendChild(item);
      }
      for (const box of dropped) {
        const item = text("div", null, "item static vision-dropped-item");
        const head = text("div", null, "item-head");
        head.appendChild(text("strong", box.label || box.id || "box #" + (box.index + 1)));
        head.appendChild(text("span", "dropped: " + box.reason, "badge bad"));
        item.appendChild(head);
        item.appendChild(text(
          "div",
          "Outside [0, 1] frame — dropped without clamping.",
          "muted"
        ));
        root.appendChild(item);
      }
    }

    const visionFileInput = $("vision-file-input");
    if (visionFileInput) {
      visionFileInput.addEventListener("change", () => {
        const file = visionFileInput.files && visionFileInput.files[0];
        const wrap = $("vision-preview-wrap");
        const img = $("vision-preview-img");
        if (visionPreviewObjectUrl) {
          URL.revokeObjectURL(visionPreviewObjectUrl);
          visionPreviewObjectUrl = null;
        }
        if (!file || !wrap || !img) {
          if (wrap) wrap.hidden = true;
          return;
        }
        visionPreviewObjectUrl = URL.createObjectURL(file);
        img.onload = () => {
          if ($("vision-frame-w") && img.naturalWidth) $("vision-frame-w").value = String(img.naturalWidth);
          if ($("vision-frame-h") && img.naturalHeight) $("vision-frame-h").value = String(img.naturalHeight);
        };
        img.src = visionPreviewObjectUrl;
        wrap.hidden = false;
      });
    }

    const visionValidateBtn = $("vision-validate-btn");
    if (visionValidateBtn) {
      visionValidateBtn.addEventListener("click", async () => {
        const raw = $("vision-boxes-input") ? $("vision-boxes-input").value.trim() : "";
        let boxes;
        try {
          boxes = JSON.parse(raw);
        } catch {
          setNote("vision-validate-note", "Invalid JSON in boxes input.");
          showError("Boxes input must be valid JSON.");
          return;
        }
        if (!Array.isArray(boxes)) {
          setNote("vision-validate-note", "JSON must be an array of boxes.");
          return;
        }
        visionValidateBtn.disabled = true;
        setNote("vision-validate-note", "Validating...");
        try {
          const data = await api("/api/vision/validate-bounds", {
            method: "POST",
            body: JSON.stringify({
              boxes,
              frame_width: Number($("vision-frame-w")?.value || 1280),
              frame_height: Number($("vision-frame-h")?.value || 720),
              origin_x: Number($("vision-origin-x")?.value || 0),
              origin_y: Number($("vision-origin-y")?.value || 0),
            }),
          });
          renderVisionBoundsResult(data);
          setNote(
            "vision-validate-note",
            data.accepted.length + " valid, " + data.dropped.length + " dropped."
          );
        } catch (err) {
          setNote("vision-validate-note", err.message || "Validation failed.");
        } finally {
          visionValidateBtn.disabled = false;
        }
      });
    }

    const visionGroundForm = $("vision-ground-form");
    if (visionGroundForm) {
      visionGroundForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        const query = ($("vision-ground-query")?.value || "").trim();
        const btn = $("vision-ground-btn");
        if (!query) {
          setNote("vision-ground-note", "Enter a target query.");
          return;
        }
        if (btn) btn.disabled = true;
        setNote("vision-ground-note", "Checking grounding model...");
        try {
          const data = await api("/api/vision/ground-preview", {
            method: "POST",
            body: JSON.stringify({ query }),
          });
          setNote("vision-ground-note", data.detail || "Reachable.");
        } catch (err) {
          setNote("vision-ground-note", err.message || "Unavailable.");
        } finally {
          if (btn) btn.disabled = false;
        }
      });
    }

    // Dynamic tool router preview
    const toolRouterBtn = $("tool-router-btn");
    if (toolRouterBtn) {
      toolRouterBtn.addEventListener("click", async () => {
        const prompt = ($("tool-router-prompt")?.value || "").trim();
        const maxTools = Number($("tool-router-max")?.value || 8);
        toolRouterBtn.disabled = true;
        try {
          const data = await api("/api/tools/route", {
            method: "POST",
            body: JSON.stringify({ prompt, max_tools: maxTools }),
          });
          const ids = (data.selected || []).map((t) => t.id).join(", ");
          setNote(
            "tool-router-result",
            data.selected_count + " of " + data.total_available + " tools routed (~" +
              data.selected_est_tokens + " tok vs " + data.all_tools_est_tokens +
              " tok, " + data.savings_pct + "% saved): " + (ids || "none")
          );
        } catch (err) {
          setNote("tool-router-result", err.message || "Could not route tools.");
        } finally {
          toolRouterBtn.disabled = false;
        }
      });
    }

    // Tools filter listeners
    const toolsSearchInput = $("tools-search");
    const toolsCatSelect = $("tools-category");
    if (toolsSearchInput) toolsSearchInput.addEventListener("input", renderFilteredTools);
    if (toolsCatSelect) toolsCatSelect.addEventListener("change", renderFilteredTools);

    // Traces & token accounting panel
    async function loadTraces() {
      const root = $("traces-summary");
      if (!root) return;
      try {
        const data = await api("/api/traces/summary");
        root.replaceChildren();
        root.className = "";
        const tok = data.tokens || {};
        root.appendChild(kvRow("Tracked runs", String(data.total_runs || 0) + " (" + (data.ok_runs || 0) + " ok, " + (data.failed_runs || 0) + " failed)"));
        root.appendChild(kvRow("Average latency", (data.avg_duration_ms || 0) + " ms"));
        root.appendChild(kvRow("Tokens", (tok.total_tokens || 0) + " total (" + (tok.prompt_tokens || 0) + " in / " + (tok.completion_tokens || 0) + " out)"));
        root.appendChild(kvRow("Estimated cost", "$0.00 (local tracking)"));
        const byProv = data.by_provider || {};
        const provKeys = Object.keys(byProv);
        if (provKeys.length) {
          root.appendChild(text("div", "By provider", "group-head"));
          for (const pid of provKeys) {
            const p = byProv[pid];
            root.appendChild(kvRow(pid, p.runs + " runs \u00b7 " + p.avg_ms + " ms avg \u00b7 " + p.total_tokens + " tok"));
          }
        }
        if (data.pricing_note) root.appendChild(text("div", data.pricing_note, "muted"));
      } catch (err) {
        root.className = "empty";
        root.textContent = err.message || "Unable to load trace summary.";
      }
    }

    // Nightly streak calculator
    const streakTzInput = $("streak-tz");
    if (streakTzInput && streakTzInput.value === "UTC") {
      try {
        const localTz = Intl.DateTimeFormat().resolvedOptions().timeZone;
        if (localTz) streakTzInput.value = localTz;
      } catch (_) {}
    }
    const streakCalcBtn = $("streak-calc-btn");
    if (streakCalcBtn) {
      streakCalcBtn.addEventListener("click", async () => {
        const raw = ($("streak-input")?.value || "").trim();
        const timeZone = ($("streak-tz")?.value || "UTC").trim();
        if (!raw) {
          setNote("streak-result", "Paste nightly.py JSON or JSONL entries first.");
          return;
        }
        streakCalcBtn.disabled = true;
        try {
          const data = await api("/api/evolution/streak", {
            method: "POST",
            body: JSON.stringify({ raw, time_zone: timeZone }),
          });
          setNote(
            "streak-result",
            data.streak_days + "/" + data.target_days + " consecutive green days in " +
              data.time_zone + " (" + data.remaining_days + " remaining" +
              (data.broken_on ? "; last break on " + data.broken_on : "") + ")."
          );
        } catch (err) {
          setNote("streak-result", err.message || "Could not calculate streak.");
        } finally {
          streakCalcBtn.disabled = false;
        }
      });
    }

    window.addEventListener("hashchange", () => {
      showView(location.hash.replace("#", ""), false);
    });
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) refresh();
    });

    showView(location.hash.replace("#", "") || "overview", false);
    refresh();
    loadEvolution();
    bootSyncBridge();
    setInterval(refresh, 1000);