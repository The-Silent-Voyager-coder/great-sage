import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import http from "node:http";
import net from "node:net";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import {
  PythonBridgeError,
  createPythonBridge,
  extractPageToken,
  isLoopbackHostname,
  liveDisabledReason,
  normalizePythonBaseUrl,
  resolveLiveRoute,
} from "../lib/python-bridge.mjs";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const WEB_DIR = path.resolve(__dirname, "..");

test("bridge URL validation accepts loopback only and refuses credentials/paths", () => {
  assert.equal(normalizePythonBaseUrl("http://127.0.0.1:8765"), "http://127.0.0.1:8765");
  assert.equal(normalizePythonBaseUrl("http://localhost:8765/"), "http://localhost:8765");
  assert.equal(normalizePythonBaseUrl("http://[::1]:8765"), "http://[::1]:8765");
  assert.equal(isLoopbackHostname("127.8.9.10"), true);
  assert.equal(isLoopbackHostname("localhost"), true);
  assert.equal(isLoopbackHostname("::1"), true);
  assert.equal(isLoopbackHostname("0.0.0.0"), false);
  assert.equal(isLoopbackHostname("192.168.1.5"), false);
  assert.equal(isLoopbackHostname("127.0.0.1.evil.example"), false);
  for (const bad of [
    "",
    "ftp://127.0.0.1:8765",
    "http://user:pass@127.0.0.1:8765",
    "http://192.168.1.5:8765",
    "http://0.0.0.0:8765",
    "http://127.0.0.1:8765/api",
    "http://127.0.0.1:8765/?x=1",
  ]) {
    assert.throws(() => normalizePythonBaseUrl(bad), PythonBridgeError, `expected refusal for ${bad}`);
  }
});

test("extractPageToken reads the control-plane meta tag and decodes entities", () => {
  assert.equal(
    extractPageToken('<meta name="greatsage-token" content="abc123">'),
    "abc123"
  );
  assert.equal(
    extractPageToken('<meta name="greatsage-token" content="a&amp;b&quot;c">'),
    'a&b"c'
  );
  assert.equal(extractPageToken("<html><body>no token</body></html>"), null);
});

test("resolveLiveRoute maps only real Python control-plane endpoints", () => {
  assert.deepEqual(resolveLiveRoute("GET", "/api/state"), { method: "GET", path: "/api/state" });
  assert.deepEqual(resolveLiveRoute("GET", "/api/activity"), { method: "GET", path: "/api/activity" });
  assert.deepEqual(resolveLiveRoute("GET", "/api/memories/mem_abc"), { method: "GET", path: "/api/memories/mem_abc" });
  assert.deepEqual(resolveLiveRoute("POST", "/api/agent"), { method: "POST", path: "/api/agent" });
  assert.deepEqual(resolveLiveRoute("POST", "/api/agent/cancel"), { method: "POST", path: "/api/run/cancel" });
  assert.deepEqual(resolveLiveRoute("POST", "/api/run/cancel"), { method: "POST", path: "/api/run/cancel" });
  assert.deepEqual(resolveLiveRoute("POST", "/api/approvals/apr_1/approve"), {
    method: "POST",
    path: "/api/approvals/apr_1/approve",
  });
  assert.deepEqual(resolveLiveRoute("POST", "/api/memories/reindex"), {
    method: "POST",
    path: "/api/memories/reindex",
  });
  assert.equal(resolveLiveRoute("GET", "/api/overview"), null);
  assert.equal(resolveLiveRoute("GET", "/api/audit"), null);
  assert.equal(resolveLiveRoute("GET", "/api/chat"), null);
  assert.equal(resolveLiveRoute("GET", "/api/agent"), null);
  assert.equal(resolveLiveRoute("GET", "/api/approvals"), null);
});

test("liveDisabledReason blocks Node-only mutations in live mode", () => {
  assert.match(
    liveDisabledReason("POST", "/api/memories/ingest/commit"),
    /greatsage memory ingest/
  );
  assert.ok(liveDisabledReason("POST", "/api/memories/ingest/preview"));
  assert.ok(liveDisabledReason("POST", "/api/memories/media-summary/commit"));
  assert.ok(liveDisabledReason("POST", "/api/memories/recall-preview"));
  assert.equal(liveDisabledReason("POST", "/api/memories"), null);
  assert.equal(liveDisabledReason("GET", "/api/memories/ingest/commit"), null);
});

