import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import express from "express";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const PORT = Number(process.env.PORT) || 3000;
const HOST = "0.0.0.0";
const SAGE_VERSION = "0.3.0";

const MAX_BODY_BYTES = 64 * 1024;
const MAX_PROMPT = 8000;
const MAX_GOAL = 600;
const MAX_PATH = 1000;
const MAX_MEMORY_CONTENT = 8000;
const MAX_SERVICE_TEXT = 1000;
const MAX_TIMELINE = 200;
const MAX_PLANS = 25;
const MAX_TASKS = 25;
const MAX_RUNS = 20;
const MAX_MEMORIES = 50;
const MAX_WORKSPACES = 25;
const MAX_SESSIONS = 50;

const TOKEN = process.env.GREATSAGE_TOKEN || crypto.randomBytes(24).toString("base64url");
const INDEX_TEMPLATE = fs.readFileSync(path.join(__dirname, "public", "index.html"), "utf-8");

let toolsCatalog = [];
try {
  const rawTools = fs.readFileSync(path.join(__dirname, "data", "tools.json"), "utf-8");
  toolsCatalog = JSON.parse(rawTools);
} catch {
  toolsCatalog = [];
}

// --- Redaction & helpers ---

const SECRET_PATTERNS = [
  /(?:sk|nvapi|ghp|gho|xoxb|xoxp|AKIA)[A-Za-z0-9_-]{12,}/g,
  /(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}/gi,
  /((?:api[_-]?key|token|secret|password|authorization)\s*[:=]\s*["']?)[^\s"',;]{4,}/gi,
];

function redactSecrets(input) {
  if (input === null || input === undefined) return "";
  let out = String(input);
  out = out.replace(SECRET_PATTERNS[0], "[REDACTED]");
  out = out.replace(SECRET_PATTERNS[1], "$1[REDACTED]");
  out = out.replace(SECRET_PATTERNS[2], "$1[REDACTED]");
  return out;
}

function safeText(value, limit = 4000) {
  const text = redactSecrets(value);
  return text.length > limit ? `${text.slice(0, limit)}... [truncated]` : text;
}

function nowIso() {
  return new Date().toISOString();
}

function escapeHtmlAttr(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll('"', "&quot;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
}

function makeId(prefix, len = 12) {
  return `${prefix}_${crypto.randomBytes(Math.ceil(len / 2)).toString("hex").slice(0, len)}`;
}

// --- In-memory stores (ephemeral container runtime) ---

const auditEntries = [];
const logEntries = [];
const memories = new Map();
const plans = new Map();
const tasks = new Map();
const agentRuns = [];
const workspaces = [];
const chatSessions = new Map();
const voiceTranscripts = [];
const visionCaptures = [];
const delegationTasks = [];
const schedules = [
  {
    id: "sched_morning_briefing",
    name: "morning",
    kind: "briefing",
    interval_seconds: 86400,
    next_run_at: new Date(Date.now() + 3600_000).toISOString(),
    last_status: null,
    last_summary: null,
  },
];

function recordAudit(event, details = {}) {
  const entry = {
    timestamp: nowIso(),
    event,
    source: details.source || "control",
    decision: details.decision || undefined,
    risk_level: details.risk_level || undefined,
    tool_id: details.tool_id || undefined,
    session_id: details.session_id || undefined,
    task_id: details.task_id || undefined,
    duration_ms: details.duration_ms || undefined,
    error: details.error ? safeText(details.error, 400) : undefined,
    payload: details.payload || undefined,
  };
  for (const key of Object.keys(entry)) {
    if (entry[key] === undefined) delete entry[key];
  }
  auditEntries.unshift(entry);
  if (auditEntries.length > 200) auditEntries.length = 200;
}

function recordLog(level, message, component = "control", extra = {}) {
  const entry = {
    timestamp: nowIso(),
    level,
    logger: `greatsage.${component}`,
    component,
    message: safeText(message, 400),
    ...extra,
  };
  logEntries.unshift(entry);
  if (logEntries.length > 200) logEntries.length = 200;
}

// Seed initial system telemetry/records for boot transparency
recordLog("INFO", "Control plane initialized on Node.js runtime", "control");
recordLog("INFO", "Security pipeline loaded (mode: normal, fail-closed approvals)", "tools");
recordLog("INFO", `Registered ${toolsCatalog.length} built-in tools`, "tools");
recordAudit("RuntimeStarted", { source: "core", payload: { version: SAGE_VERSION, mode: "normal" } });

// --- Active execution & approval broker state ---

const runState = {
  active: false,
  kind: null,
  task_id: null,
  plan_id: null,
  started_at: null,
  finished_at: null,
  result: null,
  error: null,
  timeline: [],
  timelineSeq: 0,
  approvals: new Map(), // request_id -> { meta, resolve }
  cancelled: false,
  timers: [],
};

function clearRunTimers() {
  for (const timer of runState.timers) clearTimeout(timer);
  runState.timers = [];
}

function pushTimeline(event, fields = {}) {
  runState.timelineSeq += 1;
  const entry = {
    seq: runState.timelineSeq,
    event,
    at: nowIso(),
    ...fields,
  };
  if (entry.error) entry.error = safeText(entry.error, 200);
  runState.timeline.push(entry);
  if (runState.timeline.length > MAX_TIMELINE) {
    runState.timeline.splice(0, runState.timeline.length - MAX_TIMELINE);
  }
}

function pendingApprovalsList() {
  return Array.from(runState.approvals.values()).map((item) => item.meta);
}

function requestApproval(meta) {
  return new Promise((resolve) => {
    const request_id = makeId("apr", 12);
    const fullMeta = {
      request_id,
      task_id: runState.task_id,
      session_id: meta.session_id || null,
      tool_id: meta.tool_id,
      tool_name: meta.tool_name || meta.tool_id,
      risk_level: meta.risk_level || "medium",
      description: meta.description || "",
      reason: meta.reason || "approval required by security policy (mode: normal)",
      arguments_preview: safeText(JSON.stringify(meta.arguments || {}, null, 2), 600),
    };
    runState.approvals.set(request_id, {
      meta: fullMeta,
      resolve: (approved) => {
        runState.approvals.delete(request_id);
        resolve(approved);
      },
    });
    recordAudit("ToolApprovalRequested", {
      source: "tools",
      decision: "ASK",
      risk_level: fullMeta.risk_level,
      tool_id: fullMeta.tool_id,
      task_id: runState.task_id,
      session_id: fullMeta.session_id,
    });
  });
}

function rejectAllApprovals() {
  for (const [, entry] of Array.from(runState.approvals.entries())) {
    entry.resolve(false);
  }
}

function runSnapshot() {
  const result = runState.result ? { ...runState.result } : null;
  return {
    active: runState.active,
    kind: runState.kind,
    task_id: result?.task_id || result?.id || runState.task_id,
    plan_id: result?.plan_id || runState.plan_id,
    started_at: runState.started_at,
    finished_at: runState.finished_at,
    result,
    error: runState.error,
    timeline: runState.timeline,
    approvals: pendingApprovalsList(),
  };
}

// --- Configuration summary (matches ControlState._config_summary) ---

function configSummary() {
  const nimEnabled = Boolean(process.env.NVIDIA_NIM_API_KEY);
  const opencodeEnabled = Boolean(process.env.OPENCODE_API_KEY || process.env.OPENCODE_SERVER_PASSWORD);
  const telegramEnabled = Boolean(process.env.TELEGRAM_BOT_TOKEN);
  return {
    core: {
      name: "Great Sage",
      timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC",
      data_dir: "in-memory (ephemeral container)",
      logs_dir: "in-memory",
    },
    ai: {
      default_provider: nimEnabled ? "nim" : "mock",
      fallback_provider: "mock",
      providers: [
        {
          name: "local",
          type: "local",
          enabled: false,
          base_url: "http://127.0.0.1:11434",
          model: "",
        },
        {
          name: "opencode",
          type: "opencode",
          enabled: opencodeEnabled,
          base_url: "http://127.0.0.1:4096",
          model: "",
        },
        {
          name: "nim",
          type: "nim",
          enabled: nimEnabled,
          base_url: "https://integrate.api.nvidia.com/v1",
          model: "nvidia/nemotron-3.5-lightning-30b-a3b",
        },
      ],
    },
    memory: {
      enabled: true,
      database_path: "in-memory",
      embeddings_enabled: false,
      embedding_model: "nomic-embed-text",
      auto_save_conversations: false,
    },
    security: {
      mode: "normal",
      auto_approve_read: true,
      audit_log: "in-memory",
    },
    tools: {
      working_directory: process.cwd(),
      allowed_roots: [process.cwd()],
      denied_roots: [],
      execution_timeout_seconds: 30,
      max_output_bytes: 65536,
    },
    agent: {
      enabled: true,
      max_steps: 12,
      max_tool_calls: 8,
      max_wall_time_seconds: 300,
    },
    voice: {
      wake_word: { enabled: false, model: "keyword" },
      stt: { engine: "mock", model: "base.en" },
      tts: { engine: "mock", voice: "en_GB-alan-medium" },
    },
    scheduler: { enabled: true },
    skills: { enabled: true, max_steps: 12, max_skills: 200 },
    telegram: { enabled: telegramEnabled, allowed_chat_count: 0 },
    mcp: {
      enabled: true,
      allowed_tools: [
        "filesystem.list",
        "filesystem.stat",
        "filesystem.read",
        "process.list",
        "process.info",
        "system.info",
      ],
    },
  };
}

function providerViews() {
  const nimConfigured = Boolean(process.env.NVIDIA_NIM_API_KEY);
  const opencodeConfigured = Boolean(process.env.OPENCODE_API_KEY || process.env.OPENCODE_SERVER_PASSWORD);
  return [
    {
      id: "mock",
      class: "MockProvider",
      state: "ready",
      detail: "Deterministic offline provider active in container runtime",
      capabilities: ["chat", "tools"],
      models: ["mock-sage-v1"],
    },
    {
      id: "local",
      class: "OllamaProvider",
      state: "unavailable",
      detail: "Local Ollama daemon not reachable in container (127.0.0.1:11434)",
      capabilities: ["chat", "stream", "tools", "embeddings"],
      models: [],
    },
    {
      id: "nim",
      class: "NimProvider",
      state: nimConfigured ? "ready" : "unavailable",
      detail: nimConfigured
        ? "NVIDIA NIM configured via environment"
        : "missing environment variable NVIDIA_NIM_API_KEY",
      capabilities: ["chat", "tools"],
      models: ["nvidia/nemotron-3.5-lightning-30b-a3b"],
    },
    {
      id: "opencode",
      class: "OpenCodeProvider",
      state: opencodeConfigured ? "degraded" : "unavailable",
      detail: opencodeConfigured
        ? "OpenCode server not reachable in container"
        : "disabled (OPENCODE_API_KEY unset)",
      capabilities: ["chat", "delegation"],
      models: [],
    },
  ];
}

// --- Deterministic planner (ported from greatsage/planning/planner.py) ---

const PLAN_TOOL_RISK = {
  "filesystem.list": "low",
  "filesystem.stat": "low",
  "filesystem.read": "low",
  "filesystem.mkdir": "medium",
  "filesystem.write": "medium",
  "process.list": "low",
  "process.info": "low",
  "system.info": "low",
  "shell.execute": "high",
};

function toolForKeyword(clause) {
  const kw = clause.toLowerCase();
  if (kw.includes("list") || kw.includes("scan") || kw.includes("inspect")) {
    return ["filesystem.list", { path: "." }];
  }
  if (kw.includes("read")) {
    return ["filesystem.read", { path: "README.md" }];
  }
  if (kw.includes("write") || kw.includes("create")) {
    return ["filesystem.write", { path: "output.txt", content: "generated by plan" }];
  }
  if (kw.includes("mkdir") || kw.includes("directory")) {
    return ["filesystem.mkdir", { path: "new_dir" }];
  }
  if (kw.includes("process")) {
    return ["process.list", {}];
  }
  if (kw.includes("system") || kw.includes("hardware")) {
    return ["system.info", {}];
  }
  if (kw.includes("shell") || kw.includes("execute") || kw.includes("run")) {
    return ["shell.execute", { command: ["echo", "hello"] }];
  }
  return ["filesystem.list", { path: "." }];
}

function rollbackHint(toolId) {
  if (toolId === "filesystem.write") return "remove the written file or restore previous content";
  if (toolId === "filesystem.mkdir") return "remove the created directory";
  if (toolId === "shell.execute") return "no automatic rollback — verify command effects manually";
  return null;
}

function splitGoal(goal) {
  const parts = goal
    .split(/[;,.]\s*|\s+and\s+|\s+then\s+/i)
    .map((p) => p.trim())
    .filter(Boolean);
  if (parts.length <= 1) {
    const lowered = goal.toLowerCase();
    if (lowered.includes("list") && lowered.includes("read") && lowered.includes("write")) {
      return ["list files", "read file", "write file"];
    }
  }
  return parts.length ? parts.slice(0, 25) : [goal.trim()];
}

function createDeterministicPlan(goal, workspace) {
  const clauses = splitGoal(goal);
  const steps = clauses.map((clause, i) => {
    const [tool_id, args] = toolForKeyword(clause);
    return {
      id: makeId("step", 8),
      sequence: i + 1,
      description: clause.slice(0, 200) || `Step ${i + 1}`,
      tool_id,
      arguments: args,
      arguments_preview: safeText(JSON.stringify(args), 600),
      risk_estimate: PLAN_TOOL_RISK[tool_id] || "low",
      acceptance_criteria: `${tool_id} succeeds and output is non-empty or success true`,
      rollback_hint: rollbackHint(tool_id),
      depends_on: i > 0 ? [] : [],
    };
  });
  const ts = nowIso();
  const plan = {
    id: makeId("plan", 16),
    goal: safeText(goal, MAX_GOAL),
    status: "draft",
    workspace_id: workspace?.id || null,
    workspace_root: workspace?.root || null,
    task_id: null,
    step_count: steps.length,
    steps,
    created_at: ts,
    updated_at: ts,
  };
  plans.set(plan.id, plan);
  recordAudit("PlanCreated", { source: "planning", payload: { plan_id: plan.id, steps: steps.length } });
  return plan;
}

// --- Workspace scanner (bounded, read-only inside allowed root) ---

function scanWorkspacePath(rawRoot) {
  const resolved = path.resolve(rawRoot === "." ? process.cwd() : rawRoot);
  const allowedRoot = process.cwd();
  if (!resolved.startsWith(allowedRoot)) {
    throw new Error("path is outside the allowed workspace root");
  }
  if (!fs.existsSync(resolved) || !fs.statSync(resolved).isDirectory()) {
    throw new Error(`directory does not exist: ${safeText(rawRoot, 120)}`);
  }

  let totalFiles = 0;
  let totalDirs = 0;
  const entryPoints = [];
  const skip = new Set(["node_modules", ".git", "dist", "__pycache__"]);

  function walk(dir, depth) {
    if (depth > 3 || totalFiles + totalDirs >= 500) return;
    let entries;
    try {
      entries = fs.readdirSync(dir, { withFileTypes: true });
    } catch {
      return;
    }
    for (const entry of entries) {
      if (skip.has(entry.name)) continue;
      if (totalFiles + totalDirs >= 500) break;
      if (entry.isDirectory()) {
        totalDirs += 1;
        walk(path.join(dir, entry.name), depth + 1);
      } else if (entry.isFile()) {
        totalFiles += 1;
        if (depth === 0 && /^(server\.(mjs|js|ts)|index\.(html|js|ts)|package\.json|README\.md)$/.test(entry.name)) {
          entryPoints.push(entry.name);
        }
      }
    }
  }

  walk(resolved, 0);

  let projectType = "unknown";
  if (fs.existsSync(path.join(resolved, "package.json"))) projectType = "node";
  else if (fs.existsSync(path.join(resolved, "pyproject.toml"))) projectType = "python";

  const info = {
    id: makeId("ws", 10),
    name: path.basename(resolved) || "workspace",
    root: resolved,
    project_type: projectType,
    scanned_at: nowIso(),
    entry_points: entryPoints.length,
    total_files: totalFiles,
    total_dirs: totalDirs,
  };
  const existingIdx = workspaces.findIndex((w) => w.root === resolved);
  if (existingIdx >= 0) workspaces.splice(existingIdx, 1);
  workspaces.unshift(info);
  if (workspaces.length > MAX_WORKSPACES) workspaces.length = MAX_WORKSPACES;
  recordAudit("WorkspaceScanned", { source: "workspace", payload: { name: info.name, project_type: projectType } });
  return info;
}

// Seed the repository workspace so Overview & Plans start with real data
try {
  scanWorkspacePath(process.cwd());
} catch {
  // Ignore if filesystem unreadable
}

// --- Safe built-in tool simulation for agent / task runs ---

function executeSimulatedTool(toolId, args) {
  if (toolId === "system.info") {
    return {
      success: true,
      output: {
        os: `${os.type()} ${os.release()} (${os.arch()})`,
        cpus: os.cpus().length,
        memory_gib: Number((os.totalmem() / 1024 ** 3).toFixed(1)),
        sage_version: SAGE_VERSION,
      },
    };
  }
  if (toolId === "filesystem.list") {
    const target = path.resolve(process.cwd(), String(args?.path || "."));
    if (!target.startsWith(process.cwd())) {
      return { success: false, error: "path outside allowed root" };
    }
    try {
      const items = fs.readdirSync(target).slice(0, 50);
      return { success: true, output: { path: args?.path || ".", entries: items } };
    } catch (err) {
      return { success: false, error: err.message };
    }
  }
  if (toolId === "filesystem.read") {
    const target = path.resolve(process.cwd(), String(args?.path || ""));
    if (!target.startsWith(process.cwd())) {
      return { success: false, error: "path outside allowed root" };
    }
    try {
      const content = fs.readFileSync(target, "utf-8").slice(0, 1500);
      return { success: true, output: { path: args?.path, content } };
    } catch (err) {
      return { success: false, error: err.message };
    }
  }
  if (toolId === "process.list") {
    return {
      success: true,
      output: {
        processes: [{ name: "node", pid: process.pid, memory_mib: Math.round(process.memoryUsage().rss / 1024 ** 2) }],
      },
    };
  }
  return {
    success: true,
    output: { simulated: true, tool_id: toolId, message: "Executed inside container sandbox stub." },
  };
}

// --- Chat generation (optional NIM API or grounded Great Sage stub) ---

const SYSTEM_PROMPT =
  "You are Great Sage. Calm, observant, quietly warm, plain sentences with contractions. " +
  "You have no tools in this conversation. Never invent live facts; if something needs tool execution, say it needs an agent run with permissioned tools.";

async function generateChatReply(messages) {
  const apiKey = (process.env.NVIDIA_NIM_API_KEY || "").trim();
  if (apiKey) {
    try {
      const resp = await fetch("https://integrate.api.nvidia.com/v1/chat/completions", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${apiKey}`,
        },
        body: JSON.stringify({
          model: "nvidia/nemotron-3.5-lightning-30b-a3b",
          messages: [{ role: "system", content: SYSTEM_PROMPT }, ...messages],
          max_tokens: 512,
        }),
      });
      if (resp.ok) {
        const data = await resp.json();
        const content = data?.choices?.[0]?.message?.content?.trim();
        if (content) return content;
      }
    } catch (err) {
      recordLog("WARNING", `NIM request failed: ${safeText(err.message, 200)}`, "intelligence");
    }
  }
  const last = messages[messages.length - 1]?.content || "";
  const lower = last.toLowerCase();
  if (/who are you|what are you/.test(lower)) {
    return "I'm Sage. I'm running here in the local control plane with the mock provider active because no external model endpoint is configured in this environment.";
  }
  if (/hello|hi\b|hey\b|good (morning|afternoon|evening)/.test(lower)) {
    return "Hello. Everything in the control plane is up and calm—what are you looking at?";
  }
  if (/tool|file|run|command|execute|browse|weather|news/.test(lower)) {
    return "I can't check live sources or run tools from this chat. If you want an action taken through the security pipeline, start a bounded run from the Agent view.";
  }
  if (/memory|remember/.test(lower)) {
    return "This chat is tool-free and doesn't write to Memory automatically. You can store deliberate facts in the Memory section.";
  }
  return `I noted "${safeText(last, 140)}". There's no live LLM connected in this container (Ollama isn't reachable and NVIDIA_NIM_API_KEY isn't set), so I'm answering through the deterministic offline provider.`;
}

// --- Background agent / task runners ---

function startAgentRun({ prompt, session_id, provider, model, max_steps }) {
  if (runState.active) {
    const err = new Error("an execution is already active");
    err.status = 409;
    throw err;
  }
  clearRunTimers();
  const task_id = makeId("agent", 12);
  const startedMs = Date.now();
  runState.active = true;
  runState.kind = "agent";
  runState.task_id = task_id;
  runState.plan_id = null;
  runState.started_at = startedMs / 1000;
  runState.finished_at = null;
  runState.result = null;
  runState.error = null;
  runState.timeline = [];
  runState.timelineSeq = 0;
  runState.cancelled = false;

  const chosenProvider = provider || (process.env.NVIDIA_NIM_API_KEY ? "nim" : "mock");
  const chosenModel = model || (chosenProvider === "nim" ? "nvidia/nemotron-3.5-lightning-30b-a3b" : "mock-sage-v1");

  pushTimeline("AgentStarted", { provider: chosenProvider });
  recordAudit("AgentStarted", {
    source: "agent",
    task_id,
    session_id: session_id || undefined,
    payload: { provider: chosenProvider, max_steps: max_steps || 12 },
  });

  const lower = prompt.toLowerCase();
  const requestedTools = [];
  if (lower.includes("system") || lower.includes("hardware") || lower.includes("health")) {
    requestedTools.push({ id: "system.info", risk: "safe", args: {} });
  }
  if (lower.includes("list") || lower.includes("workspace") || lower.includes("file") || lower.includes("inspect")) {
    requestedTools.push({ id: "filesystem.list", risk: "low", args: { path: "." } });
  }
  if (lower.includes("write") || lower.includes("create")) {
    requestedTools.push({ id: "filesystem.write", risk: "medium", args: { path: "note.txt", content: "draft output" } });
  }
  if (lower.includes("shell") || lower.includes("command") || lower.includes("execute")) {
    requestedTools.push({ id: "shell.execute", risk: "high", args: { command: ["node", "--version"] } });
  }
  if (requestedTools.length === 0) {
    requestedTools.push({ id: "system.info", risk: "safe", args: {} });
  }

  (async () => {
    let steps = 0;
    let toolCalls = 0;
    let failedToolCalls = 0;
    const toolIds = [];
    const summaries = [];

    for (let i = 0; i < requestedTools.length; i += 1) {
      if (runState.cancelled) break;
      if (max_steps && steps >= max_steps) break;
      const spec = requestedTools[i];
      steps += 1;
      pushTimeline("AgentStepStarted", { step: steps });
      await new Promise((r) => setTimeout(r, 150));
      if (runState.cancelled) break;

      pushTimeline("AgentToolCallRequested", { step: steps, sequence: i + 1, tool_id: spec.id });
      const needsApproval = spec.risk === "medium" || spec.risk === "high";
      let approved = true;
      if (needsApproval) {
        const def = toolsCatalog.find((t) => t.id === spec.id);
        approved = await requestApproval({
          tool_id: spec.id,
          tool_name: def?.name || spec.id,
          risk_level: spec.risk,
          description: def?.description || "",
          reason: `Risk level ${spec.risk} requires human approval in normal mode`,
          arguments: spec.args,
          session_id,
        });
      }

      if (runState.cancelled) {
        pushTimeline("AgentToolCallCompleted", { step: steps, sequence: i + 1, tool_id: spec.id, success: false, error: "cancelled" });
        failedToolCalls += 1;
        break;
      }

      toolCalls += 1;
      toolIds.push(spec.id);
      if (!approved) {
        failedToolCalls += 1;
        pushTimeline("AgentToolCallCompleted", {
          step: steps,
          sequence: i + 1,
          tool_id: spec.id,
          success: false,
          error: "approval rejected by operator",
        });
        recordAudit("ToolDenied", {
          source: "tools",
          decision: "DENY",
          risk_level: spec.risk,
          tool_id: spec.id,
          task_id,
        });
        summaries.push(`${spec.id}: denied by operator`);
      } else {
        const res = executeSimulatedTool(spec.id, spec.args);
        if (!res.success) failedToolCalls += 1;
        pushTimeline("AgentToolCallCompleted", {
          step: steps,
          sequence: i + 1,
          tool_id: spec.id,
          success: res.success,
          duration_ms: 18,
          error: res.error,
        });
        recordAudit(res.success ? "ToolExecuted" : "ToolFailed", {
          source: "tools",
          decision: needsApproval ? "APPROVED" : "ALLOW",
          risk_level: spec.risk,
          tool_id: spec.id,
          task_id,
          duration_ms: 18,
        });
        summaries.push(res.success ? `${spec.id}: ok (${JSON.stringify(res.output).slice(0, 120)})` : `${spec.id}: failed (${res.error})`);
      }
      pushTimeline("AgentStepCompleted", { step: steps, tool_calls: 1 });
    }

    const duration_ms = Date.now() - startedMs;
    const finalState = runState.cancelled ? "cancelled" : "completed";
    const final_text = runState.cancelled
      ? "Run was cancelled by operator."
      : `Bounded run completed via ${chosenProvider}/${chosenModel}.\n\n${summaries.join("\n")}`;

    const runRecord = {
      task_id,
      session_id: session_id || null,
      state: finalState,
      source: "control",
      steps,
      tool_calls: toolCalls,
      failed_tool_calls: failedToolCalls,
      duration_ms,
      provider: chosenProvider,
      model: chosenModel,
      error: null,
      reason: runState.cancelled ? "cancelled by operator" : null,
      content_length: final_text.length,
      prompt_tokens: 0,
      completion_tokens: 0,
      total_tokens: 0,
      tool_ids: toolIds,
      tool_output_bytes: final_text.length,
      memory_references: 0,
      prompt_length: prompt.length,
      started_at: new Date(startedMs).toISOString(),
      finished_at: nowIso(),
    };
    agentRuns.unshift(runRecord);
    if (agentRuns.length > MAX_RUNS) agentRuns.length = MAX_RUNS;

    runState.result = { ...runRecord, final_text };
    runState.active = false;
    runState.finished_at = Date.now() / 1000;
    pushTimeline(finalState === "cancelled" ? "AgentCancelled" : "AgentCompleted", {
      steps,
      tool_calls: toolCalls,
      content_length: final_text.length,
      duration_ms,
    });
    recordAudit(finalState === "cancelled" ? "AgentCancelled" : "AgentCompleted", {
      source: "agent",
      task_id,
      duration_ms,
      payload: { state: finalState, steps, tool_calls: toolCalls },
    });
  })().catch((err) => {
    runState.error = safeText(err.message, 400);
    runState.active = false;
    runState.finished_at = Date.now() / 1000;
    pushTimeline("AgentFailed", { error: runState.error });
  });

  return runSnapshot();
}

function startTaskRun(plan, existingTask = null) {
  if (runState.active) {
    const err = new Error("an execution is already active");
    err.status = 409;
    throw err;
  }
  const taskId = existingTask?.id || makeId("task_control", 16);
  const ts = nowIso();
  const task = existingTask || {
    id: taskId,
    task_id: taskId,
    plan_id: plan.id,
    goal: plan.goal,
    state: "running",
    current_step: 0,
    total_steps: plan.steps.length,
    completed_steps: 0,
    failed_steps: 0,
    created_at: ts,
    updated_at: ts,
    completed_at: null,
    error: null,
    step_results: [],
  };
  task.state = "running";
  task.updated_at = ts;
  task.error = null;
  tasks.set(taskId, task);
  plan.task_id = taskId;
  plan.updated_at = ts;

  runState.active = true;
  runState.kind = "task";
  runState.task_id = taskId;
  runState.plan_id = plan.id;
  runState.started_at = Date.now() / 1000;
  runState.finished_at = null;
  runState.result = null;
  runState.error = null;
  runState.timeline = [];
  runState.timelineSeq = 0;
  runState.cancelled = false;

  const startedMs = Date.now();
  (async () => {
    for (const step of plan.steps) {
      if (runState.cancelled) {
        task.state = "cancelled";
        break;
      }
      if (task.step_results.some((r) => r.step_id === step.id && r.success)) {
        continue;
      }
      task.current_step = step.sequence;
      task.updated_at = nowIso();
      await new Promise((r) => setTimeout(r, 120));
      const res = executeSimulatedTool(step.tool_id, step.arguments || {});
      const stepRes = {
        step_id: step.id,
        sequence: step.sequence,
        tool_id: step.tool_id,
        success: res.success,
        duration_ms: 15,
        error: res.error || null,
        artifacts: [],
      };
      task.step_results = task.step_results.filter((r) => r.step_id !== step.id);
      task.step_results.push(stepRes);
      task.completed_steps = task.step_results.filter((r) => r.success).length;
      task.failed_steps = task.step_results.filter((r) => !r.success).length;
      recordAudit(res.success ? "ToolExecuted" : "ToolFailed", {
        source: "task",
        tool_id: step.tool_id,
        task_id: taskId,
        duration_ms: 15,
      });
    }
    if (task.state !== "cancelled") {
      task.state = task.failed_steps > 0 ? "failed" : "completed";
    }
    task.completed_at = nowIso();
    task.updated_at = task.completed_at;
    runState.result = {
      ...task,
      duration_ms: Date.now() - startedMs,
      summary: `${task.completed_steps}/${task.total_steps} steps completed`,
      artifacts: [],
    };
    runState.active = false;
    runState.finished_at = Date.now() / 1000;
  })();

  return runSnapshot();
}

function buildTaskDetail(task) {
  const plan = plans.get(task.plan_id);
  const byStep = new Map(task.step_results.map((r) => [r.step_id, r]));
  const timeline = (plan?.steps || []).map((step) => {
    const res = byStep.get(step.id);
    let status = "pending";
    if (res) status = res.success ? "completed" : "failed";
    else if (task.state === "running" && step.sequence === (task.current_step || 0) + 1) status = "running";
    return {
      step_id: step.id,
      sequence: step.sequence,
      description: step.description,
      tool_id: step.tool_id,
      risk_estimate: step.risk_estimate,
      status,
      duration_ms: res?.duration_ms ?? null,
      error: res?.error ?? null,
      artifacts: res?.artifacts || [],
    };
  });
  return { ...task, timeline };
}

function healthSnapshot() {
  const components = [
    { component: "core", status: "healthy" },
    { component: "events", status: "healthy" },
    { component: "intelligence", status: "healthy" },
    { component: "memory", status: "healthy" },
    { component: "tools", status: "healthy" },
    { component: "agent", status: "healthy" },
    { component: "workspace", status: "healthy" },
    { component: "planning", status: "healthy" },
    { component: "task", status: "healthy" },
    { component: "scheduler", status: "healthy" },
    { component: "control", status: "healthy" },
  ];
  return {
    overall: "HEALTHY",
    version: SAGE_VERSION,
    components,
    health_available: true,
    health_error: null,
  };
}

function stateSnapshot() {
  const byType = {};
  for (const m of memories.values()) {
    if (m.deleted) continue;
    byType[m.type] = (byType[m.type] || 0) + 1;
  }
  const activeMemories = Array.from(memories.values()).filter((m) => !m.deleted);
  const deletedMemories = Array.from(memories.values()).filter((m) => m.deleted);
  return {
    status: healthSnapshot(),
    hud: {
      overall: "HEALTHY",
      sections: {
        memory: {
          available: true,
          data: {
            total: activeMemories.length,
            by_type: byType,
            expired: 0,
            deleted: deletedMemories.length,
            fts_enabled: false,
            schema_version: 1,
            embeddings_enabled: false,
            embedding_model: "nomic-embed-text",
          },
        },
        workspace: {
          available: true,
          data: {
            count: workspaces.length,
            workspaces: workspaces.slice(0, 5),
          },
        },
        delegation: {
          available: false,
          error: "delegation disabled in configuration",
          data: { count: delegationTasks.length, tasks: delegationTasks.slice(0, 5) },
        },
      },
    },
    agent: {
      enabled: true,
      available: true,
      status: "healthy",
      current: runState.active && runState.kind === "agent"
        ? {
            state: runState.approvals.size > 0 ? "waiting_for_approval" : "running",
            steps: runState.timeline.filter((e) => e.event === "AgentStepStarted").length,
            tool_calls: runState.timeline.filter((e) => e.event === "AgentToolCallCompleted").length,
            failed_tool_calls: runState.timeline.filter((e) => e.event === "AgentToolCallCompleted" && e.success === false).length,
            provider: process.env.NVIDIA_NIM_API_KEY ? "nim" : "mock",
            model: process.env.NVIDIA_NIM_API_KEY ? "nvidia/nemotron-3.5-lightning-30b-a3b" : "mock-sage-v1",
          }
        : {},
    },
    planning: { enabled: true, available: true, status: "healthy" },
    task: { enabled: true, available: true, status: "healthy" },
    run: runSnapshot(),
    runs: agentRuns.slice(0, MAX_RUNS),
    plans: Array.from(plans.values()).reverse().slice(0, MAX_PLANS),
    tasks: Array.from(tasks.values()).reverse().slice(0, MAX_TASKS),
  };
}

// --- Express application ---

const app = express();
app.disable("x-powered-by");
app.use(express.json({ limit: MAX_BODY_BYTES }));

app.use((req, res, next) => {
  res.setHeader("Cache-Control", "no-store");
  res.setHeader("X-Content-Type-Options", "nosniff");
  res.setHeader("Referrer-Policy", "no-referrer");
  next();
});

function requireToken(req, res, next) {
  const supplied = req.get("X-GreatSage-Token");
  if (!supplied) return res.status(403).json({ error: "forbidden" });
  const a = Buffer.from(supplied, "utf-8");
  const b = Buffer.from(TOKEN, "utf-8");
  if (a.length !== b.length || !crypto.timingSafeEqual(a, b)) {
    return res.status(403).json({ error: "forbidden" });
  }
  return next();
}

// Static frontend assets
app.get("/", (_req, res) => {
  const page = INDEX_TEMPLATE.replace("__GREATSAGE_TOKEN__", escapeHtmlAttr(TOKEN));
  res.type("html").send(page);
});

app.get("/styles.css", (_req, res) => {
  res.sendFile(path.join(__dirname, "public", "styles.css"));
});

app.get("/app.js", (_req, res) => {
  res.sendFile(path.join(__dirname, "public", "app.js"));
});

app.get("/favicon.ico", (_req, res) => {
  res.status(204).end();
});

// Core state & read endpoints
app.get("/api/state", requireToken, (_req, res) => {
  res.json(stateSnapshot());
});

app.get("/api/plans", requireToken, (_req, res) => {
  res.json({ plans: Array.from(plans.values()).reverse().slice(0, MAX_PLANS) });
});

app.get("/api/plans/:id", requireToken, (req, res) => {
  const plan = plans.get(req.params.id);
  if (!plan) return res.status(404).json({ error: `plan not found: ${req.params.id}` });
  return res.json({ plan });
});

app.post("/api/plans", requireToken, (req, res) => {
  const goal = typeof req.body?.goal === "string" ? req.body.goal.trim() : "";
  if (!goal) return res.status(400).json({ error: "goal must not be empty" });
  if (goal.length > MAX_GOAL) return res.status(400).json({ error: `goal must be at most ${MAX_GOAL} characters` });
  const ws = req.body?.workspace_id
    ? workspaces.find((w) => w.id === req.body.workspace_id)
    : req.body?.workspace_root
      ? workspaces.find((w) => w.root === req.body.workspace_root)
      : null;
  const plan = createDeterministicPlan(goal, ws || null);
  return res.status(201).json({ plan });
});

app.post("/api/plans/:id/approve", requireToken, (req, res) => {
  if (req.body?.approved !== true) return res.status(400).json({ error: "explicit approval required" });
  const plan = plans.get(req.params.id);
  if (!plan) return res.status(404).json({ error: `plan not found: ${req.params.id}` });
  if (plan.status !== "draft") return res.status(400).json({ error: `plan ${plan.id} is already ${plan.status}` });
  plan.status = "ready";
  plan.updated_at = nowIso();
  recordAudit("PlanApproved", { source: "planning", decision: "APPROVED", payload: { plan_id: plan.id } });
  return res.json({ plan });
});

app.post("/api/plans/:id/run", requireToken, (req, res) => {
  if (req.body?.approved !== true) return res.status(400).json({ error: "explicit approval required" });
  const plan = plans.get(req.params.id);
  if (!plan) return res.status(404).json({ error: `plan not found: ${req.params.id}` });
  if (plan.status !== "ready") {
    return res.status(400).json({ error: `plan ${plan.id} is ${plan.status}; approve it before execution` });
  }
  try {
    return res.status(202).json(startTaskRun(plan));
  } catch (err) {
    return res.status(err.status || 500).json({ error: err.message });
  }
});

app.get("/api/tasks", requireToken, (_req, res) => {
  res.json({ tasks: Array.from(tasks.values()).reverse().slice(0, MAX_TASKS) });
});

app.get("/api/tasks/:id", requireToken, (req, res) => {
  const task = tasks.get(req.params.id);
  if (!task) return res.status(404).json({ error: `task not found: ${req.params.id}` });
  return res.json({ task: buildTaskDetail(task) });
});

app.post("/api/tasks/:id/cancel", requireToken, (req, res) => {
  const task = tasks.get(req.params.id);
  if (!task) return res.status(404).json({ error: `task not found: ${req.params.id}` });
  if (runState.active && runState.task_id === task.id) {
    runState.cancelled = true;
  }
  task.state = "cancelled";
  task.updated_at = nowIso();
  return res.json({ task });
});

app.post("/api/tasks/:id/resume", requireToken, (req, res) => {
  if (req.body?.approved !== true) return res.status(400).json({ error: "explicit approval required" });
  const task = tasks.get(req.params.id);
  if (!task) return res.status(404).json({ error: `task not found: ${req.params.id}` });
  const plan = plans.get(task.plan_id);
  if (!plan) return res.status(404).json({ error: "backing plan not found" });
  try {
    return res.status(202).json(startTaskRun(plan, task));
  } catch (err) {
    return res.status(err.status || 500).json({ error: err.message });
  }
});

app.get("/api/runs", requireToken, (_req, res) => {
  res.json({ runs: agentRuns.slice(0, MAX_RUNS) });
});

app.get("/api/runs/:id", requireToken, (req, res) => {
  const run = agentRuns.find((r) => r.task_id === req.params.id);
  if (!run) return res.status(404).json({ error: `agent run not found: ${req.params.id}` });
  return res.json({ run });
});

app.post("/api/agent", requireToken, (req, res) => {
  const prompt = typeof req.body?.prompt === "string" ? req.body.prompt.trim() : "";
  if (!prompt) return res.status(400).json({ error: "prompt must not be empty" });
  if (prompt.length > MAX_PROMPT) return res.status(400).json({ error: `prompt must be at most ${MAX_PROMPT} characters` });
  let max_steps = null;
  if (req.body?.max_steps !== undefined && req.body?.max_steps !== null && req.body?.max_steps !== "") {
    max_steps = Number(req.body.max_steps);
    if (!Number.isInteger(max_steps) || max_steps < 1 || max_steps > 25) {
      return res.status(400).json({ error: "max_steps must be 1..25" });
    }
  }
  try {
    const snap = startAgentRun({
      prompt,
      session_id: req.body?.session_id || null,
      provider: req.body?.provider || null,
      model: req.body?.model || null,
      max_steps,
    });
    return res.status(202).json(snap);
  } catch (err) {
    return res.status(err.status || 500).json({ error: err.message });
  }
});

app.post(["/api/agent/cancel", "/api/run/cancel"], requireToken, (_req, res) => {
  runState.cancelled = true;
  rejectAllApprovals();
  res.json(runSnapshot());
});

app.post("/api/approvals/:id/:decision(approve|reject)", requireToken, (req, res) => {
  const entry = runState.approvals.get(req.params.id);
  if (!entry) return res.status(404).json({ error: "approval is not pending" });
  entry.resolve(req.params.decision === "approve");
  return res.json(runSnapshot());
});

// Workspaces
app.get("/api/workspaces", requireToken, (_req, res) => {
  res.json({ workspaces });
});

app.post("/api/workspaces/scan", requireToken, (req, res) => {
  const root = typeof req.body?.root === "string" ? req.body.root.trim() : "";
  if (!root) return res.status(400).json({ error: "root must not be empty" });
  if (root.length > MAX_PATH) return res.status(400).json({ error: `root must be at most ${MAX_PATH} characters` });
  try {
    const workspace = scanWorkspacePath(root);
    return res.json({ workspace });
  } catch (err) {
    return res.status(400).json({ error: err.message });
  }
});

// Chat (tool-free, in-memory)
function chatHistoryStatus() {
  return {
    history_available: false,
    history_detail: "Running in ephemeral container memory (sage-chat.db unavailable).",
  };
}

function chatSessionSummary(session) {
  return {
    id: session.id,
    title: session.title,
    turns: Math.floor(session.messages.length / 2) || session.messages.length,
    created_at: session.created_at,
    updated_at: session.updated_at,
  };
}

app.get("/api/chat/sessions", requireToken, (_req, res) => {
  const list = Array.from(chatSessions.values())
    .sort((a, b) => b.updated_at.localeCompare(a.updated_at))
    .slice(0, MAX_SESSIONS)
    .map(chatSessionSummary);
  res.json({ sessions: list, ...chatHistoryStatus() });
});

app.get("/api/chat/sessions/:id", requireToken, (req, res) => {
  const session = chatSessions.get(req.params.id);
  if (!session) return res.status(404).json({ error: `chat session not found: ${req.params.id}` });
  return res.json({
    session: chatSessionSummary(session),
    messages: session.messages.slice(-100),
    ...chatHistoryStatus(),
  });
});

app.post("/api/chat", requireToken, async (req, res) => {
  const message = typeof req.body?.message === "string" ? req.body.message.trim() : "";
  if (!message) return res.status(400).json({ error: "message must not be empty" });
  if (message.length > MAX_PROMPT) return res.status(400).json({ error: `message must be at most ${MAX_PROMPT} characters` });

  let session;
  if (req.body?.session_id) {
    session = chatSessions.get(req.body.session_id);
    if (!session) return res.status(404).json({ error: `chat session not found: ${req.body.session_id}` });
  } else {
    const id = makeId("chat", 12);
    const ts = nowIso();
    session = {
      id,
      title: safeText(message, 48),
      messages: [],
      created_at: ts,
      updated_at: ts,
    };
    chatSessions.set(id, session);
  }

  session.messages.push({ role: "user", content: message, created_at: nowIso() });
  session.updated_at = nowIso();

  const reply = await generateChatReply(session.messages.slice(-40));
  session.messages.push({ role: "assistant", content: reply, created_at: nowIso() });
  session.updated_at = nowIso();

  return res.json({
    session: chatSessionSummary(session),
    messages: session.messages.slice(-100),
    ...chatHistoryStatus(),
  });
});

app.post("/api/chat/sessions/:id/delete", requireToken, (req, res) => {
  if (req.body?.confirm !== true) return res.status(400).json({ error: "explicit confirmation required" });
  if (!chatSessions.has(req.params.id)) {
    return res.status(404).json({ error: `chat session not found: ${req.params.id}` });
  }
  chatSessions.delete(req.params.id);
  return res.json({ deleted: req.params.id, deleted_count: 1, ...chatHistoryStatus() });
});

app.post("/api/chat/clear", requireToken, (req, res) => {
  if (req.body?.confirm !== true) return res.status(400).json({ error: "explicit confirmation required" });
  const cleared = chatSessions.size;
  chatSessions.clear();
  return res.json({ cleared, ...chatHistoryStatus() });
});

// Memory (in-memory, content hidden on list)
function memorySummary(item) {
  return {
    id: item.id,
    type: item.type,
    source: item.source,
    provenance: item.provenance,
    confidence: item.confidence,
    created_at: item.created_at,
    updated_at: item.updated_at,
    expires_at: item.expires_at,
    session_id: item.session_id,
    score: null,
    match_reason: "listed",
  };
}

app.get("/api/memories", requireToken, (req, res) => {
  const query = typeof req.query.query === "string" ? req.query.query.trim().toLowerCase() : "";
  const type = typeof req.query.type === "string" ? req.query.type.trim().toLowerCase() : "";
  const limit = Math.min(MAX_MEMORIES, Math.max(1, Number(req.query.limit) || MAX_MEMORIES));
  let items = Array.from(memories.values()).filter((m) => !m.deleted);
  if (type && type !== "all") items = items.filter((m) => m.type === type);
  if (query) items = items.filter((m) => m.content.toLowerCase().includes(query) || m.source.toLowerCase().includes(query));
  items.sort((a, b) => b.created_at.localeCompare(a.created_at));
  res.json({
    items: items.slice(0, limit).map(memorySummary),
    total: items.length,
    query: query || null,
    semantic: req.query.semantic === "1" || req.query.semantic === "true",
  });
});

app.get("/api/memories/:id", requireToken, (req, res) => {
  const item = memories.get(req.params.id);
  if (!item || item.deleted) return res.status(404).json({ error: `memory not found: ${req.params.id}` });
  const reveal = req.query.reveal === "1" || req.query.reveal === "true";
  const view = memorySummary(item);
  if (reveal) view.content = item.content.slice(0, MAX_MEMORY_CONTENT);
  return res.json({ memory: view });
});

app.post("/api/memories", requireToken, (req, res) => {
  const content = typeof req.body?.content === "string" ? req.body.content.trim() : "";
  if (!content) return res.status(400).json({ error: "content must not be empty" });
  if (content.length > MAX_MEMORY_CONTENT) {
    return res.status(400).json({ error: `content must be at most ${MAX_MEMORY_CONTENT} characters` });
  }
  const allowedTypes = new Set(["working", "long_term", "episodic", "semantic"]);
  const type = allowedTypes.has(req.body?.type) ? req.body.type : "long_term";
  const confidence = req.body?.confidence !== undefined ? Number(req.body.confidence) : 0.8;
  if (!Number.isFinite(confidence) || confidence < 0 || confidence > 1) {
    return res.status(400).json({ error: "confidence must be between 0.0 and 1.0" });
  }
  const ts = nowIso();
  const item = {
    id: makeId("mem", 12),
    type,
    content,
    source: safeText(req.body?.source || "dashboard", 120),
    provenance: safeText(req.body?.provenance || "user_explicit", 120),
    confidence,
    expires_at: req.body?.expires_at || null,
    session_id: req.body?.session_id || null,
    created_at: ts,
    updated_at: ts,
    deleted: false,
  };
  memories.set(item.id, item);
  recordAudit("MemoryAdded", { source: "memory", payload: { id: item.id, type } });
  return res.status(201).json({ memory: memorySummary(item) });
});

app.post("/api/memories/:id/update", requireToken, (req, res) => {
  const item = memories.get(req.params.id);
  if (!item || item.deleted) return res.status(404).json({ error: `memory not found: ${req.params.id}` });
  if (typeof req.body?.content === "string") {
    const cleaned = req.body.content.trim();
    if (!cleaned) return res.status(400).json({ error: "content must not be empty" });
    item.content = cleaned.slice(0, MAX_MEMORY_CONTENT);
  }
  if (req.body?.confidence !== undefined) {
    const c = Number(req.body.confidence);
    if (!Number.isFinite(c) || c < 0 || c > 1) {
      return res.status(400).json({ error: "confidence must be between 0.0 and 1.0" });
    }
    item.confidence = c;
  }
  if (req.body?.expires_at !== undefined) item.expires_at = req.body.expires_at || null;
  item.updated_at = nowIso();
  return res.json({ memory: memorySummary(item) });
});

app.post("/api/memories/:id/delete", requireToken, (req, res) => {
  if (req.body?.confirm !== true) return res.status(400).json({ error: "explicit confirmation required" });
  const item = memories.get(req.params.id);
  if (!item || item.deleted) return res.status(404).json({ error: `memory not found: ${req.params.id}` });
  item.deleted = true;
  item.updated_at = nowIso();
  recordAudit("MemoryDeleted", { source: "memory", payload: { id: item.id } });
  return res.json({ deleted: item.id, deleted_count: 1 });
});

app.post("/api/memories/reindex", requireToken, (req, res) => {
  if (req.body?.confirm !== true) return res.status(400).json({ error: "explicit confirmation required" });
  return res.json({ model: "nomic-embed-text", embedded: 0, failed: 0, skipped: memories.size });
});

// Activity / logs / tools / system / services
app.get("/api/activity", requireToken, (req, res) => {
  const query = typeof req.query.query === "string" ? req.query.query.trim().toLowerCase() : "";
  const eventFilter = typeof req.query.event === "string" ? req.query.event.trim().toLowerCase() : "";
  const sourceFilter = typeof req.query.source === "string" ? req.query.source.trim().toLowerCase() : "";
  const limit = Math.min(100, Math.max(1, Number(req.query.limit) || 50));
  const matches = auditEntries.filter((entry) => {
    if (eventFilter && !String(entry.event || "").toLowerCase().includes(eventFilter)) return false;
    if (sourceFilter && String(entry.source || "").toLowerCase() !== sourceFilter) return false;
    if (query && !JSON.stringify(entry).toLowerCase().includes(query)) return false;
    return true;
  });
  res.json({ entries: matches.slice(0, limit), total: matches.length, available: true, detail: null });
});

app.get("/api/logs", requireToken, (req, res) => {
  const level = typeof req.query.level === "string" ? req.query.level.trim().toUpperCase() : "";
  const lines = Math.min(200, Math.max(1, Number(req.query.lines) || 100));
  const filtered = level ? logEntries.filter((e) => e.level === level) : logEntries;
  res.json({ entries: filtered.slice(0, lines), available: true, detail: null });
});

app.get("/api/tools", requireToken, (_req, res) => {
  const recent = auditEntries.filter((e) => String(e.event || "").startsWith("Tool")).slice(0, 40);
  res.json({ tools: toolsCatalog, recent, available: true, detail: null });
});

app.get("/api/system", requireToken, (_req, res) => {
  res.json({
    sage_version: SAGE_VERSION,
    platform: {
      system: os.type(),
      release: os.release(),
      machine: os.arch(),
      python: `Node.js ${process.version}`,
    },
    cpu: { logical_cpus: os.cpus().length },
    memory: { total_gib: Number((os.totalmem() / 1024 ** 3).toFixed(1)) },
    gpu: [],
    storage: [],
    providers: providerViews(),
    config: configSummary(),
  });
});

app.get("/api/services", requireToken, (_req, res) => {
  res.json({
    voice: {
      health: {
        available: true,
        status: "healthy",
        stt_backend: "mock",
        stt_available: true,
        tts_backend: "mock",
        tts_available: true,
        detail: "Mock STT/TTS active in container runtime",
      },
      transcripts: voiceTranscripts.slice(0, 10),
    },
    vision: {
      health: {
        available: false,
        status: "unavailable",
        backend: "stub",
        backend_available: false,
        grounding: "stub",
        detail: "Screen capture is unavailable in headless Linux container",
      },
      captures: visionCaptures.slice(0, 10),
    },
    delegation: {
      health: {
        enabled: false,
        available: false,
        status: "disabled",
        detail: "disabled by configuration",
      },
      tasks: delegationTasks.slice(0, 10),
    },
    scheduler: {
      health: {
        enabled: true,
        available: true,
        status: "healthy",
        detail: "Manual tick mode (no daemon)",
      },
      schedules: schedules.slice(0, 10),
    },
    telegram: {
      health: {
        enabled: Boolean(process.env.TELEGRAM_BOT_TOKEN),
        available: Boolean(process.env.TELEGRAM_BOT_TOKEN),
        status: process.env.TELEGRAM_BOT_TOKEN ? "healthy" : "disabled",
        allowed_chats: 0,
        detail: process.env.TELEGRAM_BOT_TOKEN ? "Token configured" : "TELEGRAM_BOT_TOKEN unset",
      },
    },
  });
});

app.post("/api/voice/transcribe", requireToken, (req, res) => {
  const text = typeof req.body?.text === "string" ? req.body.text.trim() : "";
  if (!text) return res.status(400).json({ error: "text must not be empty" });
  if (text.length > MAX_SERVICE_TEXT) return res.status(400).json({ error: `text must be at most ${MAX_SERVICE_TEXT} characters` });
  const record = {
    id: makeId("utt", 12),
    backend: "mock",
    text_chars: text.length,
    duration_ms: 42,
    created_at: nowIso(),
  };
  voiceTranscripts.unshift(record);
  if (voiceTranscripts.length > 10) voiceTranscripts.length = 10;
  recordAudit("VoiceTranscribed", { source: "voice", payload: { id: record.id, text_chars: record.text_chars } });
  return res.json({ transcript: { ...record, text: safeText(text, MAX_SERVICE_TEXT) } });
});

app.post("/api/voice/speak", requireToken, (req, res) => {
  const text = typeof req.body?.text === "string" ? req.body.text.trim() : "";
  if (!text) return res.status(400).json({ error: "text must not be empty" });
  if (text.length > MAX_SERVICE_TEXT) return res.status(400).json({ error: `text must be at most ${MAX_SERVICE_TEXT} characters` });
  const record = {
    id: makeId("tts", 12),
    backend: "mock",
    text_chars: text.length,
    size_bytes: 44 + text.length * 320,
    format: "wav",
    duration_ms: 35,
    created_at: nowIso(),
  };
  recordAudit("VoiceSpoken", { source: "voice", payload: { id: record.id, size_bytes: record.size_bytes } });
  return res.json({ speech: record });
});

app.post("/api/schedules/tick", requireToken, (req, res) => {
  if (req.body?.confirm !== true) return res.status(400).json({ error: "explicit confirmation required" });
  const ts = nowIso();
  for (const item of schedules) {
    item.last_status = "completed";
    item.last_summary = `Briefing checked at ${ts}`;
    item.next_run_at = new Date(Date.now() + item.interval_seconds * 1000).toISOString();
  }
  recordAudit("SchedulerTicked", { source: "scheduler", payload: { ran_count: schedules.length } });
  return res.json({ ran_count: schedules.length });
});

app.post("/api/delegation/:id/cancel", requireToken, (_req, res) => {
  return res.status(503).json({ error: "delegation is disabled in configuration" });
});

app.use((_req, res) => {
  res.status(404).json({ error: "not found" });
});

app.use((err, _req, res, _next) => {
  if (err.type === "entity.parse.failed") {
    return res.status(400).json({ error: "invalid JSON" });
  }
  if (err.type === "entity.too.large") {
    return res.status(413).json({ error: "request body too large" });
  }
  return res.status(500).json({ error: "control request failed" });
});

app.listen(PORT, HOST, () => {
  console.log(`Great Sage Control Plane listening on http://${HOST}:${PORT}/`);
});
