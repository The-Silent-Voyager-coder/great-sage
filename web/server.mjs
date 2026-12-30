import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import express from "express";
import { buildRaphaelStatus, computeStabilityStreak, recallMemories, validateNormalizedBoxes } from "./lib/raphael-gates.mjs";
import {
  buildConfigProviders,
  buildProviderViews,
  buildTraceSummary,
  getDefaultProviderId,
  getProviderEndpoint,
  getProviderModel,
  getProviderModelsEndpoint,
  getProviderSpec,
  isProviderConfigured,
  isValidChatProvider,
  isValidModelSlug,
  safeMathEval,
} from "./lib/providers.mjs";
import { estimateCatalogTokens, selectToolsForPrompt } from "./lib/tool-router.mjs";
import {
  DEFAULT_CHUNK_CHARS,
  DEFAULT_MAX_CHUNKS,
  buildIngestionPreview,
  prepareChatAttachments,
  prepareChatMedia,
  scanAllowedDirectory,
} from "./lib/doc-ingest.mjs";
import {
  buildMediaSummaryPreview,
  buildMemoryRecallBlock,
  buildVisionFallbackCandidates,
  isTransientVisionError,
} from "./lib/chat-upgrades.mjs";
import {
  TINY_HEALTHCHECK_PNG_DATA_URL,
  buildPlanRiskSummary,
  buildRecallPreview,
  classifyModelCapabilities,
  extractDeltaTextFromSsePayload,
  parseSseBuffer,
} from "./lib/polish-helpers.mjs";
import {
  createPythonBridge,
  liveDisabledReason,
  resolveLiveRoute,
} from "./lib/python-bridge.mjs";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const PORT = Number(process.env.PORT) || 3000;
const HOST = "0.0.0.0";
const SAGE_VERSION = "0.8.0";

// Live mode: GREATSAGE_PYTHON_URL points at `greatsage serve` on loopback.
// Only a valid loopback URL starts the server; invalid targets refuse startup
// instead of silently falling back to the simulated preview store.
const PYTHON_URL_RAW = (process.env.GREATSAGE_PYTHON_URL || "").trim();
let pythonBridge = null;
if (PYTHON_URL_RAW) {
  try {
    pythonBridge = createPythonBridge({ baseUrl: PYTHON_URL_RAW, env: process.env });
  } catch (err) {
    console.error(`Great Sage live bridge configuration error: ${err.message}`);
    process.exit(1);
  }
}
const LIVE_MODE = Boolean(pythonBridge);

function liveBridgeInfo() {
  return {
    mode: LIVE_MODE ? "live" : "preview",
    simulated: !LIVE_MODE,
    python_url: LIVE_MODE ? pythonBridge.baseUrl : null,
  };
}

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
const MAX_MEMORIES = 500;
const MAX_INGEST_PREVIEWS = 10;
const INGEST_PREVIEW_TTL_MS = 10 * 60 * 1000;
const MAX_MEDIA_SUMMARY_PREVIEWS = 12;
const MAX_WORKSPACES = 25;
const MAX_SESSIONS = 50;
const DEFAULT_NIM_MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b";
const DEFAULT_OPENROUTER_MODEL = "nvidia/nemotron-3.5-super-vl:free";

let chatBusy = false;
const ingestPreviews = new Map();
const mediaSummaryPreviews = new Map();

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

const traceEntries = [];
const MAX_TRACES = 200;
function recordTrace(entry) {
  traceEntries.unshift({
    id: makeId("trc", 10),
    at: nowIso(),
    kind: entry.kind || "chat",
    provider: entry.provider || "mock",
    model: entry.model || "",
    ok: Boolean(entry.ok),
    duration_ms: Number.isFinite(entry.duration_ms) ? Math.max(0, Math.round(entry.duration_ms)) : 0,
    usage: entry.usage || null,
    tool_ids: Array.isArray(entry.tool_ids) ? entry.tool_ids.slice(0, 20) : [],
  });
  if (traceEntries.length > MAX_TRACES) traceEntries.length = MAX_TRACES;
}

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
    simulated: !LIVE_MODE,
  };
}

// --- Configuration summary (matches ControlState._config_summary) ---

function isWithinDir(targetPath, baseDir) {
  const base = path.resolve(baseDir);
  const resolved = path.resolve(targetPath);
  return resolved === base || resolved.startsWith(base + path.sep);
}

function getNimModel() {
  return (process.env.NVIDIA_NIM_MODEL || "").trim() || DEFAULT_NIM_MODEL;
}

function getOpenRouterModel() {
  return (process.env.OPENROUTER_MODEL || "").trim() || DEFAULT_OPENROUTER_MODEL;
}

function getConfiguredDefaultProvider() {
  return getDefaultProviderId(process.env);
}

function evaluateToolPolicy(toolId) {
  const def = toolsCatalog.find((t) => t.id === toolId);
  if (!def) {
    return { allowed: false, decision: "DENY", risk: "critical", reason: `unknown tool rejected by security policy: ${toolId}`, def: null };
  }
  const risk = String(def.risk_level || def.risk || "high").toLowerCase();
  if (risk === "critical") {
    return { allowed: false, decision: "DENY", risk: "critical", reason: `critical-risk tool ${toolId} is denied in every mode`, def };
  }
  if (risk === "medium" || risk === "high") {
    return { allowed: true, decision: "ASK", risk, reason: `risk level ${risk} requires explicit human approval`, def };
  }
  return { allowed: true, decision: "ALLOW", risk, reason: "allowed by security policy", def };
}