test("bridge discovers the page token, retries 403 once, and forwards JSON bodies", async () => {
  let currentToken = "tok-abc";
  let discoveryCount = 0;
  let lastAuthHeader = "";
  const server = http.createServer((req, res) => {
    const url = new URL(req.url, "http://127.0.0.1");
    if (req.method === "GET" && url.pathname === "/") {
      discoveryCount += 1;
      res.writeHead(200, { "Content-Type": "text/html" });
      res.end(`<meta name="greatsage-token" content="${currentToken}">`);
      return;
    }
    lastAuthHeader = String(req.headers["x-greatsage-token"] || "");
    if (lastAuthHeader !== currentToken) {
      res.writeHead(403, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ error: "forbidden" }));
      return;
    }
    if (req.method === "GET" && url.pathname === "/api/state") {
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ status: { overall: "HEALTHY" }, query: url.search }));
      return;
    }
    if (req.method === "POST" && url.pathname === "/api/echo") {
      let raw = "";
      req.on("data", (chunk) => { raw += chunk; });
      req.on("end", () => {
        res.writeHead(201, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ received: JSON.parse(raw), query: url.search }));
      });
      return;
    }
    res.writeHead(404, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ error: "not found" }));
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  const baseUrl = `http://127.0.0.1:${port}`;
  const bridge = createPythonBridge({ baseUrl, env: {}, timeoutMs: 2000 });
  try {
    const first = await bridge.request("GET", "/api/state", { search: "?x=1" });
    assert.equal(first.status, 200);
    assert.equal(first.data.query, "?x=1");
    assert.equal(lastAuthHeader, "tok-abc");
    assert.equal(discoveryCount, 1);

    currentToken = "tok-def";
    const second = await bridge.request("GET", "/api/state");
    assert.equal(second.status, 200);
    assert.equal(lastAuthHeader, "tok-def");
    assert.equal(discoveryCount, 2);

    const post = await bridge.request("POST", "/api/echo", { body: { prompt: "hello" } });
    assert.equal(post.status, 201);
    assert.deepEqual(post.data.received, { prompt: "hello" });

    await assert.rejects(() => bridge.request("GET", "/evil"), PythonBridgeError);
    await assert.rejects(() => bridge.request("GET", "/api/state?x=1"), PythonBridgeError);
    await assert.rejects(() => bridge.request("GET", "/api/../state"), PythonBridgeError);
    await assert.rejects(() => bridge.request("DELETE", "/api/state"), PythonBridgeError);
    await assert.rejects(
      () => bridge.request("GET", "/api/state", { search: "?a b" }),
      PythonBridgeError
    );
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
});

test("bridge fails closed with 503 when the Python engine is unreachable", async () => {
  const free = await getFreePort();
  const bridge = createPythonBridge({
    baseUrl: `http://127.0.0.1:${free}`,
    env: {},
    timeoutMs: 1000,
  });
  await assert.rejects(
    () => bridge.request("GET", "/api/state"),
    (err) => {
      assert.ok(err instanceof PythonBridgeError);
      assert.equal(err.status, 503);
      assert.equal(err.code, "python_bridge_unreachable");
      return true;
    }
  );
});

// --- End-to-end server mode selection (spawned Node Observatory) ---

function getFreePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const { port } = server.address();
      server.close(() => resolve(port));
    });
  });
}

function waitForExit(child) {
  return new Promise((resolve) => {
    if (child.exitCode !== null) return resolve({ code: child.exitCode, signal: child.signalCode });
    child.once("exit", (code, signal) => resolve({ code, signal }));
  });
}

async function startServer(extraEnv = {}) {
  const port = await getFreePort();
  const env = { ...process.env, PORT: String(port), ...extraEnv };
  if (!("GREATSAGE_PYTHON_URL" in extraEnv)) delete env.GREATSAGE_PYTHON_URL;
  const child = spawn(process.execPath, ["server.mjs"], {
    cwd: WEB_DIR,
    env,
    stdio: ["ignore", "pipe", "pipe"],
  });
  let stdout = "";
  let stderr = "";
  child.stdout.on("data", (d) => { stdout += d.toString(); });
  child.stderr.on("data", (d) => { stderr += d.toString(); });
  const baseUrl = `http://127.0.0.1:${port}`;
  let token = null;
  const deadline = Date.now() + 8000;
  while (Date.now() < deadline) {
    if (child.exitCode !== null) {
      throw new Error(`server exited early (${child.exitCode}): ${stderr || stdout}`);
    }
    try {
      const resp = await fetch(`${baseUrl}/api/token`, {
        headers: { "X-GreatSage-Client": "observatory" },
      });
      if (resp.ok) {
        token = (await resp.json()).token;
        break;
      }
    } catch {
      // not listening yet
    }
    await new Promise((r) => setTimeout(r, 100));
  }
  if (!token) {
    child.kill();
    throw new Error(`server did not become ready: ${stderr || stdout}`);
  }
  const stop = async () => {
    child.kill();
    await waitForExit(child);
  };
  return { child, baseUrl, token, stop, readOutput: () => ({ stdout, stderr }) };
}

