/**
 * Loopback-only bridge from the Node Observatory to the Python control plane.
 *
 * The Python engine remains the sole authority for security policy, approvals,
 * audit logging, persistence, and real tool execution. This module only
 * forwards authenticated loopback HTTP requests; it never decides permissions,
 * never executes tools, and never logs the page token.
 */

const DEFAULT_TIMEOUT_MS = 15_000;
const TOKEN_DISCOVERY_TIMEOUT_MS = 5_000;
const MAX_ERROR_TEXT = 300;

const SECRET_PATTERNS = [
  /(?:sk|nvapi|ghp|gho|xoxb|xoxp|AKIA)[A-Za-z0-9_-]{12,}/g,
  /(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}/gi,
  /((?:api[_-]?key|token|secret|password|authorization)\s*[:=]\s*["']?)[^\s"',;]{4,}/gi,
];

export class PythonBridgeError extends Error {
  constructor(message, { status = 503, code = "python_bridge_error" } = {}) {
    super(message);
    this.name = "PythonBridgeError";
    this.status = status;
    this.code = code;
  }
}

function defaultRedact(value) {
  if (value === null || value === undefined) return "";
  let out = String(value);
  out = out.replace(SECRET_PATTERNS[0], "[REDACTED]");
  out = out.replace(SECRET_PATTERNS[1], "$1[REDACTED]");
  out = out.replace(SECRET_PATTERNS[2], "$1[REDACTED]");
  return out;
}

function stripBrackets(hostname) {
  return String(hostname || "").replace(/^\[|\]$/g, "").toLowerCase();
}

/** True only for loopback hostnames (127.0.0.0/8, localhost, ::1). */
export function isLoopbackHostname(hostname) {
  const host = stripBrackets(hostname);
  if (!host) return false;
  if (host === "localhost" || host === "::1") return true;
  const parts = host.split(".");
  if (parts.length !== 4 || parts[0] !== "127") return false;
  return parts.every((part) => /^\d{1,3}$/.test(part) && Number(part) <= 255);
}

/**
 * Validate and normalize GREATSAGE_PYTHON_URL.
 * Refuses non-loopback origins, embedded credentials, paths, queries, or hashes.
 */
export function normalizePythonBaseUrl(raw) {
  const text = typeof raw === "string" ? raw.trim() : "";
  if (!text) {
    throw new PythonBridgeError("GREATSAGE_PYTHON_URL is empty", { code: "python_bridge_config" });
  }
  let parsed;
  try {
    parsed = new URL(text);
  } catch {
    throw new PythonBridgeError("GREATSAGE_PYTHON_URL is not a valid URL", { code: "python_bridge_config" });
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    throw new PythonBridgeError("GREATSAGE_PYTHON_URL must use http or https", { code: "python_bridge_config" });
  }
  if (parsed.username || parsed.password) {
    throw new PythonBridgeError("GREATSAGE_PYTHON_URL must not contain credentials", { code: "python_bridge_config" });
  }
  if (!isLoopbackHostname(parsed.hostname)) {
    throw new PythonBridgeError(
      "GREATSAGE_PYTHON_URL must point at a loopback address (127.0.0.1, localhost, or ::1); non-loopback targets are refused",
      { code: "python_bridge_config" }
    );
  }
  if ((parsed.pathname && parsed.pathname !== "/") || parsed.search || parsed.hash) {
    throw new PythonBridgeError(
      "GREATSAGE_PYTHON_URL must be a bare origin such as http://127.0.0.1:8765",
      { code: "python_bridge_config" }
    );
  }
  return `${parsed.protocol}//${parsed.host}`;
}

/** Read the per-process page token embedded in the Python control-plane HTML. */
export function extractPageToken(html) {
  const match = /<meta\s+name=["']greatsage-token["']\s+content=["']([^"']+)["']/i.exec(String(html || ""));
  if (!match) return null;
  const token = match[1]
    .replaceAll("&quot;", '"')
    .replaceAll("&#x27;", "'")
    .replaceAll("&lt;", "<")
    .replaceAll("&gt;", ">")
    .replaceAll("&amp;", "&")
    .trim();
  return token || null;
}

// --- Node Observatory -> Python control plane route mapping ---

const ID = "([A-Za-z0-9_-]+)";
const LIVE_ROUTES = [
  { method: "GET", pattern: /^\/api\/state$/, target: "/api/state" },
  { method: "GET", pattern: /^\/api\/plans$/, target: "/api/plans" },
  { method: "GET", pattern: new RegExp(`^/api/plans/${ID}$`), target: (m) => `/api/plans/${m[1]}` },
  { method: "GET", pattern: /^\/api\/tasks$/, target: "/api/tasks" },
  { method: "GET", pattern: new RegExp(`^/api/tasks/${ID}$`), target: (m) => `/api/tasks/${m[1]}` },
  { method: "GET", pattern: /^\/api\/runs$/, target: "/api/runs" },
  { method: "GET", pattern: new RegExp(`^/api/runs/${ID}$`), target: (m) => `/api/runs/${m[1]}` },
  { method: "GET", pattern: /^\/api\/workspaces$/, target: "/api/workspaces" },
  { method: "GET", pattern: /^\/api\/memories$/, target: "/api/memories" },
  { method: "GET", pattern: new RegExp(`^/api/memories/${ID}$`), target: (m) => `/api/memories/${m[1]}` },
  { method: "GET", pattern: /^\/api\/activity$/, target: "/api/activity" },
  { method: "GET", pattern: /^\/api\/logs$/, target: "/api/logs" },
  { method: "GET", pattern: /^\/api\/tools$/, target: "/api/tools" },
  { method: "GET", pattern: /^\/api\/system$/, target: "/api/system" },
  { method: "GET", pattern: /^\/api\/services$/, target: "/api/services" },
  { method: "POST", pattern: /^\/api\/agent$/, target: "/api/agent" },
  { method: "POST", pattern: /^\/api\/agent\/cancel$/, target: "/api/run/cancel" },
  { method: "POST", pattern: /^\/api\/run\/cancel$/, target: "/api/run/cancel" },
  { method: "POST", pattern: new RegExp(`^/api/approvals/${ID}/approve$`), target: (m) => `/api/approvals/${m[1]}/approve` },
  { method: "POST", pattern: new RegExp(`^/api/approvals/${ID}/reject$`), target: (m) => `/api/approvals/${m[1]}/reject` },
  { method: "POST", pattern: /^\/api\/plans$/, target: "/api/plans" },
  { method: "POST", pattern: new RegExp(`^/api/plans/${ID}/approve$`), target: (m) => `/api/plans/${m[1]}/approve` },
  { method: "POST", pattern: new RegExp(`^/api/plans/${ID}/run$`), target: (m) => `/api/plans/${m[1]}/run` },
  { method: "POST", pattern: new RegExp(`^/api/tasks/${ID}/cancel$`), target: (m) => `/api/tasks/${m[1]}/cancel` },
  { method: "POST", pattern: new RegExp(`^/api/tasks/${ID}/resume$`), target: (m) => `/api/tasks/${m[1]}/resume` },
  { method: "POST", pattern: /^\/api\/workspaces\/scan$/, target: "/api/workspaces/scan" },
  { method: "POST", pattern: /^\/api\/memories$/, target: "/api/memories" },
  { method: "POST", pattern: /^\/api\/memories\/reindex$/, target: "/api/memories/reindex" },
  { method: "POST", pattern: new RegExp(`^/api/memories/${ID}/update$`), target: (m) => `/api/memories/${m[1]}/update` },
  { method: "POST", pattern: new RegExp(`^/api/memories/${ID}/delete$`), target: (m) => `/api/memories/${m[1]}/delete` },
  { method: "POST", pattern: /^\/api\/voice\/transcribe$/, target: "/api/voice/transcribe" },
  { method: "POST", pattern: /^\/api\/voice\/speak$/, target: "/api/voice/speak" },
  { method: "POST", pattern: /^\/api\/schedules\/tick$/, target: "/api/schedules/tick" },
  { method: "POST", pattern: new RegExp(`^/api/delegation/${ID}/cancel$`), target: (m) => `/api/delegation/${m[1]}/cancel` },
];

/**
 * Map a Node Observatory authority route onto its real Python control-plane
 * endpoint. The Python server exposes /api/state (not /api/overview) and
 * /api/activity (not /api/audit), so this table is the source of truth for the
 * live bridge.
 */
export function resolveLiveRoute(method, pathname) {
  const verb = String(method || "").toUpperCase();
  const path = String(pathname || "");
  for (const rule of LIVE_ROUTES) {
    if (rule.method !== verb) continue;
    const match = rule.pattern.exec(path);
    if (!match) continue;
    const target = typeof rule.target === "function" ? rule.target(match) : rule.target;
    return { method: rule.method, path: target };
  }
  return null;
}

const LIVE_DISABLED_ROUTES = [
  {
    method: "POST",
    pattern: /^\/api\/memories\/ingest\/preview$/,
    reason: "Document ingestion preview runs in the Python engine only; use `greatsage memory ingest PATH` in live mode.",
  },
  {
    method: "POST",
    pattern: /^\/api\/memories\/ingest\/commit$/,
    reason: "Document ingestion commit is disabled in the Observatory; use `greatsage memory ingest PATH` so the Python engine owns path policy and persistence.",
  },
  {
    method: "POST",
    pattern: /^\/api\/memories\/media-summary\/preview$/,
    reason: "Media summary preview is only available in preview mode; save memory through the live Memory view instead.",
  },
  {
    method: "POST",
    pattern: /^\/api\/memories\/media-summary\/commit$/,
    reason: "Media summary commit is only available in preview mode; save memory through the live Memory view instead.",
  },
  {
    method: "POST",
    pattern: /^\/api\/memories\/recall-preview$/,
    reason: "Recall preview reads the preview memory store; use the live Memory search instead.",
  },
  {
    method: "POST",
    pattern: /^\/api\/sync\/import$/,
    reason: "Cloud sync import only hydrates the preview store; live state is owned by the local Python engine.",
  },
];

/**
 * Returns an honest refusal reason for Node-only mutation routes that must not
 * touch live state, or null when the route is allowed.
 */
export function liveDisabledReason(method, pathname) {
  const verb = String(method || "").toUpperCase();
  const path = String(pathname || "");
  for (const rule of LIVE_DISABLED_ROUTES) {
    if (rule.method === verb && rule.pattern.test(path)) return rule.reason;
  }
  return null;
}

function describeTransportError(err, redact) {
  const name = String(err?.name || "");
  if (name === "TimeoutError" || name === "AbortError") return "timed out";
  const code = err?.cause?.code || err?.code || "";
  if (code) return redact(String(code)).slice(0, 160);
  const message = redact(err?.message || "network error");
  return message.slice(0, 160);
}

/**
 * Create a loopback bridge client.
 *
 * Token resolution order: explicit `token`, `GREATSAGE_PYTHON_TOKEN`, then
 * discovery from the Python control-plane HTML page (`GET /`). A discovered
 * token is re-read once if the upstream answers HTTP 403 (e.g. after a
 * `greatsage serve` restart).
 */
export function createPythonBridge({
  baseUrl,
  token = "",
  env = process.env,
  fetchImpl = globalThis.fetch,
  timeoutMs = DEFAULT_TIMEOUT_MS,
  redact = defaultRedact,
} = {}) {
  const base = normalizePythonBaseUrl(baseUrl);
  if (typeof fetchImpl !== "function") {
    throw new PythonBridgeError("no fetch implementation available for the Python bridge", {
      code: "python_bridge_config",
    });
  }
  const redactText = typeof redact === "function" ? redact : defaultRedact;
  const callTimeoutMs = Number.isFinite(Number(timeoutMs)) && Number(timeoutMs) > 0
    ? Number(timeoutMs)
    : DEFAULT_TIMEOUT_MS;
  const fixedToken = String(token || (env && env.GREATSAGE_PYTHON_TOKEN) || "").trim();
  let pageToken = fixedToken;
  let tokenPromise = null;

  async function discoverToken() {
    let resp;
    try {
      resp = await fetchImpl(`${base}/`, {
        method: "GET",
        headers: { Accept: "text/html" },
        redirect: "error",
        signal: AbortSignal.timeout(Math.min(callTimeoutMs, TOKEN_DISCOVERY_TIMEOUT_MS)),
      });
    } catch (err) {
      throw new PythonBridgeError(
        `Python engine unreachable at ${base}: ${describeTransportError(err, redactText)}`,
        { status: 503, code: "python_bridge_unreachable" }
      );
    }
    if (!resp.ok) {
      throw new PythonBridgeError(
        `Python engine page returned HTTP ${resp.status} while reading the bridge token`,
        { status: 503, code: "python_bridge_token" }
      );
    }
    const html = await resp.text().catch(() => "");
    const found = extractPageToken(html);
    if (!found) {
      throw new PythonBridgeError(
        "could not read the Great Sage page token from the Python control plane (is GREATSAGE_PYTHON_URL pointing at `greatsage serve`?)",
        { status: 503, code: "python_bridge_token" }
      );
    }
    return found;
  }

  async function getToken() {
    if (pageToken) return pageToken;
    if (!tokenPromise) {
      tokenPromise = discoverToken().then(
        (value) => {
          pageToken = value;
          tokenPromise = null;
          return value;
        },
        (err) => {
          tokenPromise = null;
          throw err;
        }
      );
    }
    return tokenPromise;
  }

  async function request(method, apiPath, options = {}) {
    const verb = String(method || "GET").toUpperCase();
    if (verb !== "GET" && verb !== "POST") {
      throw new PythonBridgeError(`unsupported bridge method: ${verb}`, {
        status: 405,
        code: "python_bridge_method",
      });
    }
    const path = String(apiPath || "");
    if (!path.startsWith("/api/") || path.includes("?") || path.includes("#") || path.includes("..")) {
      throw new PythonBridgeError("bridge path must be a plain /api/ path", {
        status: 400,
        code: "python_bridge_path",
      });
    }
    const opts = options && typeof options === "object" ? options : {};
    const search = typeof options === "string" ? options : String(opts.search || "");
    if (search && (!search.startsWith("?") || search.includes("#") || search.includes(" ") || search.length > 4096)) {
      throw new PythonBridgeError("bridge query string is invalid", {
        status: 400,
        code: "python_bridge_query",
      });
    }
    const body = opts.body;

    async function attempt() {
      const authToken = await getToken();
      const headers = {
        Accept: "application/json",
        "X-GreatSage-Token": authToken,
      };
      let payload;
      if (verb !== "GET") {
        headers["Content-Type"] = "application/json";
        payload = JSON.stringify(body === undefined ? {} : body);
      }
      let resp;
      try {
        resp = await fetchImpl(`${base}${path}${search}`, {
          method: verb,
          headers,
          body: payload,
          redirect: "error",
          signal: AbortSignal.timeout(callTimeoutMs),
        });
      } catch (err) {
        throw new PythonBridgeError(
          `Python engine unreachable at ${base}: ${describeTransportError(err, redactText)}`,
          { status: 503, code: "python_bridge_unreachable" }
        );
      }
      const text = await resp.text().catch(() => "");
      let data = null;
      if (text) {
        try {
          data = JSON.parse(text);
        } catch {
          data = { error: redactText(text).slice(0, MAX_ERROR_TEXT) };
        }
      }
      if (data === null) data = {};
      return { status: resp.status, data };
    }

    let result = await attempt();
    if (result.status === 403 && !fixedToken) {
      pageToken = "";
      result = await attempt();
    }
    if (result.status === 403) {
      throw new PythonBridgeError("Python engine rejected the bridge page token (HTTP 403)", {
        status: 503,
        code: "python_bridge_auth",
      });
    }
    return result;
  }

  return {
    enabled: true,
    baseUrl: base,
    request,
  };
}