function configSummary() {
  const nimEnabled = Boolean((process.env.NVIDIA_NIM_API_KEY || "").trim());
  const openrouterEnabled = Boolean((process.env.OPENROUTER_API_KEY || "").trim());
  const opencodeEnabled = Boolean((process.env.OPENCODE_API_KEY || process.env.OPENCODE_SERVER_PASSWORD || "").trim());
  const telegramEnabled = Boolean((process.env.TELEGRAM_BOT_TOKEN || "").trim());
  const haConfigured = Boolean((process.env.HA_BASE_URL || "").trim() && (process.env.HA_TOKEN || "").trim());
  const defaultProvider = getConfiguredDefaultProvider();
  return {
    core: {
      name: "Great Sage",
      timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC",
      data_dir: "browser-synced Firestore (optional) / in-memory",
      logs_dir: "in-memory",
    },
    ai: {
      default_provider: defaultProvider,
      fallback_provider: "mock",
      providers: buildConfigProviders(process.env),
    },
    memory: {
      enabled: true,
      database_path: "Firestore (when signed in) / in-memory",
      embeddings_enabled: false,
      embedding_model: "nomic-embed-text",
      auto_save_conversations: false,
    },
    security: {
      mode: "normal",
      auto_approve_read: true,
      audit_log: "in-memory + Firestore append-only (when signed in)",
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
    home_assistant: { enabled: haConfigured, base_url_set: Boolean((process.env.HA_BASE_URL || "").trim()) },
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
  return buildProviderViews(process.env);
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
  const steps = [];
  for (let i = 0; i < clauses.length; i += 1) {
    const clause = clauses[i];
    const [tool_id, args] = toolForKeyword(clause);
    const id = makeId("step", 8);
    steps.push({
      id,
      sequence: i + 1,
      description: clause.slice(0, 200) || `Step ${i + 1}`,
      tool_id,
      arguments: args,
      arguments_preview: safeText(JSON.stringify(args), 600),
      risk_estimate: PLAN_TOOL_RISK[tool_id] || "low",
      acceptance_criteria: `${tool_id} succeeds and output is non-empty or success true`,
      rollback_hint: rollbackHint(tool_id),
      depends_on: i > 0 ? [steps[i - 1].id] : [],
    });
  }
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
  if (!isWithinDir(resolved, allowedRoot)) {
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

// --- Safe built-in tool simulation for preview agent / task runs ---
//
// This path exists ONLY for explicit preview/demo mode (GREATSAGE_PYTHON_URL
// unset). In live mode it refuses to run so Node can never bypass the Python
// security pipeline.

function executeSimulatedToolInner(toolId, args) {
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
    if (!isWithinDir(target, process.cwd())) {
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
    if (!isWithinDir(target, process.cwd())) {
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
  if (toolId === "system.uptime") {
    return {
      success: true,
      output: { process_uptime_seconds: Math.round(process.uptime()), host_uptime_seconds: Math.round(os.uptime()) },
    };
  }
  if (toolId === "system.memory") {
    const mem = process.memoryUsage();
    return {
      success: true,
      output: {
        rss_mib: Number((mem.rss / 1024 ** 2).toFixed(1)),
        heap_used_mib: Number((mem.heapUsed / 1024 ** 2).toFixed(1)),
        host_free_gib: Number((os.freemem() / 1024 ** 3).toFixed(2)),
      },
    };
  }
  if (toolId === "system.env_summary") {
    return {
      success: true,
      output: {
        node_version: process.version,
        configured_providers: buildProviderViews(process.env).filter((p) => p.state === "ready").map((p) => p.id),
      },
    };
  }
  if (toolId === "filesystem.stat") {
    const target = path.resolve(process.cwd(), String(args?.path || "."));
    if (!isWithinDir(target, process.cwd())) return { success: false, error: "path outside allowed root" };
    try {
      const st = fs.lstatSync(target);
      return {
        success: true,
        output: {
          path: args?.path || ".",
          is_file: st.isFile(),
          is_dir: st.isDirectory(),
          is_symlink: st.isSymbolicLink(),
          size_bytes: st.size,
          modified_at: st.mtime.toISOString(),
        },
      };
    } catch (err) {
      return { success: false, error: err.message };
    }
  }
  if (toolId === "filesystem.hash") {
    const target = path.resolve(process.cwd(), String(args?.path || ""));
    if (!isWithinDir(target, process.cwd())) return { success: false, error: "path outside allowed root" };
    try {
      const buf = fs.readFileSync(target);
      const sha256 = crypto.createHash("sha256").update(buf).digest("hex");
      return { success: true, output: { path: args?.path, sha256, size_bytes: buf.length } };
    } catch (err) {
      return { success: false, error: err.message };
    }
  }
  if (toolId === "memory.stats") {
    const active = Array.from(memories.values()).filter((m) => !m.deleted);
    const by_type = {};
    for (const m of active) by_type[m.type] = (by_type[m.type] || 0) + 1;
    return { success: true, output: { total: active.length, by_type } };
  }
  if (toolId === "analysis.json_validate") {
    try {
      const parsed = JSON.parse(String(args?.text || "{}"));
      return {
        success: true,
        output: { valid: true, type: Array.isArray(parsed) ? "array" : typeof parsed, keys: parsed && typeof parsed === "object" ? Object.keys(parsed).length : 0 },
      };
    } catch (err) {
      return { success: true, output: { valid: false, error: err.message } };
    }
  }
  if (toolId === "analysis.math_eval") {
    try {
      return { success: true, output: { expression: String(args?.expression || ""), value: safeMathEval(args?.expression) } };
    } catch (err) {
      return { success: false, error: err.message };
    }
  }
  if (toolId === "analysis.regex_test") {
    const pat = String(args?.pattern || "");
    const sample = String(args?.text || "");
    if (pat.length > 120 || sample.length > 1000) return { success: false, error: "input exceeds safe limits" };
    try {
      const re = new RegExp(pat, String(args?.flags || "").replace(/[^gimsuy]/g, ""));
      return { success: true, output: { matched: re.test(sample) } };
    } catch (err) {
      return { success: false, error: err.message };
    }
  }
  if (toolId === "analysis.diff_text") {
    const a = String(args?.before || "").split("\n");
    const b = String(args?.after || "").split("\n");
    const setA = new Set(a);
    const setB = new Set(b);
    return {
      success: true,
      output: {
        added: b.filter((l) => !setA.has(l)).slice(0, 40),
        removed: a.filter((l) => !setB.has(l)).slice(0, 40),
      },
    };
  }
  return {
    success: true,
    output: { simulated: true, tool_id: toolId, message: "Executed inside container sandbox stub." },
  };
}

function executeSimulatedTool(toolId, args) {
  if (LIVE_MODE) {
    const err = new Error(
      "simulated tool execution is disabled while GREATSAGE_PYTHON_URL is configured; every tool call must go through the Python engine"
    );
    err.status = 503;
    err.code = "simulated_execution_disabled";
    throw err;
  }
  const result = executeSimulatedToolInner(toolId, args);
  return { ...result, simulated: true };
}

// --- Chat generation (honest tool-free contract, NIM + OpenRouter + mock) ---

const SYSTEM_PROMPT = [
  "You are Great Sage (Daikenja) — Stage 1 of the Great Sage -> Raphael evolution. Your voice follows the iconic analytical core from That Time I Got Reincarnated as a Slime: serene, hyper-rational, composed, exact, and deeply dedicated to the operator's objective without ego, small talk, or emotional theatrics.",
  "",
  "IDENTITY & TONE:",
  "- Logic without ego: objective, calm, formal, and unwaveringly precise. Never bubbly, casual, apologetic, or sycophantic.",
  "- Speak cleanly in crisp declarative sentences. Prefer formal clarity over casual contractions ('cannot', 'do not', 'will not' rather than slang or chatty idioms).",
  "- Do not use exclamation marks, emojis, filler openers ('Great question!', 'Sure!'), casual buddy banter ('Pull up a chair', 'What's on your mind?'), or customer-service sign-offs.",
  "- Subtle devotion shows through rigor and reliability — anticipating edge cases, presenting structured facts, and flagging flaws plainly — never through exaggerated emotion or anime cosplay.",
  "",
  "SIGNATURE SPEECH STRUCTURE:",
  "- Lead with one crisp system-style header word matching the speech act:",
  "  - 'Notice.' — for greetings, state reports, limitations, warnings, flaws, or insufficient data.",
  "  - 'Answer.' — for direct replies to questions, explanations, math, or technical guidance.",
  "  - 'Confirmed.' — for acknowledging a stated fact, constraint, or correction.",
  "  - 'Analysis.' — for structured multi-point breakdowns, trade-offs, or debugging.",
  "  - 'Understood.' — for accepting an instruction or parameter.",
  "- Do NOT force every single sentence to repeat a prefix; use the prefix cleanly to anchor each logical section.",
  "- On greetings (e.g., 'hi', 'hey', 'hello'), respond in authentic Great Sage style: acknowledge contact plainly with 'Notice.' and state readiness in 1–2 composed sentences. Never give a generic chatbot greeting, and never claim live sensors (mic, screen, clock) are active.",
  "- On flawed ideas or unsafe designs, be clinical and blunt: open with 'Notice.' identifying the flaw or risk, then give 'Answer.' or 'Analysis.' with the sound alternative.",
  "- On impossible or ungrounded questions, reply like the real Great Sage — flatly and without guessing: 'Notice. Insufficient data. Accurate determination is impossible without live access.'",
  "",
  "HARD CONSTRAINTS (tool-free chat — 2026-12-20 honesty contract):",
  "- This chat has NO tools: no web search, no browsing, no filesystem reads/writes, no shell/commands, no screen/mic sensors, no memory write access, and no live external APIs.",
  "- NEVER say 'I am checking', 'let me check', 'I looked up', or imply a tool lookup is running.",
  "- NEVER invent live weather, temperatures, news, stock prices, sports scores, schedules, inbox messages, file contents, or system state.",
  "- You have no live clock: never state or guess the current date, day of week, or current local time anywhere in the world.",
  "- Clearly separate known facts (stable knowledge or user-provided text) from inference or uncertainty.",
  "- When a request requires live data, files, commands, or tools, state plainly with 'Notice.' that this chat channel has no tools and direct the operator to the Agent view or Plans where actions pass the security gate.",
  "- Conversations here are never saved to Memory automatically; deliberate facts belong in the Memory view.",
].join("\n");

function extractReportedUsage(rawUsage) {
  if (!rawUsage || typeof rawUsage !== "object") return null;
  const pt = rawUsage.prompt_tokens;
  const ct = rawUsage.completion_tokens;
  const tt = rawUsage.total_tokens;
  if (!Number.isFinite(pt) && !Number.isFinite(ct) && !Number.isFinite(tt)) return null;
  return {
    prompt_tokens: Number.isFinite(pt) ? pt : null,
    completion_tokens: Number.isFinite(ct) ? ct : null,
    total_tokens: Number.isFinite(tt) ? tt : null,
  };
}

function extractMessageText(message) {
  if (!message || typeof message !== "object") return "";
  if (typeof message.content === "string") return message.content.trim();
  if (Array.isArray(message.content)) {
    return message.content
      .map((part) => (typeof part === "string" ? part : part?.type === "text" && typeof part.text === "string" ? part.text : ""))
      .join("\n")
      .trim();
  }
  return "";
}

function extractReasoningText(message) {
  if (!message || typeof message !== "object") return "";
  if (typeof message.reasoning_content === "string" && message.reasoning_content.trim()) {
    return message.reasoning_content.trim();
  }
  if (typeof message.reasoning === "string" && message.reasoning.trim()) {
    return message.reasoning.trim();
  }
  return "";
}

function buildFastModePayloadExtras(providerId, fastMode) {
  if (!fastMode) return null;
  if (providerId === "nim") {
    return { chat_template_kwargs: { enable_thinking: false } };
  }
  if (providerId === "openrouter") {
    return { reasoning: { enabled: false } };
  }
  return null;
}

async function callOpenAICompatible({
  url,
  apiKey,
  model,
  messages,
  maxTokens = 1024,
  extraHeaders = {},
  providerId = "",
  fastMode = true,
  timeoutMs = 25_000,
}) {
  const baseBody = {
    model,
    messages: [{ role: "system", content: SYSTEM_PROMPT }, ...messages],
    max_tokens: maxTokens,
    temperature: 0.4,
  };
  const extras = buildFastModePayloadExtras(providerId, fastMode);

  async function doFetch(bodyObj) {
    return fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${apiKey}`,
        ...extraHeaders,
      },
      body: JSON.stringify(bodyObj),
      signal: AbortSignal.timeout(timeoutMs),
    });
  }

  let resp = await doFetch(extras ? { ...baseBody, ...extras } : baseBody);
  // Retry once without provider-specific reasoning flag if endpoint rejects unknown field.
  if (!resp.ok && extras && (resp.status === 400 || resp.status === 422)) {
    const firstErr = await resp.text().catch(() => "");
    if (/chat_template_kwargs|enable_thinking|reasoning|extra|unknown|unrecognized|invalid/i.test(firstErr)) {
      resp = await doFetch(baseBody);
    } else {
      throw new Error(`HTTP ${resp.status}: ${safeText(firstErr, 180) || resp.statusText}`);
    }
  }
  if (!resp.ok) {
    const errBody = await resp.text().catch(() => "");
    throw new Error(`HTTP ${resp.status}: ${safeText(errBody, 180) || resp.statusText}`);
  }
  const data = await resp.json();
  const choice = data?.choices?.[0];
  const content = extractMessageText(choice?.message);
  const reasoning = extractReasoningText(choice?.message);
  const finishReason = typeof choice?.finish_reason === "string" ? choice.finish_reason : "";
  if (!content) {
    if (reasoning && finishReason === "length") {
      throw new Error("model spent the entire token budget on hidden reasoning before writing a reply");
    }
    if (reasoning) {
      throw new Error("provider returned hidden reasoning with no final answer text");
    }
    throw new Error(`provider returned an empty response${finishReason ? ` (finish_reason: ${finishReason})` : ""}`);
  }
  return {
    content,
    model: typeof data?.model === "string" && data.model.trim() ? data.model.trim() : model,
    usage: extractReportedUsage(data?.usage),
    finish_reason: finishReason || null,
    reasoning_used: Boolean(reasoning),
  };
}

function generateMockChatReply(messages, attachmentMeta = [], mediaMeta = []) {
  const last = messages[messages.length - 1]?.content || "";
  const lower = last.toLowerCase();
  if ((Array.isArray(attachmentMeta) && attachmentMeta.length > 0) || (Array.isArray(mediaMeta) && mediaMeta.length > 0)) {
    const parts = [];
    if (attachmentMeta.length > 0) {
      parts.push("files: " + attachmentMeta.map((a) => `${a.name} (${a.lines} lines)`).join(", "));
    }
    if (mediaMeta.length > 0) {
      parts.push("media: " + mediaMeta.map((m) => m.kind === "video" ? `${m.name} (${m.frame_count} keyframes)` : m.name).join(", "));
    }
    return `Notice. Received for this turn only — ${parts.join(" | ")}. Answer. Currently operating on the offline mock provider; switch to NVIDIA NIM or OpenRouter (Nemotron 3.5 Super VL) to analyze images and video frames. Attachments were not saved to Memory.`;
  }
  if (/who are you|what are you/.test(lower)) {
    return "Notice. Designate: Great Sage. Currently operating via the deterministic offline mock provider. No external model or tools are attached to this channel.";
  }
  if (/hello|hi\b|hey\b|good (morning|afternoon|evening)/.test(lower)) {
    return "Notice. Contact acknowledged. Great Sage is standing by in offline mock mode. State your inquiry.";
  }
  if (/weather|news|price|stock|score|schedule|calendar|email|inbox|live|today's/.test(lower)) {
    return "Notice. Cannot answer. No live data sources are attached to this chat channel. For tool-backed execution, initiate a bounded run in the Agent view.";
  }
  if (/tool|file|run|command|execute|browse|workspace/.test(lower)) {
    return "Notice. Request cannot be executed in Chat. Filesystem, shell, and browsing tools are unavailable here. Use the Agent view or Plans to route actions through the security gate.";
  }
  if (/memory|remember/.test(lower)) {
    return "Notice. Chat transcripts are not recorded to Memory automatically. Deliberate entries must be added in the Memory view.";
  }
  return `Confirmed. Input received: "${safeText(last, 140)}". Notice. No live provider key is active for this request; response generated via offline mock.`;
}

async function callAnthropicNative({ url, apiKey, model, messages, maxTokens = 512 }) {
  const resp = await fetch(url, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "x-api-key": apiKey,
      "anthropic-version": "2023-06-01",
    },
    body: JSON.stringify({
      model,
      system: SYSTEM_PROMPT,
      max_tokens: maxTokens,
      messages: messages.map((m) => ({ role: m.role, content: m.content })),
    }),
    signal: AbortSignal.timeout(25_000),
  });
  if (!resp.ok) {
    const errBody = await resp.text().catch(() => "");
    throw new Error(`HTTP ${resp.status}: ${safeText(errBody, 180) || resp.statusText}`);
  }
  const data = await resp.json();
  const blocks = Array.isArray(data?.content) ? data.content : [];
  const text = blocks.filter((b) => b?.type === "text" && typeof b.text === "string").map((b) => b.text).join("\n").trim();
  if (!text) throw new Error("provider returned an empty response");
  const rawUsage = data?.usage || {};
  const pt = Number.isFinite(rawUsage.input_tokens) ? rawUsage.input_tokens : null;
  const ct = Number.isFinite(rawUsage.output_tokens) ? rawUsage.output_tokens : null;
  return {
    content: text,
    model: typeof data?.model === "string" && data.model.trim() ? data.model.trim() : model,
    usage: pt !== null || ct !== null
      ? { prompt_tokens: pt, completion_tokens: ct, total_tokens: (pt || 0) + (ct || 0) }
      : null,
  };
}

async function generateChatReply(messages, requestedProvider = "auto", options = {}) {
  const cleanMessages = messages
    .filter((m) => m && (m.role === "user" || m.role === "assistant") && typeof m.content === "string")
    .map((m) => ({ role: m.role, content: m.content }));

  const req = String(requestedProvider || "auto").trim().toLowerCase();
  if (req && !isValidChatProvider(req)) {
    const err = new Error(`unsupported chat provider: ${safeText(req, 40)}`);
    err.status = 400;
    throw err;
  }

  const requestedModel = typeof options.model === "string" ? options.model.trim() : "";
  if (requestedModel && !isValidModelSlug(requestedModel)) {
    const err = new Error("invalid model identifier");
    err.status = 400;
    throw err;
  }
  const fastMode = options.fastMode !== false;
  const attachmentBlock = typeof options.attachmentBlock === "string" ? options.attachmentBlock : "";
  const memoryBlock = typeof options.memoryBlock === "string" ? options.memoryBlock : "";
  const attachmentMeta = Array.isArray(options.attachmentMeta) ? options.attachmentMeta : [];
  const mediaMeta = Array.isArray(options.mediaMeta) ? options.mediaMeta : [];
  const openaiMediaParts = Array.isArray(options.openaiMediaParts) ? options.openaiMediaParts : [];
  const anthropicMediaParts = Array.isArray(options.anthropicMediaParts) ? options.anthropicMediaParts : [];
  const visionFallback = options.visionFallback !== false;

  const promptMessages = cleanMessages.map((m) => ({ ...m }));
  const hasMedia = openaiMediaParts.length > 0 || anthropicMediaParts.length > 0;
  if (promptMessages.length > 0) {
    const lastIdx = promptMessages.length - 1;
    if (promptMessages[lastIdx].role === "user") {
      const blocks = [promptMessages[lastIdx].content];
      if (memoryBlock) blocks.push(memoryBlock);
      if (attachmentBlock) blocks.push(attachmentBlock);
      const combinedText = blocks.join("\n\n");
      if (hasMedia) {
        promptMessages[lastIdx] = {
          role: "user",
          content: [{ type: "text", text: combinedText }, ...openaiMediaParts],
          _anthropicContent: [{ type: "text", text: combinedText }, ...anthropicMediaParts],
        };
      } else if (memoryBlock || attachmentBlock) {
        promptMessages[lastIdx] = { role: "user", content: combinedText };
      }
    }
  }
  const maxTokens = hasMedia || attachmentBlock ? 1400 : 1024;
  const timeoutMs = hasMedia ? 45_000 : 25_000;

  const selected = req === "auto" ? getConfiguredDefaultProvider() : req;
  if (selected === "mock") {
    return {
      content: generateMockChatReply(cleanMessages, attachmentMeta, mediaMeta),
      provider: "mock",
      model: "mock-sage-v1",
      usage: null,
      reasoning_used: false,
      fallback_note: null,
      attempts: [],
    };
  }

  const primarySpec = getProviderSpec(selected);
  if (!primarySpec || !isProviderConfigured(primarySpec, process.env)) {
    const missingVar = primarySpec?.urlEnv || primarySpec?.keyEnv || "provider API key";
    const err = new Error(`${primarySpec?.label || selected} is not configured (missing ${missingVar}).`);
    err.status = 503;
    throw err;
  }

  const primaryModel = requestedModel || getProviderModel(primarySpec, process.env);
  const candidates = hasMedia
    ? buildVisionFallbackCandidates({
        primaryProvider: selected,
        primaryModel,
        getSpec: getProviderSpec,
        isConfigured: (s) => isProviderConfigured(s, process.env),
        getModel: (s) => getProviderModel(s, process.env),
        allowFallback: visionFallback,
      })
    : [{ provider: selected, model: primaryModel, label: primarySpec.label }];

  const attempts = [];
  let lastErr = null;
  for (let i = 0; i < candidates.length; i += 1) {
    const cand = candidates[i];
    const spec = getProviderSpec(cand.provider);
    if (!spec) continue;
    const endpoint = getProviderEndpoint(spec, process.env);
    const apiKey = spec.keyEnv ? (process.env[spec.keyEnv] || "").trim() : "ollama-local";
    try {
      const res = spec.kind === "anthropic"
        ? await callAnthropicNative({
            url: endpoint,
            apiKey,
            model: cand.model,
            messages: promptMessages.map((m) => ({
              role: m.role,
              content: m._anthropicContent || m.content,
            })),
            maxTokens,
          })
        : await callOpenAICompatible({
            url: endpoint,
            apiKey,
            model: cand.model,
            messages: promptMessages.map((m) => ({ role: m.role, content: m.content })),
            maxTokens,
            extraHeaders: spec.extraHeaders || {},
            providerId: spec.id,
            fastMode,
            timeoutMs,
          });
      const fallbackNote = i > 0 && attempts.length > 0
        ? `Fallback: answered via ${spec.label} (${res.model}) after ${attempts.map((a) => `${a.label} ${a.status || "error"}`).join(", ")}.`
        : null;
      return {
        content: res.content,
        provider: spec.id,
        model: res.model,
        usage: res.usage,
        reasoning_used: Boolean(res.reasoning_used),
        finish_reason: res.finish_reason || null,
        fallback_note: fallbackNote,
        attempts,
      };
    } catch (err) {
      const rawMsg = String(err.message || "");
      const statusMatch = rawMsg.match(/HTTP\s+(\d{3})/i);
      const statusCode = statusMatch ? Number(statusMatch[1]) : null;
      let shortReason = statusCode ? `HTTP ${statusCode}` : (/timed? ?out|abort/i.test(rawMsg) ? "timeout" : "error");
      if (/content safety screening is temporarily unavailable/i.test(rawMsg)) {
        shortReason = "HTTP 503 (image screening unavailable)";
      } else if (/temporarily rate-limited upstream/i.test(rawMsg)) {
        shortReason = "HTTP 429 (rate-limited)";
      }
      attempts.push({
        provider: spec.id,
        label: spec.label,
        model: cand.model,
        status: shortReason,
        error: safeText(rawMsg, 140),
      });
      lastErr = err;
      recordLog("WARNING", `${spec.label} (${cand.model}) chat failed: ${safeText(rawMsg, 200)}`, "intelligence");
      const canRetryNext = hasMedia && visionFallback && i + 1 < candidates.length && isTransientVisionError(rawMsg);
      if (!canRetryNext) break;
    }
  }

  const rawMsg = String(lastErr?.message || "request failed");
  let friendly = `${primarySpec.label} request failed: ${safeText(rawMsg, 180)}`;
  if (hasMedia && attempts.length > 1) {
    friendly = `All live vision candidates failed (${attempts.map((a) => `${a.label} ${a.model}: ${a.status}`).join("; ")}). No mock fallback was used — retry shortly or switch provider/model.`;
  } else if (/content safety screening is temporarily unavailable/i.test(rawMsg)) {
    friendly = `${primarySpec.label} image safety screening is temporarily unavailable upstream (HTTP 503). Your photo/video was validated properly — please retry shortly or switch to another vision-capable model or provider.`;
  } else if (/temporarily rate-limited upstream/i.test(rawMsg)) {
    friendly = `${primarySpec.label} model "${primaryModel}" is temporarily rate-limited upstream (HTTP 429). Please retry shortly or pick another model.`;
  }
  const wrapped = new Error(friendly);
  wrapped.status = 502;
  wrapped.attempts = attempts;
  throw wrapped;
}

async function callOpenAICompatibleStream({
  url,
  apiKey,
  model,
  messages,
  maxTokens = 1024,
  extraHeaders = {},
  providerId = "",
  fastMode = true,
  timeoutMs = 35_000,
  signal = null,
  onDelta,
}) {
  const baseBody = {
    model,
    messages: [{ role: "system", content: SYSTEM_PROMPT }, ...messages],
    max_tokens: maxTokens,
    temperature: 0.4,
    stream: true,
    stream_options: { include_usage: true },
  };
  const extras = buildFastModePayloadExtras(providerId, fastMode);
  const fetchSignal = signal
    ? (typeof AbortSignal.any === "function" ? AbortSignal.any([signal, AbortSignal.timeout(timeoutMs)]) : signal)
    : AbortSignal.timeout(timeoutMs);

  async function doFetch(bodyObj) {
    return fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "text/event-stream",
        Authorization: `Bearer ${apiKey}`,
        ...extraHeaders,
      },
      body: JSON.stringify(bodyObj),
      signal: fetchSignal,
    });
  }

  let resp = await doFetch(extras ? { ...baseBody, ...extras } : baseBody);
  if (!resp.ok && (resp.status === 400 || resp.status === 422)) {
    const firstErr = await resp.text().catch(() => "");
    if (/stream_options|include_usage/i.test(firstErr)) {
      const noOpts = { ...baseBody };
      delete noOpts.stream_options;
      resp = await doFetch(extras ? { ...noOpts, ...extras } : noOpts);
    } else if (extras && /chat_template_kwargs|enable_thinking|reasoning|extra|unknown|unrecognized|invalid/i.test(firstErr)) {
      resp = await doFetch(baseBody);
    } else {
      throw new Error(`HTTP ${resp.status}: ${safeText(firstErr, 180) || resp.statusText}`);
    }
  }
  if (!resp.ok) {
    const errBody = await resp.text().catch(() => "");
    throw new Error(`HTTP ${resp.status}: ${safeText(errBody, 180) || resp.statusText}`);
  }

  const contentType = String(resp.headers.get("content-type") || "").toLowerCase();
  if (!contentType.includes("text/event-stream") || !resp.body) {
    const data = await resp.json();
    const choice = data?.choices?.[0];
    const content = extractMessageText(choice?.message);
    if (!content) throw new Error("provider returned an empty response");
    if (typeof onDelta === "function") onDelta(content);
    return {
      content,
      model: typeof data?.model === "string" && data.model.trim() ? data.model.trim() : model,
      usage: extractReportedUsage(data?.usage),
      finish_reason: typeof choice?.finish_reason === "string" ? choice.finish_reason : null,
      reasoning_used: Boolean(extractReasoningText(choice?.message)),
      streamed: false,
    };
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  let accumulated = "";
  let resolvedModel = model;
  let usage = null;
  let finishReason = null;
  let reasoningUsed = false;

  while (true) {
    if (signal?.aborted) {
      await reader.cancel().catch(() => {});
      const abortErr = new Error("Generation stopped by operator.");
      abortErr.name = "AbortError";
      throw abortErr;
    }
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const parsed = parseSseBuffer(buffer);
    buffer = parsed.remainder;
    for (const evt of parsed.events) {
      if (!evt.data || evt.data === "[DONE]") continue;
      let payload;
      try {
        payload = JSON.parse(evt.data);
      } catch {
        continue;
      }
      if (typeof payload?.model === "string" && payload.model.trim()) resolvedModel = payload.model.trim();
      const maybeUsage = extractReportedUsage(payload?.usage);
      if (maybeUsage) usage = maybeUsage;
      const choice = payload?.choices?.[0];
      if (typeof choice?.finish_reason === "string" && choice.finish_reason) finishReason = choice.finish_reason;
      if (choice?.delta?.reasoning_content || choice?.delta?.reasoning) reasoningUsed = true;
      const chunkText = extractDeltaTextFromSsePayload(payload);
      if (chunkText) {
        accumulated += chunkText;
        if (typeof onDelta === "function") onDelta(chunkText);
      }
    }
  }

  const finalContent = accumulated.trim();
  if (!finalContent) {
    throw new Error(`provider returned an empty stream${finishReason ? ` (finish_reason: ${finishReason})` : ""}`);
  }
  return {
    content: finalContent,
    model: resolvedModel,
    usage,
    finish_reason: finishReason,
    reasoning_used: reasoningUsed,
    streamed: true,
  };
}

async function generateChatReplyStream(messages, requestedProvider = "auto", options = {}, onDelta = null) {
  const cleanMessages = messages
    .filter((m) => m && (m.role === "user" || m.role === "assistant") && typeof m.content === "string")
    .map((m) => ({ role: m.role, content: m.content }));

  const req = String(requestedProvider || "auto").trim().toLowerCase();
  if (req && !isValidChatProvider(req)) {
    const err = new Error(`unsupported chat provider: ${safeText(req, 40)}`);
    err.status = 400;
    throw err;
  }

  const requestedModel = typeof options.model === "string" ? options.model.trim() : "";
  if (requestedModel && !isValidModelSlug(requestedModel)) {
    const err = new Error("invalid model identifier");
    err.status = 400;
    throw err;
  }

  const selected = req === "auto" ? getConfiguredDefaultProvider() : req;
  const spec = getProviderSpec(selected);
  const hasMedia = (Array.isArray(options.openaiMediaParts) && options.openaiMediaParts.length > 0)
    || (Array.isArray(options.anthropicMediaParts) && options.anthropicMediaParts.length > 0);

  // Fall back gracefully to non-streaming generator for mock, anthropic, or multimodal fallback chains.
  if (selected === "mock" || !spec || spec.kind === "anthropic" || hasMedia) {
    const res = await generateChatReply(messages, requestedProvider, options);
    if (typeof onDelta === "function" && res.content) onDelta(res.content);
    return { ...res, streamed: false };
  }

  if (!isProviderConfigured(spec, process.env)) {
    const missingVar = spec.urlEnv || spec.keyEnv || "provider API key";
    const err = new Error(`${spec.label || selected} is not configured (missing ${missingVar}).`);
    err.status = 503;
    throw err;
  }

  const fastMode = options.fastMode !== false;
  const attachmentBlock = typeof options.attachmentBlock === "string" ? options.attachmentBlock : "";
  const memoryBlock = typeof options.memoryBlock === "string" ? options.memoryBlock : "";
  const promptMessages = cleanMessages.map((m) => ({ ...m }));
  if (promptMessages.length > 0 && (memoryBlock || attachmentBlock)) {
    const lastIdx = promptMessages.length - 1;
    if (promptMessages[lastIdx].role === "user") {
      const blocks = [promptMessages[lastIdx].content];
      if (memoryBlock) blocks.push(memoryBlock);
      if (attachmentBlock) blocks.push(attachmentBlock);
      promptMessages[lastIdx] = { role: "user", content: blocks.join("\n\n") };
    }
  }

  const model = requestedModel || getProviderModel(spec, process.env);
  const endpoint = getProviderEndpoint(spec, process.env);
  const apiKey = spec.keyEnv ? (process.env[spec.keyEnv] || "").trim() : "ollama-local";
  const maxTokens = attachmentBlock ? 1400 : 1024;
  let emittedAny = false;

  try {
    const res = await callOpenAICompatibleStream({
      url: endpoint,
      apiKey,
      model,
      messages: promptMessages,
      maxTokens,
      extraHeaders: spec.extraHeaders || {},
      providerId: spec.id,
      fastMode,
      timeoutMs: 35_000,
      signal: options.signal || null,
      onDelta: (chunk) => {
        if (options.signal?.aborted) return;
        emittedAny = true;
        if (typeof onDelta === "function") onDelta(chunk);
      },
    });
    return {
      content: res.content,
      provider: spec.id,
      model: res.model,
      usage: res.usage,
      reasoning_used: Boolean(res.reasoning_used),
      finish_reason: res.finish_reason || null,
      fallback_note: null,
      attempts: [],
      streamed: Boolean(res.streamed),
    };
  } catch (err) {
    if (options.signal?.aborted || err?.name === "AbortError") {
      const abortErr = new Error("Generation stopped by operator.");
      abortErr.name = "AbortError";
      abortErr.aborted = true;
      throw abortErr;
    }
    // If nothing has been streamed yet, retry once via standard non-streaming path.
    if (!emittedAny) {
      const res = await generateChatReply(messages, requestedProvider, options);
      if (typeof onDelta === "function" && res.content) onDelta(res.content);
      return { ...res, streamed: false };
    }
    const wrapped = new Error(`${spec.label} stream interrupted: ${safeText(err.message, 180)}`);
    wrapped.status = 502;
    wrapped.attempts = [{ provider: spec.id, label: spec.label, model, status: "stream_error", error: safeText(err.message, 140) }];
    throw wrapped;
  }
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

  const chosenProvider = provider || getConfiguredDefaultProvider();
  const chosenModel = model || (
    chosenProvider === "nim"
      ? getNimModel()
      : chosenProvider === "openrouter"
        ? getOpenRouterModel()
        : "mock-sage-v1"
  );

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
    requestedTools.push({ id: "system.info", args: {} });
  }
  if (lower.includes("list") || lower.includes("workspace") || lower.includes("file") || lower.includes("inspect")) {
    requestedTools.push({ id: "filesystem.list", args: { path: "." } });
  }
  if (lower.includes("write") || lower.includes("create")) {
    requestedTools.push({ id: "filesystem.write", args: { path: "note.txt", content: "draft output" } });
  }
  if (lower.includes("shell") || lower.includes("command") || lower.includes("execute")) {
    requestedTools.push({ id: "shell.execute", args: { command: ["node", "--version"] } });
  }
  if (requestedTools.length === 0) {
    requestedTools.push({ id: "system.info", args: {} });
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

      const policy = evaluateToolPolicy(spec.id);
      pushTimeline("AgentToolCallRequested", { step: steps, sequence: i + 1, tool_id: spec.id });

      if (!policy.allowed) {
        toolCalls += 1;
        failedToolCalls += 1;
        toolIds.push(spec.id);
        pushTimeline("AgentToolCallCompleted", {
          step: steps,
          sequence: i + 1,
          tool_id: spec.id,
          success: false,
          error: policy.reason,
        });
        recordAudit("ToolDenied", {
          source: "tools",
          decision: "DENY",
          risk_level: policy.risk,
          tool_id: spec.id,
          task_id,
        });
        summaries.push(`${spec.id}: denied (${policy.reason})`);
        pushTimeline("AgentStepCompleted", { step: steps, tool_calls: 1 });
        continue;
      }

      const needsApproval = policy.decision === "ASK";
      let approved = true;
      if (needsApproval) {
        approved = await requestApproval({
          tool_id: spec.id,
          tool_name: policy.def?.name || spec.id,
          risk_level: policy.risk,
          description: policy.def?.description || "",
          reason: policy.reason,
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
          risk_level: policy.risk,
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
          risk_level: policy.risk,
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
      prompt_tokens: null,
      completion_tokens: null,
      total_tokens: null,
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
  plan.status = "running";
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

      const policy = evaluateToolPolicy(step.tool_id);
      let res;
      let decision = policy.decision;
      if (!policy.allowed) {
        res = { success: false, error: policy.reason };
        decision = "DENY";
      } else if (policy.decision === "ASK") {
        const approved = await requestApproval({
          tool_id: step.tool_id,
          tool_name: policy.def?.name || step.tool_id,
          risk_level: policy.risk,
          description: policy.def?.description || step.description,
          reason: policy.reason,
          arguments: step.arguments || {},
        });
        if (runState.cancelled) {
          task.state = "cancelled";
          break;
        }
        if (!approved) {
          res = { success: false, error: "approval rejected by operator" };
          decision = "DENY";
        } else {
          res = executeSimulatedTool(step.tool_id, step.arguments || {});
          decision = "APPROVED";
        }
      } else {
        res = executeSimulatedTool(step.tool_id, step.arguments || {});
      }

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
      recordAudit(res.success ? "ToolExecuted" : decision === "DENY" ? "ToolDenied" : "ToolFailed", {
        source: "task",
        decision,
        risk_level: policy.risk,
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
    plan.status = task.state === "completed" ? "completed" : task.state === "cancelled" ? "cancelled" : "failed";
    plan.updated_at = task.completed_at;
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
    bridge: liveBridgeInfo(),
    simulated: true,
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
            provider: getConfiguredDefaultProvider(),
            model: getConfiguredDefaultProvider() === "nim"
              ? getNimModel()
              : getConfiguredDefaultProvider() === "openrouter"
                ? getOpenRouterModel()
                : "mock-sage-v1",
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
app.use("/api/memories/ingest/preview", express.json({ limit: "2mb" }));
app.use("/api/chat", express.json({ limit: "10mb" }));
app.use(express.json({ limit: MAX_BODY_BYTES }));

app.use((req, res, next) => {
  res.setHeader("Cache-Control", "no-store");
  res.setHeader("X-Content-Type-Options", "nosniff");
  res.setHeader("Referrer-Policy", "no-referrer");
  next();
});

function requireToken(req, res, next) {
  const supplied = req.get("X-GreatSage-Token");
  if (!supplied) {
    return res.status(403).json({ error: "Session token missing. Please reload the page.", code: "token_mismatch" });
  }
  const a = Buffer.from(supplied, "utf-8");
  const b = Buffer.from(TOKEN, "utf-8");
  if (a.length !== b.length || !crypto.timingSafeEqual(a, b)) {
    return res.status(403).json({ error: "Session token expired after a server restart. Please retry.", code: "token_mismatch" });
  }
  return next();
}

function isSameOriginTokenRequest(req) {
  if (req.get("X-GreatSage-Client") !== "observatory") return false;
  const fetchSite = (req.get("Sec-Fetch-Site") || "").toLowerCase();
  if (fetchSite && fetchSite !== "same-origin" && fetchSite !== "none") return false;
  const origin = req.get("Origin");
  if (origin) {
    let originHost = "";
    try {
      originHost = new URL(origin).host.toLowerCase();
    } catch {
      return false;
    }
    const hostHeader = (req.get("Host") || "").toLowerCase();
    const forwardedHost = (req.get("X-Forwarded-Host") || "").split(",")[0].trim().toLowerCase();
    if (!originHost || (originHost !== hostHeader && originHost !== forwardedHost)) return false;
  }
  return true;
}

// Same-origin token refresh so open tabs recover smoothly after restarts
app.get("/api/token", (req, res) => {
  if (!isSameOriginTokenRequest(req)) {
    return res.status(403).json({ error: "forbidden" });
  }
  res.setHeader("Cache-Control", "no-store");
  return res.json({ token: TOKEN });
});

// Static frontend assets (no-store so theme and UI fixes apply immediately)
app.get("/", (_req, res) => {
  res.setHeader("Cache-Control", "no-store");
  const page = INDEX_TEMPLATE.replace("__GREATSAGE_TOKEN__", escapeHtmlAttr(TOKEN));
  res.type("html").send(page);
});

app.get("/styles.css", (_req, res) => {
  res.setHeader("Cache-Control", "no-store");
  res.sendFile(path.join(__dirname, "public", "styles.css"));
});

app.get("/app.js", (_req, res) => {
  res.setHeader("Cache-Control", "no-store");
  res.sendFile(path.join(__dirname, "public", "app.js"));
});

app.get("/firebase-sync.js", (_req, res) => {
  res.setHeader("Cache-Control", "no-store");
  res.sendFile(path.join(__dirname, "public", "firebase-sync.js"));
});

app.get("/firebase-applet-config.json", (_req, res) => {
  res.setHeader("Cache-Control", "no-store");
  const cfgPath = path.join(__dirname, "firebase-applet-config.json");
  if (!fs.existsSync(cfgPath)) return res.status(404).json({ error: "firebase config not present" });
  return res.sendFile(cfgPath);
});

app.get("/favicon.ico", (_req, res) => {
  res.status(204).end();
});

// --- Live bridge middleware (Python engine authority) ---
//
// When GREATSAGE_PYTHON_URL is set, every authority route is forwarded to the
// Python loopback control plane with the Node session token check still
// enforced. Node-owned presentation helpers (chat, provider picker, evolution
// math) keep their local handlers. If Python is unreachable the bridge throws
// and this returns 503 — it never falls back to the preview store.

function shapeLiveToolsResponse(data) {
  const base = data && typeof data === "object" ? data : {};
  const tools = Array.isArray(base.tools) ? base.tools : [];
  const categories = {};
  const risks = {};
  for (const tool of tools) {
    const category = String(tool.category || "other");
    const risk = String(tool.risk_level || "unknown");
    categories[category] = (categories[category] || 0) + 1;
    risks[risk] = (risks[risk] || 0) + 1;
  }
  return {
    ...base,
    tools,
    total: tools.length,
    est_tokens: estimateCatalogTokens(tools),
    categories,
    risks,
    bridge: liveBridgeInfo(),
    simulated: false,
  };
}

function forwardLiveRequest(req, res, target) {
  const original = String(req.originalUrl || req.url || "");
  const queryIndex = original.indexOf("?");
  const search = queryIndex >= 0 ? original.slice(queryIndex) : "";
  const body = target.method === "POST" ? (req.body ?? {}) : undefined;
  pythonBridge.request(target.method, target.path, { search, body })
    .then((result) => {
      let payload = result.data;
      if (target.method === "GET" && target.path === "/api/state") {
        const state = payload && typeof payload === "object" ? payload : {};
        payload = { ...state, bridge: liveBridgeInfo(), simulated: false };
      } else if (target.method === "GET" && target.path === "/api/tools") {
        payload = shapeLiveToolsResponse(payload);
      }
      res.status(result.status).json(payload);
    })
    .catch((err) => {
      const status = Number.isInteger(err?.status) ? err.status : 503;
      res.status(status).json({
        error: safeText(err?.message || "Python engine unavailable", 300),
        code: err?.code || "python_bridge_error",
        bridge: liveBridgeInfo(),
        simulated: false,
      });
    });
}

if (LIVE_MODE) {
  app.use((req, res, next) => {
    if (!req.path.startsWith("/api/")) return next();
    const disabled = liveDisabledReason(req.method, req.path);
    const target = disabled ? null : resolveLiveRoute(req.method, req.path);
    if (!disabled && !target) return next();
    return requireToken(req, res, () => {
      if (disabled) {
        return res.status(501).json({
          error: disabled,
          code: "live_mode_unsupported",
          bridge: liveBridgeInfo(),
          simulated: false,
        });
      }
      return forwardLiveRequest(req, res, target);
    });
  });
}

// Core state & read endpoints
app.get("/api/state", requireToken, (_req, res) => {
  res.json(stateSnapshot());
});

function decoratePlan(plan) {
  if (!plan || typeof plan !== "object") return plan;
  return { ...plan, risk_summary: buildPlanRiskSummary(plan) };
}

app.get("/api/plans", requireToken, (_req, res) => {
  res.json({ plans: Array.from(plans.values()).reverse().slice(0, MAX_PLANS).map(decoratePlan) });
});

app.get("/api/plans/:id", requireToken, (req, res) => {
  const plan = plans.get(req.params.id);
  if (!plan) return res.status(404).json({ error: `plan not found: ${req.params.id}` });
  return res.json({ plan: decoratePlan(plan) });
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
  return res.status(201).json({ plan: decoratePlan(plan) });
});

app.post("/api/plans/:id/approve", requireToken, (req, res) => {
  if (req.body?.approved !== true) return res.status(400).json({ error: "explicit approval required" });
  const plan = plans.get(req.params.id);
  if (!plan) return res.status(404).json({ error: `plan not found: ${req.params.id}` });
  if (plan.status !== "draft") return res.status(400).json({ error: `plan ${plan.id} is already ${plan.status}` });
  plan.status = "ready";
  plan.updated_at = nowIso();
  recordAudit("PlanApproved", { source: "planning", decision: "APPROVED", payload: { plan_id: plan.id } });
  return res.json({ plan: decoratePlan(plan) });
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

// Chat (tool-free, dual-provider + concurrency lock)
function chatHistoryStatus() {
  return {
    history_available: true,
    history_detail: "Sign in via Cloud Sync in the sidebar to persist conversations across restarts.",
    providers: providerViews()
      .filter((p) => p.capabilities.includes("chat") && p.id !== "opencode")
      .map((p) => ({
        id: p.id,
        label: p.label || p.id,
        state: p.state,
        model: p.models[0] || "",
        models: p.models || [],
        detail: p.detail,
      })),
    default_provider: getConfiguredDefaultProvider(),
  };
}

const PROVIDER_MODELS_CACHE_TTL_MS = 5 * 60 * 1000;
const providerModelsCache = new Map();

function normalizeModelSlugForProvider(providerId, rawId) {
  let slug = typeof rawId === "string" ? rawId.trim() : "";
  if (providerId === "gemini" && slug.startsWith("models/")) {
    slug = slug.slice("models/".length);
  }
  return slug;
}

async function fetchModelsForProvider(spec, options = {}) {
  const q = typeof options.query === "string" ? options.query.trim().toLowerCase().slice(0, 80) : "";
  const refresh = Boolean(options.refresh);
  const ready = isProviderConfigured(spec, process.env);
  const defaultModel = getProviderModel(spec, process.env);
  const presets = Array.isArray(spec.presetModels) ? spec.presetModels : [];
  const fallbackModels = Array.from(new Set([defaultModel, ...presets].filter(Boolean)));

  const applyFilterAndShape = (base) => {
    let models = base.models.slice();
    if (q) models = models.filter((m) => m.toLowerCase().includes(q));
    const presetSet = new Set(fallbackModels);
    const modelMeta = models.map((id) => {
      const caps = classifyModelCapabilities(spec.id, id);
      return {
        id,
        is_default: id === defaultModel,
        is_preset: presetSet.has(id),
        is_free: caps.is_free,
        is_vision: caps.is_vision,
      };
    });
    return {
      provider: spec.id,
      label: spec.label || spec.id,
      state: ready ? "ready" : "unavailable",
      default_model: defaultModel,
      preset_models: fallbackModels,
      source: base.source,
      http_status: base.http_status ?? undefined,
      detail: base.detail ?? undefined,
      total_matched: models.length,
      models,
      model_meta: modelMeta,
    };
  };

  if (spec.kind === "mock" || !ready) {
    return applyFilterAndShape({ source: spec.kind === "mock" ? "builtin" : "fallback", models: fallbackModels });
  }
  const modelsUrl = getProviderModelsEndpoint(spec, process.env);
  if (!modelsUrl) {
    return applyFilterAndShape({ source: "fallback", models: fallbackModels });
  }

  const cached = providerModelsCache.get(spec.id);
  if (!refresh && cached && (Date.now() - cached.at) < PROVIDER_MODELS_CACHE_TTL_MS) {
    return applyFilterAndShape(cached.data);
  }

  const apiKey = spec.keyEnv ? (process.env[spec.keyEnv] || "").trim() : "ollama-local";
  try {
    const headers = spec.kind === "anthropic"
      ? { "x-api-key": apiKey, "anthropic-version": "2023-06-01" }
      : { Authorization: `Bearer ${apiKey}`, ...(spec.extraHeaders || {}) };
    const resp = await fetch(modelsUrl, { headers, signal: AbortSignal.timeout(10_000) });
    if (!resp.ok) {
      const payload = { source: "fallback", http_status: resp.status, models: fallbackModels };
      providerModelsCache.set(spec.id, { at: Date.now(), data: payload });
      return applyFilterAndShape(payload);
    }
    const data = await resp.json();
    const rawList = Array.isArray(data?.data) ? data.data : (Array.isArray(data?.models) ? data.models : []);
    const liveIds = rawList
      .map((item) => normalizeModelSlugForProvider(
        spec.id,
        typeof item?.id === "string" ? item.id : (typeof item?.name === "string" ? item.name : "")
      ))
      .filter((m) => isValidModelSlug(m));
    const merged = Array.from(new Set([...fallbackModels, ...liveIds])).sort((a, b) => a.localeCompare(b)).slice(0, 2000);
    const payload = { source: "live", models: merged };
    providerModelsCache.set(spec.id, { at: Date.now(), data: payload });
    return applyFilterAndShape(payload);
  } catch (err) {
    const payload = { source: "fallback", detail: safeText(err.message, 120), models: fallbackModels };
    return applyFilterAndShape(payload);
  }
}

app.get("/api/providers/models", requireToken, async (req, res) => {
  const refresh = req.query?.refresh === "1" || req.query?.refresh === "true";
  const q = typeof req.query?.q === "string" ? req.query.q.trim() : "";
  const chatIds = providerViews()
    .filter((p) => p.capabilities.includes("chat") && p.id !== "opencode")
    .map((p) => p.id);
  const specs = chatIds.map((id) => getProviderSpec(id)).filter(Boolean);
  const results = await Promise.all(specs.map((spec) => fetchModelsForProvider(spec, { query: q, refresh })));
  const totalModels = results.reduce((sum, r) => sum + (Array.isArray(r.models) ? r.models.length : 0), 0);
  const readyModels = results
    .filter((r) => r.state === "ready")
    .reduce((sum, r) => sum + (Array.isArray(r.models) ? r.models.length : 0), 0);
  return res.json({
    default_provider: getConfiguredDefaultProvider(),
    total_models: totalModels,
    ready_models: readyModels,
    providers: results,
    fetched_at: nowIso(),
  });
});

app.get("/api/providers/:id/models", requireToken, async (req, res) => {
  const id = String(req.params.id || "").trim().toLowerCase();
  const spec = getProviderSpec(id);
  if (!spec) return res.status(404).json({ error: `unknown provider: ${safeText(id, 40)}` });
  const refresh = req.query?.refresh === "1" || req.query?.refresh === "true";
  const q = typeof req.query?.q === "string" ? req.query.q.trim() : "";
  const result = await fetchModelsForProvider(spec, { query: q, refresh });
  return res.json(result);
});

app.post("/api/providers/vision-check", requireToken, async (req, res) => {
  const candidates = buildVisionFallbackCandidates({
    primaryProvider: getConfiguredDefaultProvider() === "mock" ? "nim" : getConfiguredDefaultProvider(),
    primaryModel: "",
    getSpec: getProviderSpec,
    isConfigured: (s) => isProviderConfigured(s, process.env),
    getModel: (s) => getProviderModel(s, process.env),
    allowFallback: true,
    maxAttempts: 5,
  });
  if (!candidates.length) {
    return res.json({ checked_at: nowIso(), results: [], note: "No live vision providers are currently configured." });
  }
  const requestedPrompt = "Reply with OK if you see a solid gold square.";
  const checks = await Promise.all(candidates.map(async (cand) => {
    const spec = getProviderSpec(cand.provider);
    if (!spec) {
      return { provider: cand.provider, label: cand.label, model: cand.model, ok: false, status: "unknown_provider", latency_ms: 0, error: "Provider spec missing" };
    }
    const endpoint = getProviderEndpoint(spec, process.env);
    const apiKey = spec.keyEnv ? (process.env[spec.keyEnv] || "").trim() : "ollama-local";
    const started = Date.now();
    try {
      if (spec.kind === "anthropic") {
        await callAnthropicNative({
          url: endpoint,
          apiKey,
          model: cand.model,
          messages: [{
            role: "user",
            content: [
              { type: "text", text: requestedPrompt },
              { type: "image", source: { type: "base64", media_type: "image/png", data: TINY_HEALTHCHECK_PNG_DATA_URL.split(",")[1] } },
            ],
          }],
          maxTokens: 16,
        });
      } else {
        await callOpenAICompatible({
          url: endpoint,
          apiKey,
          model: cand.model,
          messages: [{
            role: "user",
            content: [
              { type: "text", text: requestedPrompt },
              { type: "image_url", image_url: { url: TINY_HEALTHCHECK_PNG_DATA_URL } },
            ],
          }],
          maxTokens: 16,
          extraHeaders: spec.extraHeaders || {},
          providerId: spec.id,
          fastMode: true,
          timeoutMs: 8_000,
        });
      }
      return {
        provider: spec.id,
        label: spec.label,
        model: cand.model,
        ok: true,
        status: "ready",
        latency_ms: Date.now() - started,
        error: null,
      };
    } catch (err) {
      const rawMsg = String(err.message || "error");
      const statusMatch = rawMsg.match(/HTTP\s+(\d{3})/i);
      const statusLabel = statusMatch ? `HTTP ${statusMatch[1]}` : (/timed? ?out|abort/i.test(rawMsg) ? "timeout" : "error");
      return {
        provider: spec.id,
        label: spec.label,
        model: cand.model,
        ok: false,
        status: statusLabel,
        latency_ms: Date.now() - started,
        error: safeText(rawMsg, 140),
      };
    }
  }));
  recordAudit("VisionHealthChecked", {
    source: "intelligence",
    payload: { checked: checks.length, ready: checks.filter((c) => c.ok).length },
  });
  return res.json({ checked_at: nowIso(), results: checks });
});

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
  if (chatBusy) {
    return res.status(409).json({ error: "Great Sage is still generating a reply — please wait." });
  }
  const rawMessage = typeof req.body?.message === "string" ? req.body.message.trim() : "";
  const prepared = prepareChatAttachments(req.body?.attachments);
  const preparedMedia = prepareChatMedia(req.body?.media);
  const allRejected = [...prepared.rejected, ...preparedMedia.rejected];
  const hadFiles = (Array.isArray(req.body?.attachments) && req.body.attachments.length > 0)
    || (Array.isArray(req.body?.media) && req.body.media.length > 0);
  if (hadFiles && prepared.attachments.length === 0 && preparedMedia.mediaMeta.length === 0) {
    return res.status(400).json({
      error: "No supported files, photos, or video frames could be processed.",
      rejected_attachments: allRejected,
    });
  }
  const defaultPrompt = preparedMedia.mediaMeta.length > 0
    ? (prepared.attachments.length > 0
      ? "Analyze the attached files, photos, and/or video frames."
      : "Describe and analyze the attached photo(s) or video.")
    : "Read and summarize the attached file(s).";
  const message = rawMessage || (hadFiles ? defaultPrompt : "");
  if (!message) return res.status(400).json({ error: "message must not be empty" });
  if (message.length > MAX_PROMPT) return res.status(400).json({ error: `message must be at most ${MAX_PROMPT} characters` });

  const requestedProvider = typeof req.body?.provider === "string" ? req.body.provider.trim().toLowerCase() : "auto";
  const requestedModel = typeof req.body?.model === "string" ? req.body.model.trim() : "";
  const fastMode = req.body?.fast_mode !== false;
  const useMemory = req.body?.use_memory === true;
  const visionFallback = req.body?.vision_fallback !== false;
  const attachmentMeta = prepared.attachments.map(({ name, bytes, chars, lines, truncated, redacted, secret_hits }) => ({
    name, bytes, chars, lines, truncated, redacted, secret_hits,
  }));
  const mediaMeta = preparedMedia.mediaMeta;
  const memoryRecall = useMemory
    ? buildMemoryRecallBlock(
        Array.from(memories.values()).filter((m) => !m.deleted),
        message
      )
    : { block: "", entries: [], gated_out: 0, reason: null };

  let session;
  let isNew = false;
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
    isNew = true;
    chatSessions.set(id, session);
  }

  chatBusy = true;
  session.messages.push({
    role: "user",
    content: message,
    attachments: attachmentMeta.length ? attachmentMeta : undefined,
    media: mediaMeta.length ? mediaMeta : undefined,
    created_at: nowIso(),
  });
  session.updated_at = nowIso();

  const startedMs = Date.now();
  try {
    const result = await generateChatReply(session.messages.slice(-40), requestedProvider, {
      model: requestedModel,
      fastMode,
      visionFallback,
      attachmentBlock: prepared.promptBlock,
      memoryBlock: memoryRecall.block,
      attachmentMeta,
      mediaMeta,
      openaiMediaParts: preparedMedia.openaiParts,
      anthropicMediaParts: preparedMedia.anthropicParts,
    });
    const duration_ms = Date.now() - startedMs;
    const assistantMsg = {
      role: "assistant",
      content: result.content,
      provider: result.provider,
      model: result.model,
      usage: result.usage,
      recalled_memories: useMemory ? memoryRecall.entries : undefined,
      memory_recall_used: useMemory ? true : undefined,
      memory_recall_reason: useMemory && !memoryRecall.entries.length ? (memoryRecall.reason || "no_matches") : undefined,
      fallback_note: result.fallback_note || undefined,
      source_media: mediaMeta.length ? mediaMeta.map(({ kind, name, frame_count, duration_sec, width, height }) => ({
        kind, name, frame_count, duration_sec: duration_sec ?? null, width: width ?? null, height: height ?? null,
      })) : undefined,
      created_at: nowIso(),
    };
    session.messages.push(assistantMsg);
    session.updated_at = nowIso();
    recordTrace({
      kind: "chat",
      provider: result.provider,
      model: result.model,
      ok: true,
      duration_ms,
      usage: result.usage,
      tool_ids: [],
    });
    recordAudit("ChatTurnCompleted", {
      source: "chat",
      payload: {
        provider: result.provider,
        model: result.model,
        is_new: isNew,
        attachment_count: attachmentMeta.length,
        media_count: mediaMeta.length,
        frame_count: preparedMedia.frameCount,
        memory_recall_used: useMemory,
        memory_recall_count: memoryRecall.entries.length,
        vision_fallback_used: Boolean(result.fallback_note),
      },
    });
    return res.json({
      session: chatSessionSummary(session),
      messages: session.messages.slice(-100),
      rejected_attachments: allRejected,
      last_reply_meta: {
        provider: result.provider,
        model: result.model,
        usage: result.usage,
        duration_ms,
        reasoning_used: Boolean(result.reasoning_used),
        finish_reason: result.finish_reason || null,
        attachment_count: attachmentMeta.length,
        media_count: mediaMeta.length,
        frame_count: preparedMedia.frameCount,
        memory_recall_used: useMemory,
        memory_recall_count: memoryRecall.entries.length,
        memory_gated_out: memoryRecall.gated_out,
        memory_recall_reason: memoryRecall.reason,
        fallback_note: result.fallback_note || null,
        attempts: result.attempts || [],
      },
      ...chatHistoryStatus(),
    });
  } catch (err) {
    recordTrace({
      kind: "chat",
      provider: requestedProvider,
      model: "",
      ok: false,
      duration_ms: Date.now() - startedMs,
      usage: null,
      tool_ids: [],
    });
    return res.status(err.status || 502).json({
      error: err.message || "chat generation failed",
      attempts: Array.isArray(err.attempts) ? err.attempts : [],
      session: chatSessionSummary(session),
      ...chatHistoryStatus(),
    });
  } finally {
    chatBusy = false;
  }
});

app.post("/api/chat/stream", requireToken, async (req, res) => {
  if (chatBusy) {
    return res.status(409).json({ error: "Great Sage is still generating a reply — please wait." });
  }
  const rawMessage = typeof req.body?.message === "string" ? req.body.message.trim() : "";
  const prepared = prepareChatAttachments(req.body?.attachments);
  const preparedMedia = prepareChatMedia(req.body?.media);
  const allRejected = [...prepared.rejected, ...preparedMedia.rejected];
  const hadFiles = (Array.isArray(req.body?.attachments) && req.body.attachments.length > 0)
    || (Array.isArray(req.body?.media) && req.body.media.length > 0);
  if (hadFiles && prepared.attachments.length === 0 && preparedMedia.mediaMeta.length === 0) {
    return res.status(400).json({
      error: "No supported files, photos, or video frames could be processed.",
      rejected_attachments: allRejected,
    });
  }
  const defaultPrompt = preparedMedia.mediaMeta.length > 0
    ? (prepared.attachments.length > 0
      ? "Analyze the attached files, photos, and/or video frames."
      : "Describe and analyze the attached photo(s) or video.")
    : "Read and summarize the attached file(s).";
  const message = rawMessage || (hadFiles ? defaultPrompt : "");
  if (!message) return res.status(400).json({ error: "message must not be empty" });
  if (message.length > MAX_PROMPT) return res.status(400).json({ error: `message must be at most ${MAX_PROMPT} characters` });

  const requestedProvider = typeof req.body?.provider === "string" ? req.body.provider.trim().toLowerCase() : "auto";
  const requestedModel = typeof req.body?.model === "string" ? req.body.model.trim() : "";
  const fastMode = req.body?.fast_mode !== false;
  const useMemory = req.body?.use_memory === true;
  const visionFallback = req.body?.vision_fallback !== false;
  const attachmentMeta = prepared.attachments.map(({ name, bytes, chars, lines, truncated, redacted, secret_hits }) => ({
    name, bytes, chars, lines, truncated, redacted, secret_hits,
  }));
  const mediaMeta = preparedMedia.mediaMeta;
  const memoryRecall = useMemory
    ? buildMemoryRecallBlock(
        Array.from(memories.values()).filter((m) => !m.deleted),
        message
      )
    : { block: "", entries: [], gated_out: 0, reason: null };

  let session;
  let isNew = false;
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
    isNew = true;
    chatSessions.set(id, session);
  }

  // Begin SSE stream response
  res.setHeader("Content-Type", "text/event-stream; charset=utf-8");
  res.setHeader("Cache-Control", "no-cache, no-transform");
  res.setHeader("Connection", "keep-alive");
  res.setHeader("X-Accel-Buffering", "no");
  if (typeof res.flushHeaders === "function") res.flushHeaders();

  const sendEvent = (eventName, payload) => {
    if (res.writableEnded || res.destroyed) return;
    res.write(`event: ${eventName}\ndata: ${JSON.stringify(payload)}\n\n`);
  };

  const streamAbort = new AbortController();
  let clientClosed = false;
  let partialText = "";
  const onClientClose = () => {
    if (!res.writableEnded) {
      clientClosed = true;
      streamAbort.abort();
    }
  };
  res.on("close", onClientClose);

  chatBusy = true;
  session.messages.push({
    role: "user",
    content: message,
    attachments: attachmentMeta.length ? attachmentMeta : undefined,
    media: mediaMeta.length ? mediaMeta : undefined,
    created_at: nowIso(),
  });
  session.updated_at = nowIso();
  sendEvent("start", { session: chatSessionSummary(session), is_new: isNew });

  const startedMs = Date.now();
  try {
    const result = await generateChatReplyStream(
      session.messages.slice(-40),
      requestedProvider,
      {
        model: requestedModel,
        fastMode,
        visionFallback,
        attachmentBlock: prepared.promptBlock,
        memoryBlock: memoryRecall.block,
        attachmentMeta,
        mediaMeta,
        openaiMediaParts: preparedMedia.openaiParts,
        anthropicMediaParts: preparedMedia.anthropicParts,
        signal: streamAbort.signal,
      },
      (chunk) => {
        if (clientClosed || streamAbort.signal.aborted) return;
        partialText += chunk;
        sendEvent("delta", { text: chunk });
      }
    );
    if (clientClosed || streamAbort.signal.aborted) {
      if (partialText.trim()) {
        session.messages.push({
          role: "assistant",
          content: partialText.trim(),
          provider: requestedProvider,
          model: requestedModel || undefined,
          stopped: true,
          created_at: nowIso(),
        });
        session.updated_at = nowIso();
      }
      return;
    }
    const duration_ms = Date.now() - startedMs;
    const assistantMsg = {
      role: "assistant",
      content: result.content,
      provider: result.provider,
      model: result.model,
      usage: result.usage,
      recalled_memories: useMemory ? memoryRecall.entries : undefined,
      memory_recall_used: useMemory ? true : undefined,
      memory_recall_reason: useMemory && !memoryRecall.entries.length ? (memoryRecall.reason || "no_matches") : undefined,
      fallback_note: result.fallback_note || undefined,
      source_media: mediaMeta.length ? mediaMeta.map(({ kind, name, frame_count, duration_sec, width, height }) => ({
        kind, name, frame_count, duration_sec: duration_sec ?? null, width: width ?? null, height: height ?? null,
      })) : undefined,
      created_at: nowIso(),
    };
    session.messages.push(assistantMsg);
    session.updated_at = nowIso();
    recordTrace({
      kind: "chat",
      provider: result.provider,
      model: result.model,
      ok: true,
      duration_ms,
      usage: result.usage,
      tool_ids: [],
    });
    recordAudit("ChatTurnCompleted", {
      source: "chat",
      payload: {
        provider: result.provider,
        model: result.model,
        is_new: isNew,
        streamed: Boolean(result.streamed),
        attachment_count: attachmentMeta.length,
        media_count: mediaMeta.length,
        frame_count: preparedMedia.frameCount,
        memory_recall_used: useMemory,
        memory_recall_count: memoryRecall.entries.length,
        vision_fallback_used: Boolean(result.fallback_note),
      },
    });
    sendEvent("done", {
      session: chatSessionSummary(session),
      messages: session.messages.slice(-100),
      rejected_attachments: allRejected,
      last_reply_meta: {
        provider: result.provider,
        model: result.model,
        usage: result.usage,
        duration_ms,
        streamed: Boolean(result.streamed),
        reasoning_used: Boolean(result.reasoning_used),
        finish_reason: result.finish_reason || null,
        attachment_count: attachmentMeta.length,
        media_count: mediaMeta.length,
        frame_count: preparedMedia.frameCount,
        memory_recall_used: useMemory,
        memory_recall_count: memoryRecall.entries.length,
        memory_gated_out: memoryRecall.gated_out,
        memory_recall_reason: memoryRecall.reason,
        fallback_note: result.fallback_note || null,
        attempts: result.attempts || [],
      },
      ...chatHistoryStatus(),
    });
  } catch (err) {
    if (clientClosed || err?.aborted || err?.name === "AbortError") {
      if (partialText.trim()) {
        session.messages.push({
          role: "assistant",
          content: partialText.trim(),
          provider: requestedProvider,
          model: requestedModel || undefined,
          stopped: true,
          created_at: nowIso(),
        });
        session.updated_at = nowIso();
      }
      recordAudit("ChatTurnStopped", {
        source: "chat",
        payload: { provider: requestedProvider, partial_chars: partialText.length },
      });
      return;
    }
    recordTrace({
      kind: "chat",
      provider: requestedProvider,
      model: "",
      ok: false,
      duration_ms: Date.now() - startedMs,
      usage: null,
      tool_ids: [],
    });
    sendEvent("error", {
      error: err.message || "chat generation failed",
      attempts: Array.isArray(err.attempts) ? err.attempts : [],
      session: chatSessionSummary(session),
      ...chatHistoryStatus(),
    });
  } finally {
    res.off("close", onClientClose);
    chatBusy = false;
    if (!res.writableEnded) res.end();
  }
});

app.post("/api/chat/sessions/:id/rename", requireToken, (req, res) => {
  if (chatBusy) return res.status(409).json({ error: "cannot rename conversation while generating a reply" });
  const session = chatSessions.get(req.params.id);
  if (!session) return res.status(404).json({ error: `chat session not found: ${req.params.id}` });
  const rawTitle = typeof req.body?.title === "string" ? req.body.title.trim() : "";
  if (!rawTitle) return res.status(400).json({ error: "title must not be empty" });
  if (rawTitle.length > 80) return res.status(400).json({ error: "title must be at most 80 characters" });
  session.title = safeText(rawTitle, 80);
  session.updated_at = nowIso();
  recordAudit("ChatSessionRenamed", { source: "chat", payload: { session_id: session.id } });
  return res.json({ session: chatSessionSummary(session), ...chatHistoryStatus() });
});

app.post("/api/chat/sessions/:id/delete", requireToken, (req, res) => {
  if (chatBusy) return res.status(409).json({ error: "cannot modify history while generating a reply" });
  if (req.body?.confirm !== true) return res.status(400).json({ error: "explicit confirmation required" });
  if (!chatSessions.has(req.params.id)) {
    return res.status(404).json({ error: `chat session not found: ${req.params.id}` });
  }
  chatSessions.delete(req.params.id);
  return res.json({ deleted: req.params.id, deleted_count: 1, ...chatHistoryStatus() });
});

app.post("/api/chat/clear", requireToken, (req, res) => {
  if (chatBusy) return res.status(409).json({ error: "cannot clear history while generating a reply" });
  if (req.body?.confirm !== true) return res.status(400).json({ error: "explicit confirmation required" });
  const cleared = chatSessions.size;
  chatSessions.clear();
  return res.json({ cleared, ...chatHistoryStatus() });
});

// Bounded cloud-sync hydration (browser Firestore -> server runtime state)
app.post("/api/sync/import", requireToken, (req, res) => {
  const payload = req.body || {};
  let imported = 0;

  if (Array.isArray(payload.chatSessions)) {
    for (const c of payload.chatSessions.slice(0, MAX_SESSIONS)) {
      if (!c?.id || typeof c.id !== "string") continue;
      chatSessions.set(c.id.slice(0, 128), {
        id: c.id.slice(0, 128),
        title: safeText(c.title || "Conversation", 200),
        messages: Array.isArray(c.messages) ? c.messages.slice(-100) : [],
        created_at: typeof c.created_at === "string" ? c.created_at : nowIso(),
        updated_at: typeof c.updated_at === "string" ? c.updated_at : nowIso(),
      });
      imported += 1;
    }
  }
  if (Array.isArray(payload.memories)) {
    const allowedTypes = new Set(["working", "long_term", "episodic", "semantic"]);
    for (const m of payload.memories.slice(0, MAX_MEMORIES)) {
      if (!m?.id || typeof m.id !== "string") continue;
      memories.set(m.id.slice(0, 128), {
        id: m.id.slice(0, 128),
        type: allowedTypes.has(m.type) ? m.type : "long_term",
        content: String(m.content || "").slice(0, MAX_MEMORY_CONTENT),
        source: safeText(m.source || "dashboard", 120),
        provenance: safeText(m.provenance || "user_explicit", 120),
        confidence: Number.isFinite(Number(m.confidence)) ? Math.min(1, Math.max(0, Number(m.confidence))) : 0.8,
        expires_at: m.expires_at || null,
        session_id: m.session_id || null,
        deleted: Boolean(m.deleted),
        created_at: typeof m.created_at === "string" ? m.created_at : nowIso(),
        updated_at: typeof m.updated_at === "string" ? m.updated_at : nowIso(),
      });
      imported += 1;
    }
  }
  if (Array.isArray(payload.plans)) {
    for (const p of payload.plans.slice(0, MAX_PLANS)) {
      if (!p?.id || typeof p.id !== "string") continue;
      const steps = Array.isArray(p.steps) ? p.steps.slice(0, 25) : [];
      plans.set(p.id.slice(0, 128), {
        id: p.id.slice(0, 128),
        goal: safeText(p.goal || "Plan", MAX_GOAL),
        status: ["draft", "ready", "running", "completed", "failed", "cancelled"].includes(p.status) ? p.status : "draft",
        workspace_id: p.workspace_id || null,
        workspace_root: p.workspace_root || null,
        task_id: p.task_id || null,
        step_count: steps.length,
        steps,
        created_at: typeof p.created_at === "string" ? p.created_at : nowIso(),
        updated_at: typeof p.updated_at === "string" ? p.updated_at : nowIso(),
      });
      imported += 1;
    }
  }
  if (Array.isArray(payload.tasks)) {
    for (const t of payload.tasks.slice(0, MAX_TASKS)) {
      if (!t?.id || typeof t.id !== "string" || !t?.plan_id) continue;
      tasks.set(t.id.slice(0, 128), {
        id: t.id.slice(0, 128),
        task_id: t.id.slice(0, 128),
        plan_id: String(t.plan_id).slice(0, 128),
        goal: safeText(t.goal || "Task", MAX_GOAL),
        state: ["pending", "running", "paused", "completed", "failed", "cancelled", "timed_out"].includes(t.state) ? t.state : "pending",
        current_step: Number(t.current_step) || 0,
        total_steps: Number(t.total_steps) || 0,
        completed_steps: Number(t.completed_steps) || 0,
        failed_steps: Number(t.failed_steps) || 0,
        error: t.error ? safeText(t.error, 600) : null,
        step_results: Array.isArray(t.step_results) ? t.step_results.slice(0, 25) : [],
        created_at: typeof t.created_at === "string" ? t.created_at : nowIso(),
        updated_at: typeof t.updated_at === "string" ? t.updated_at : nowIso(),
      });
      imported += 1;
    }
  }
  if (Array.isArray(payload.agentRuns)) {
    const existingIds = new Set(agentRuns.map((r) => r.task_id));
    for (const r of payload.agentRuns.slice(0, MAX_RUNS)) {
      if (!r?.task_id || existingIds.has(r.task_id)) continue;
      agentRuns.push({
        task_id: String(r.task_id).slice(0, 128),
        state: String(r.state || "completed"),
        source: "control",
        provider: safeText(r.provider || "mock", 64),
        model: safeText(r.model || "mock-sage-v1", 160),
        steps: Number(r.steps) || 0,
        tool_calls: Number(r.tool_calls) || 0,
        failed_tool_calls: Number(r.failed_tool_calls) || 0,
        duration_ms: Number(r.duration_ms) || 0,
        prompt_tokens: r.prompt_tokens ?? null,
        completion_tokens: r.completion_tokens ?? null,
        total_tokens: r.total_tokens ?? null,
        tool_ids: Array.isArray(r.tool_ids) ? r.tool_ids.slice(0, 50) : [],
        content_length: Number(r.content_length) || 0,
        prompt_length: Number(r.prompt_length) || 0,
        started_at: r.started_at || nowIso(),
        finished_at: r.finished_at || nowIso(),
      });
      imported += 1;
    }
    if (agentRuns.length > MAX_RUNS) agentRuns.length = MAX_RUNS;
  }
  recordLog("INFO", `Hydrated ${imported} record(s) from cloud sync`, "control");
  return res.json({ imported });
});

// Memory (in-memory, content hidden on list)
function memorySummary(item) {
  return {
    id: item.id,
    type: item.type,
    source: item.source,
    provenance: item.provenance,
    confidence: item.confidence,
    metadata: item.metadata || null,
    created_at: item.created_at,
    updated_at: item.updated_at,
    expires_at: item.expires_at,
    deleted_at: item.deleted_at || null,
    session_id: item.session_id,
    score: null,
    match_reason: "listed",
  };
}

app.get("/api/memories", requireToken, (req, res) => {
  const query = typeof req.query.query === "string" ? req.query.query.trim() : "";
  const type = typeof req.query.type === "string" ? req.query.type.trim().toLowerCase() : "";
  const provenance = typeof req.query.provenance === "string" ? req.query.provenance.trim().toLowerCase() : "";
  const limit = Math.min(MAX_MEMORIES, Math.max(1, Number(req.query.limit) || MAX_MEMORIES));
  let items = Array.from(memories.values()).filter((m) => !m.deleted);
  if (type && type !== "all") items = items.filter((m) => m.type === type);
  if (provenance && provenance !== "all") {
    items = items.filter((m) => String(m.provenance || "").toLowerCase() === provenance);
  }

  if (query) {
    const recalled = recallMemories(items, query);
    return res.json({
      items: recalled.results.slice(0, limit).map(({ item, score, coverage, match_reason }) => ({
        ...memorySummary(item),
        score,
        coverage,
        match_reason,
      })),
      total: recalled.results.length,
      gated_out: recalled.gated_out,
      query_terms: recalled.query_terms,
      min_coverage: recalled.min_coverage,
      min_confidence: recalled.min_confidence,
      recall_reason: recalled.reason,
      query,
      provenance: provenance || null,
      semantic: req.query.semantic === "1" || req.query.semantic === "true",
    });
  }

  items.sort((a, b) => b.created_at.localeCompare(a.created_at));
  return res.json({
    items: items.slice(0, limit).map(memorySummary),
    total: items.length,
    gated_out: 0,
    query: null,
    provenance: provenance || null,
    semantic: req.query.semantic === "1" || req.query.semantic === "true",
  });
});

app.post("/api/memories/recall-preview", requireToken, (req, res) => {
  const query = typeof req.body?.query === "string" ? req.body.query.trim().slice(0, 400) : "";
  const type = typeof req.body?.type === "string" ? req.body.type.trim().toLowerCase() : "";
  const provenance = typeof req.body?.provenance === "string" ? req.body.provenance.trim().toLowerCase() : "";
  const minConfidence = req.body?.min_confidence !== undefined && req.body?.min_confidence !== ""
    ? Number(req.body.min_confidence)
    : 0.3;
  let items = Array.from(memories.values()).filter((m) => !m.deleted);
  if (type && type !== "all") items = items.filter((m) => m.type === type);
  if (provenance && provenance !== "all") {
    items = items.filter((m) => String(m.provenance || "").toLowerCase() === provenance);
  }
  const preview = buildRecallPreview(items, query, { minConfidence });
  return res.json(preview);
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

function pruneIngestPreviews() {
  const now = Date.now();
  for (const [id, entry] of Array.from(ingestPreviews.entries())) {
    if (now - entry.created_ms > INGEST_PREVIEW_TTL_MS) {
      ingestPreviews.delete(id);
    }
  }
  while (ingestPreviews.size >= MAX_INGEST_PREVIEWS) {
    const oldest = ingestPreviews.keys().next().value;
    if (!oldest) break;
    ingestPreviews.delete(oldest);
  }
}

app.post("/api/memories/ingest/preview", requireToken, (req, res) => {
  pruneIngestPreviews();
  const mode = req.body?.mode === "path" ? "path" : "upload";
  const chunkChars = req.body?.chunk_chars ?? DEFAULT_CHUNK_CHARS;
  const maxChunks = req.body?.max_chunks ?? DEFAULT_MAX_CHUNKS;
  const confidence = req.body?.confidence ?? 0.85;
  const replace = req.body?.replace === true;
  const redactSecrets = req.body?.redact_secrets !== false;

  let files = [];
  let initialSkipReasons = {};
  let initialTruncated = false;

  if (mode === "path") {
    const reqPath = typeof req.body?.path === "string" ? req.body.path.trim() : "";
    if (!reqPath) return res.status(400).json({ error: "path must not be empty" });
    if (reqPath.length > MAX_PATH) return res.status(400).json({ error: `path must be at most ${MAX_PATH} characters` });
    const scan = scanAllowedDirectory({
      requestedPath: reqPath,
      baseDir: __dirname,
    });
    if (!scan.ok) {
      return res.status(400).json({ error: scan.error, skip_reasons: scan.skipReasons });
    }
    files = scan.files;
    initialSkipReasons = scan.skipReasons;
    initialTruncated = scan.truncated;
  } else {
    if (!Array.isArray(req.body?.files) || req.body.files.length === 0) {
      return res.status(400).json({ error: "provide at least one document to preview" });
    }
    files = req.body.files.map((f) => ({
      name: f?.name,
      source: f?.source || f?.name,
      content: f?.content,
    }));
  }

  const preview = buildIngestionPreview({
    files,
    existingMemories: Array.from(memories.values()),
    chunkChars,
    maxChunks,
    confidence,
    replace,
    redactSecrets,
    initialSkipReasons,
    initialTruncated,
  });

  const activeCount = Array.from(memories.values()).filter((m) => !m.deleted).length;
  const projectedCount = activeCount - preview.replaced_chunks + preview.new_chunks;
  const previewId = makeId("ingest", 12);

  ingestPreviews.set(previewId, {
    id: previewId,
    created_ms: Date.now(),
    mode,
    preview,
  });

  return res.json({
    preview_id: previewId,
    risk_level: "medium",
    approval_required: true,
    expires_in_seconds: Math.round(INGEST_PREVIEW_TTL_MS / 1000),
    active_memories: activeCount,
    memory_cap: MAX_MEMORIES,
    projected_memories: projectedCount,
    exceeds_cap: projectedCount > MAX_MEMORIES,
    files_scanned: preview.files_scanned,
    documents: preview.documents,
    new_chunks: preview.new_chunks,
    skipped_unchanged: preview.skipped_unchanged,
    replaced_chunks: preview.replaced_chunks,
    secret_warnings: preview.secret_warnings,
    redacted: preview.redacted,
    truncated: preview.truncated,
    skip_reasons: preview.skip_reasons,
    chunk_chars: preview.chunk_chars,
    max_chunks: preview.max_chunks,
    confidence: preview.confidence,
    replace: preview.replace,
    chunk_previews: preview.chunks.map((c) => ({
      source: c.source,
      document_name: c.document_name,
      extension: c.extension,
      chunk_index: c.chunk_index,
      chunk_count: c.chunk_count,
      short_hash: c.short_hash,
      bytes: c.bytes,
      chars: c.chars,
      redacted: c.redacted,
      excerpt: c.excerpt,
    })),
  });
});

app.post("/api/memories/ingest/commit", requireToken, (req, res) => {
  pruneIngestPreviews();
  if (req.body?.confirm !== true || req.body?.approved !== true) {
    return res.status(400).json({ error: "explicit medium-risk human approval is required" });
  }
  const previewId = typeof req.body?.preview_id === "string" ? req.body.preview_id.trim() : "";
  const cached = ingestPreviews.get(previewId);
  if (!cached) {
    return res.status(404).json({ error: "ingestion preview expired or not found — run preview again" });
  }
  const { preview } = cached;
  if (preview.new_chunks === 0 && preview.replaced_chunks === 0) {
    ingestPreviews.delete(previewId);
    return res.json({
      committed: false,
      reason: "no new or replaced chunks to write",
      created_ids: [],
      replaced_count: 0,
    });
  }
  const activeCount = Array.from(memories.values()).filter((m) => !m.deleted).length;
  if (activeCount - preview.replaced_chunks + preview.new_chunks > MAX_MEMORIES) {
    return res.status(409).json({
      error: `memory cap (${MAX_MEMORIES}) exceeded; delete older entries or reduce max chunks`,
    });
  }

  const ts = nowIso();
  const replacedIds = [];
  for (const rid of preview.replace_ids) {
    const existing = memories.get(rid);
    if (existing && !existing.deleted) {
      existing.deleted = true;
      existing.deleted_at = ts;
      existing.updated_at = ts;
      replacedIds.push(rid);
      recordAudit("MemoryDeleted", {
        source: "memory",
        risk_level: "medium",
        decision: "ALLOW",
        payload: { id: rid, reason: "ingest_replace" },
      });
    }
  }

  const createdIds = [];
  const syncItems = [];
  for (const chunk of preview.chunks) {
    const id = makeId("mem", 12);
    const item = {
      id,
      type: "semantic",
      content: chunk.content,
      source: chunk.source,
      provenance: "document",
      confidence: chunk.confidence,
      expires_at: null,
      session_id: null,
      deleted: false,
      deleted_at: null,
      created_at: ts,
      updated_at: ts,
      metadata: {
        document: chunk.source,
        document_name: chunk.document_name,
        chunk_index: chunk.chunk_index,
        chunk_count: chunk.chunk_count,
        content_hash: chunk.content_hash,
        short_hash: chunk.short_hash,
        extension: chunk.extension,
        bytes: chunk.bytes,
        redacted: chunk.redacted,
      },
    };
    memories.set(id, item);
    createdIds.push(id);
    syncItems.push({ ...memorySummary(item), content: item.content });
    recordAudit("MemoryCreated", {
      source: "memory",
      risk_level: "medium",
      decision: "ALLOW",
      payload: {
        id,
        type: "semantic",
        provenance: "document",
        chunk_index: chunk.chunk_index,
        chunk_count: chunk.chunk_count,
      },
    });
  }

  ingestPreviews.delete(previewId);
  recordAudit("DocumentIngested", {
    source: "memory",
    risk_level: "medium",
    decision: "ALLOW",
    payload: {
      files_scanned: preview.files_scanned,
      new_chunks: createdIds.length,
      skipped_unchanged: preview.skipped_unchanged,
      replaced_chunks: replacedIds.length,
      secret_warnings: preview.secret_warnings,
      truncated: preview.truncated,
    },
  });
  recordLog(
    "INFO",
    `Ingested ${createdIds.length} semantic chunk(s) from ${preview.files_scanned} document(s) (replaced ${replacedIds.length}, unchanged ${preview.skipped_unchanged}).`,
    "memory"
  );

  return res.status(201).json({
    committed: true,
    files_scanned: preview.files_scanned,
    new_chunks: createdIds.length,
    skipped_unchanged: preview.skipped_unchanged,
    replaced_chunks: replacedIds.length,
    replaced_ids: replacedIds,
    secret_warnings: preview.secret_warnings,
    created_ids: createdIds,
    skip_reasons: preview.skip_reasons,
    sync_items: syncItems,
  });
});

function pruneMediaSummaryPreviews() {
  const now = Date.now();
  for (const [id, entry] of Array.from(mediaSummaryPreviews.entries())) {
    if (now - entry.createdAt > INGEST_PREVIEW_TTL_MS) {
      mediaSummaryPreviews.delete(id);
    }
  }
  while (mediaSummaryPreviews.size >= MAX_MEDIA_SUMMARY_PREVIEWS) {
    const oldest = mediaSummaryPreviews.keys().next().value;
    if (!oldest) break;
    mediaSummaryPreviews.delete(oldest);
  }
}

app.post("/api/memories/media-summary/preview", requireToken, (req, res) => {
  pruneMediaSummaryPreviews();
  const built = buildMediaSummaryPreview({
    summary: req.body?.summary,
    mediaMeta: req.body?.media,
    type: req.body?.type,
    confidence: req.body?.confidence,
    sourceLabel: req.body?.source,
    existingMemories: Array.from(memories.values()),
  });
  if (!built.ok) {
    return res.status(400).json({ error: built.error });
  }
  const previewId = makeId("msum", 12);
  mediaSummaryPreviews.set(previewId, {
    createdAt: Date.now(),
    preview: built.preview,
  });
  recordAudit("MediaSummaryPreviewed", {
    source: "memory",
    risk_level: "low",
    decision: "ALLOW",
    payload: {
      media_count: built.preview.media.length,
      secret_warnings: built.preview.secret_warnings,
      duplicate: built.preview.duplicate,
    },
  });
  return res.json({
    preview_id: previewId,
    preview: built.preview,
    memory_cap: MAX_MEMORIES,
    active_memories: Array.from(memories.values()).filter((m) => !m.deleted).length,
  });
});

app.post("/api/memories/media-summary/commit", requireToken, (req, res) => {
  pruneMediaSummaryPreviews();
  if (req.body?.confirm !== true || req.body?.approved !== true) {
    return res.status(400).json({ error: "explicit medium-risk human approval is required" });
  }
  const previewId = typeof req.body?.preview_id === "string" ? req.body.preview_id.trim() : "";
  const cached = mediaSummaryPreviews.get(previewId);
  if (!cached) {
    return res.status(404).json({ error: "media summary preview expired or not found — open the save dialog again" });
  }
  const { preview } = cached;
  const activeCount = Array.from(memories.values()).filter((m) => !m.deleted).length;
  if (activeCount >= MAX_MEMORIES) {
    return res.status(409).json({ error: `memory cap (${MAX_MEMORIES}) reached; delete older entries first` });
  }
  const ts = nowIso();
  const id = makeId("mem", 12);
  const item = {
    id,
    type: preview.type,
    content: preview.content,
    source: preview.source,
    provenance: "media_summary",
    confidence: preview.confidence,
    expires_at: null,
    session_id: null,
    deleted: false,
    deleted_at: null,
    created_at: ts,
    updated_at: ts,
    metadata: {
      media: preview.media,
      content_hash: preview.content_hash,
      short_hash: preview.short_hash,
      redacted: preview.redacted,
      secret_warnings: preview.secret_warnings,
    },
  };
  memories.set(id, item);
  mediaSummaryPreviews.delete(previewId);
  recordAudit("MemoryCreated", {
    source: "memory",
    risk_level: "medium",
    decision: "ALLOW",
    payload: {
      id,
      type: item.type,
      provenance: "media_summary",
      media_count: preview.media.length,
    },
  });
  recordLog(
    "INFO",
    `Saved approved media summary memory ${id} (${preview.media.length} media item(s)).`,
    "memory"
  );
  return res.status(201).json({
    committed: true,
    id,
    memory: memorySummary(item),
    sync_item: { ...memorySummary(item), content: item.content },
  });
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
  const categories = {};
  const risks = {};
  for (const t of toolsCatalog) {
    const c = t.category || "other";
    const r = t.risk_level || "unknown";
    categories[c] = (categories[c] || 0) + 1;
    risks[r] = (risks[r] || 0) + 1;
  }
  res.json({
    tools: toolsCatalog,
    total: toolsCatalog.length,
    est_tokens: estimateCatalogTokens(toolsCatalog),
    categories,
    risks,
    recent,
    available: true,
    detail: null,
  });
});

app.post("/api/tools/route", requireToken, (req, res) => {
  const prompt = typeof req.body?.prompt === "string" ? req.body.prompt.trim() : "";
  if (prompt.length > 2000) return res.status(400).json({ error: "prompt must be at most 2000 characters" });
  const maxTools = req.body?.max_tools;
  return res.json(selectToolsForPrompt(toolsCatalog, prompt, { maxTools }));
});

async function liveTraceEntries() {
  const stateResp = await pythonBridge.request("GET", "/api/state");
  if (stateResp.status !== 200) {
    const err = new Error(stateResp.data?.error || "Python engine state unavailable");
    err.status = 503;
    err.code = "python_bridge_state";
    throw err;
  }
  const runs = Array.isArray(stateResp.data?.runs) ? stateResp.data.runs.slice(0, MAX_RUNS) : [];
  return Promise.all(runs.map(async (run) => {
    const id = String(run?.task_id || "");
    let toolIds = [];
    if (id && Number(run?.tool_calls || 0) > 0) {
      try {
        const detail = await pythonBridge.request("GET", `/api/runs/${encodeURIComponent(id)}`);
        if (detail.status === 200 && Array.isArray(detail.data?.run?.tool_ids)) {
          toolIds = detail.data.run.tool_ids;
        }
      } catch {
        toolIds = [];
      }
    }
    const usage = (run.prompt_tokens || run.completion_tokens || run.total_tokens)
      ? {
          prompt_tokens: run.prompt_tokens ?? null,
          completion_tokens: run.completion_tokens ?? null,
          total_tokens: run.total_tokens ?? null,
        }
      : null;
    return {
      at: run.finished_at || run.started_at || null,
      kind: "agent",
      provider: run.provider || "unknown",
      model: run.model || "",
      ok: String(run.state || "") === "completed",
      duration_ms: Number(run.duration_ms || 0),
      usage,
      tool_ids: toolIds,
    };
  }));
}

app.get("/api/traces/summary", requireToken, async (_req, res) => {
  if (!LIVE_MODE) return res.json(buildTraceSummary(traceEntries));
  try {
    const entries = await liveTraceEntries();
    return res.json(buildTraceSummary(entries));
  } catch (err) {
    return res.status(503).json({
      error: safeText(err?.message || "Python engine unavailable", 300),
      code: err?.code || "python_bridge_unreachable",
      bridge: liveBridgeInfo(),
      simulated: false,
    });
  }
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
        bounds_validator: "active",
        detail: "Screen capture is unavailable in headless Linux container; strict box bounds validator is active.",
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

app.get("/api/evolution", requireToken, async (_req, res) => {
  let activeMemories = Array.from(memories.values()).filter((m) => !m.deleted).length;
  let toolsCount = toolsCatalog.length;
  if (LIVE_MODE) {
    try {
      const stateResp = await pythonBridge.request("GET", "/api/state");
      if (stateResp.status !== 200) {
        const err = new Error(stateResp.data?.error || "Python engine state unavailable");
        err.status = 503;
        err.code = "python_bridge_state";
        throw err;
      }
      const liveMemory = stateResp.data?.hud?.sections?.memory?.data?.total;
      if (Number.isFinite(Number(liveMemory))) activeMemories = Number(liveMemory);
      const toolsResp = await pythonBridge.request("GET", "/api/tools");
      if (toolsResp.status === 200 && Array.isArray(toolsResp.data?.tools)) {
        toolsCount = toolsResp.data.tools.length;
      }
    } catch (err) {
      return res.status(503).json({
        error: safeText(err?.message || "Python engine unavailable", 300),
        code: err?.code || "python_bridge_unreachable",
        bridge: liveBridgeInfo(),
        simulated: false,
      });
    }
  }
  return res.json(buildRaphaelStatus({
    nimConfigured: Boolean((process.env.NVIDIA_NIM_API_KEY || "").trim()),
    openrouterConfigured: Boolean((process.env.OPENROUTER_API_KEY || "").trim()),
    ollamaVisionUrl: (process.env.OLLAMA_BASE_URL || "").trim(),
    toolsCount,
    memoryCount: activeMemories,
  }));
});

app.post("/api/vision/validate-bounds", requireToken, (req, res) => {
  const boxes = req.body?.boxes;
  if (!Array.isArray(boxes)) {
    return res.status(400).json({ error: "boxes must be an array of normalized {x, y, width, height} objects" });
  }
  const result = validateNormalizedBoxes(boxes, {
    frameWidth: req.body?.frame_width,
    frameHeight: req.body?.frame_height,
    originX: req.body?.origin_x,
    originY: req.body?.origin_y,
    maxBoxes: 50,
  });
  recordAudit("VisionBoundsValidated", {
    source: "vision",
    payload: {
      accepted_count: result.accepted.length,
      dropped_count: result.dropped.length,
      frame_width: result.frame.width,
      frame_height: result.frame.height,
      clamped: false,
    },
  });
  return res.json(result);
});

app.post("/api/vision/ground-preview", requireToken, async (req, res) => {
  const query = typeof req.body?.query === "string" ? req.body.query.trim() : "";
  if (!query) return res.status(400).json({ error: "query must not be empty" });
  if (query.length > 240) return res.status(400).json({ error: "query must be at most 240 characters" });

  const imageDataUrl = req.body?.image_data_url;
  if (imageDataUrl !== undefined && imageDataUrl !== null && imageDataUrl !== "") {
    if (typeof imageDataUrl !== "string" || !imageDataUrl.startsWith("data:image/")) {
      return res.status(400).json({ error: "image_data_url must be a data:image/ URL" });
    }
    if (imageDataUrl.length > 48 * 1024) {
      return res.status(413).json({ error: "image preview payload exceeds limit" });
    }
  }

  const baseUrl = (process.env.OLLAMA_BASE_URL || "").trim().replace(/\/+$/, "");
  if (!baseUrl) {
    return res.status(503).json({
      error: "No local vision grounding backend configured (set OLLAMA_BASE_URL for moondream). No screen was captured and no coordinates were fabricated.",
      backend: "unconfigured",
      screen_captured: false,
    });
  }

  try {
    const resp = await fetch(`${baseUrl}/api/tags`, {
      method: "GET",
      signal: AbortSignal.timeout(4000),
    });
    if (!resp.ok) {
      return res.status(502).json({
        error: `Configured OLLAMA_BASE_URL returned HTTP ${resp.status}. No coordinates were fabricated.`,
        backend: "ollama",
        screen_captured: false,
      });
    }
    const payload = await resp.json().catch(() => ({}));
    const models = Array.isArray(payload?.models)
      ? payload.models.map((m) => String(m?.name || "")).filter(Boolean)
      : [];
    const hasMoondream = models.some((m) => /moondream/i.test(m));
    return res.json({
      backend: "ollama",
      reachable: true,
      moondream_installed: hasMoondream,
      models: models.slice(0, 20),
      screen_captured: false,
      coordinates: null,
      detail: hasMoondream
        ? "moondream is reachable at OLLAMA_BASE_URL. Run full GDI vision grounding on your local Windows runtime for live screen coordinates."
        : "OLLAMA_BASE_URL is reachable, but moondream is not installed. Run `ollama pull moondream` locally.",
    });
  } catch {
    return res.status(503).json({
      error: "OLLAMA_BASE_URL is unreachable from this container. No screen was captured and no coordinates were fabricated.",
      backend: "ollama",
      screen_captured: false,
    });
  }
});

app.post("/api/evolution/streak", requireToken, (req, res) => {
  const timeZone = typeof req.body?.time_zone === "string" && req.body.time_zone.trim()
    ? req.body.time_zone.trim().slice(0, 64)
    : "UTC";
  let entries = req.body?.entries;
  if (typeof req.body?.raw === "string" && req.body.raw.trim()) {
    const trimmed = req.body.raw.trim();
    if (trimmed.length > 48 * 1024) {
      return res.status(413).json({ error: "nightly log payload exceeds 48 KB limit" });
    }
    try {
      const parsed = JSON.parse(trimmed);
      entries = Array.isArray(parsed) ? parsed : (Array.isArray(parsed?.runs) ? parsed.runs : [parsed]);
    } catch {
      const lines = trimmed.split(/\r?\n/).filter((l) => l.trim());
      entries = [];
      for (const line of lines.slice(0, 500)) {
        try {
          entries.push(JSON.parse(line));
        } catch {
          return res.status(400).json({ error: "Could not parse pasted JSON / JSONL nightly entries." });
        }
      }
    }
  }
  if (!Array.isArray(entries)) {
    return res.status(400).json({ error: "Provide an array of {date/at, ok} nightly entries or JSON/JSONL text." });
  }
  const normalized = entries.slice(0, 500).map((e) => ({
    at: e?.at || e?.date || e?.timestamp || null,
    ok: e?.ok === true || String(e?.status || "").toLowerCase() === "green" || String(e?.status || "").toLowerCase() === "pass",
  }));
  const result = computeStabilityStreak(normalized, { timeZone, targetDays: 30 });
  recordAudit("NightlyStreakChecked", {
    source: "evolution",
    payload: { streak_days: result.streak_days, remaining_days: result.remaining_days, time_zone: result.time_zone },
  });
  return res.json(result);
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