test("live server fails closed on unreachable Python and blocks preview-only mutations", async () => {
  const deadPort = await getFreePort();
  const srv = await startServer({
    GREATSAGE_PYTHON_URL: `http://127.0.0.1:${deadPort}`,
  });
  try {
    const unauth = await fetch(`${srv.baseUrl}/api/state`);
    assert.equal(unauth.status, 403);

    const stateResp = await fetch(`${srv.baseUrl}/api/state`, {
      headers: { "X-GreatSage-Token": srv.token },
    });
    assert.equal(stateResp.status, 503);
    const body = await stateResp.json();
    assert.equal(body.code, "python_bridge_unreachable");
    assert.equal(body.bridge.mode, "live");
    assert.equal(body.bridge.simulated, false);
    assert.equal(body.simulated, false);

    const agentResp = await fetch(`${srv.baseUrl}/api/agent`, {
      method: "POST",
      headers: {
        "X-GreatSage-Token": srv.token,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ prompt: "show system info" }),
    });
    assert.equal(agentResp.status, 503);
    const agentBody = await agentResp.json();
    assert.equal(agentBody.code, "python_bridge_unreachable");

    const ingestResp = await fetch(`${srv.baseUrl}/api/memories/ingest/commit`, {
      method: "POST",
      headers: {
        "X-GreatSage-Token": srv.token,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ preview_id: "x", confirm: true, approved: true }),
    });
    assert.equal(ingestResp.status, 501);
    const ingestBody = await ingestResp.json();
    assert.equal(ingestBody.code, "live_mode_unsupported");
  } finally {
    await srv.stop();
  }
});

test("server refuses a non-loopback GREATSAGE_PYTHON_URL at startup", async () => {
  const port = await getFreePort();
  const child = spawn(process.execPath, ["server.mjs"], {
    cwd: WEB_DIR,
    env: {
      ...process.env,
      PORT: String(port),
      GREATSAGE_PYTHON_URL: "http://192.168.1.50:8765",
    },
    stdio: ["ignore", "pipe", "pipe"],
  });
  let stderr = "";
  child.stderr.on("data", (d) => { stderr += d.toString(); });
  const result = await waitForExit(child);
  assert.equal(result.code, 1);
  assert.match(stderr, /loopback/i);
});

test("preview server marks state as simulated and preview runs carry simulated: true", async () => {
  const srv = await startServer();
  try {
    const stateResp = await fetch(`${srv.baseUrl}/api/state`, {
      headers: { "X-GreatSage-Token": srv.token },
    });
    assert.equal(stateResp.status, 200);
    const state = await stateResp.json();
    assert.equal(state.bridge.mode, "preview");
    assert.equal(state.bridge.simulated, true);
    assert.equal(state.simulated, true);
    assert.equal(state.run.simulated, true);

    const toolsResp = await fetch(`${srv.baseUrl}/api/tools`, {
      headers: { "X-GreatSage-Token": srv.token },
    });
    assert.equal(toolsResp.status, 200);
    const tools = await toolsResp.json();
    assert.equal(tools.total, 31);

    const agentResp = await fetch(`${srv.baseUrl}/api/agent`, {
      method: "POST",
      headers: {
        "X-GreatSage-Token": srv.token,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ prompt: "show system info" }),
    });
    assert.equal(agentResp.status, 202);
    const start = await agentResp.json();
    assert.equal(start.simulated, true);

    let run = null;
    const deadline = Date.now() + 5000;
    while (Date.now() < deadline) {
      const resp = await fetch(`${srv.baseUrl}/api/state`, {
        headers: { "X-GreatSage-Token": srv.token },
      });
      const snap = await resp.json();
      if (!snap.run.active && snap.run.result) {
        run = snap.run;
        break;
      }
      await new Promise((r) => setTimeout(r, 100));
    }
    assert.ok(run, "preview run did not finish");
    assert.equal(run.simulated, true);
    assert.equal(run.result.state, "completed");
    assert.ok(run.timeline.some((entry) => entry.event === "AgentToolCallCompleted" && entry.success === true));

    const page = await (await fetch(`${srv.baseUrl}/`)).text();
    assert.equal(/firebase/i.test(page), false, "page must not load Firebase or other cloud sync wiring");
    const legacySync = await fetch(`${srv.baseUrl}/firebase-sync.js`);
    assert.equal(legacySync.status, 404);
    const legacyImport = await fetch(`${srv.baseUrl}/api/sync/import`, {
      method: "POST",
      headers: {
        "X-GreatSage-Token": srv.token,
        "Content-Type": "application/json",
      },
      body: "{}",
    });
    assert.equal(legacyImport.status, 404);
  } finally {
    await srv.stop();
  }
});
