import assert from "node:assert/strict";
import test from "node:test";
import {
  TINY_HEALTHCHECK_PNG_BASE64,
  TINY_HEALTHCHECK_PNG_DATA_URL,
  buildPlanRiskSummary,
  buildRecallPreview,
  classifyModelCapabilities,
  extractDeltaTextFromSsePayload,
  formatChatExportMarkdown,
  isSafeMarkdownUrl,
  parseSseBuffer,
} from "../lib/polish-helpers.mjs";

test("buildRecallPreview separates accepted items from gated-out items with explicit reasons", () => {
  const nowMs = Date.parse("2026-12-24T12:00:00Z");
  const items = [
    {
      id: "mem_1",
      type: "long_term",
      source: "policy",
      provenance: "user_explicit",
      confidence: 0.9,
      content: "Keep strict approval gates enabled for every destructive tool call.",
      created_at: "2026-12-24T10:00:00Z",
    },
    {
      id: "mem_2",
      type: "long_term",
      source: "draft",
      provenance: "document",
      confidence: 0.15,
      content: "Strict approval gates note with very low confidence.",
      created_at: "2026-12-24T10:00:00Z",
    },
    {
      id: "mem_3",
      type: "episodic",
      source: "media:shot.png",
      provenance: "media_summary",
      confidence: 0.85,
      content: "Photo showed a sunrise over the mountains.",
      created_at: "2026-12-23T10:00:00Z",
    },
  ];
  const res = buildRecallPreview(items, "strict approval gates", { minConfidence: 0.3, nowMs });
  assert.equal(res.accepted.length, 1);
  assert.equal(res.accepted[0].id, "mem_1");
  assert.equal(res.accepted[0].reason, "accepted");
  assert.equal(res.gated_out_items.length, 2);
  const byId = Object.fromEntries(res.gated_out_items.map((r) => [r.id, r]));
  assert.equal(byId.mem_2.reason, "confidence_below_threshold");
  assert.equal(byId.mem_3.reason, "coverage_below_threshold");
});

test("buildRecallPreview handles stopword-only queries honestly", () => {
  const res = buildRecallPreview(
    [{ id: "m1", content: "hello world", confidence: 0.9 }],
    "the and of",
    { minConfidence: 0.3 }
  );
  assert.equal(res.reason, "query_only_stopwords");
  assert.equal(res.accepted.length, 0);
  assert.equal(res.gated_out_items.length, 1);
  assert.equal(res.gated_out_items[0].reason, "query_only_stopwords");
});

test("parseSseBuffer splits complete events and keeps remainder", () => {
  const raw =
    "event: start\ndata: {\"ok\":true}\n\n" +
    "event: delta\ndata: {\"text\":\"Hi \"}\n\n" +
    "event: delta\ndata: {\"text\":\"par";
  const parsed = parseSseBuffer(raw);
  assert.equal(parsed.events.length, 2);
  assert.equal(parsed.events[0].event, "start");
  assert.equal(JSON.parse(parsed.events[0].data).ok, true);
  assert.equal(parsed.events[1].event, "delta");
  assert.equal(JSON.parse(parsed.events[1].data).text, "Hi ");
  assert.equal(parsed.remainder, "event: delta\ndata: {\"text\":\"par");
});

test("extractDeltaTextFromSsePayload extracts string and part-array deltas", () => {
  assert.equal(extractDeltaTextFromSsePayload({ choices: [{ delta: { content: "hello" } }] }), "hello");
  assert.equal(
    extractDeltaTextFromSsePayload({
      choices: [{ delta: { content: [{ type: "text", text: "world" }, "!" ] } }],
    }),
    "world!"
  );
  assert.equal(extractDeltaTextFromSsePayload({ choices: [{ delta: {} }] }), "");
});

test("isSafeMarkdownUrl blocks dangerous schemes and accepts http/https", () => {
  assert.equal(isSafeMarkdownUrl("https://example.com/docs"), true);
  assert.equal(isSafeMarkdownUrl("http://localhost:3000"), true);
  assert.equal(isSafeMarkdownUrl("javascript:alert(1)"), false);
  assert.equal(isSafeMarkdownUrl("data:text/html,<script>alert(1)</script>"), false);
  assert.equal(isSafeMarkdownUrl("vbscript:msgbox(1)"), false);
});

test("formatChatExportMarkdown produces readable Markdown transcript", () => {
  const md = formatChatExportMarkdown("Daily Check", [
    { role: "user", content: "Hello Sage", created_at: "2026-12-24T12:00:00Z" },
    { role: "assistant", content: "**Notice.** Standing by.", provider: "mock", model: "mock-sage-v1" },
  ]);
  assert.match(md, /^# Daily Check/);
  assert.match(md, /## You/);
  assert.match(md, /## Great Sage \(mock \/ mock-sage-v1\)/);
  assert.match(md, /\*\*Notice\.\*\*/);
});

test("TINY_HEALTHCHECK_PNG_DATA_URL is a valid PNG binary", () => {
  assert.ok(TINY_HEALTHCHECK_PNG_DATA_URL.startsWith("data:image/png;base64,"));
  const buf = Buffer.from(TINY_HEALTHCHECK_PNG_BASE64, "base64");
  assert.deepEqual(Array.from(buf.subarray(0, 8)), [137, 80, 78, 71, 13, 10, 26, 10]);
  assert.ok(buf.length > 40 && buf.length < 256);
});

test("classifyModelCapabilities tags free and vision models deterministically", () => {
  assert.deepEqual(classifyModelCapabilities("openrouter", "nvidia/nemotron-3.5-super-vl:free"), {
    is_free: true,
    is_vision: true,
  });
  assert.deepEqual(classifyModelCapabilities("nim", "google/gemma-4-31b-it"), {
    is_free: false,
    is_vision: true,
  });
  assert.deepEqual(classifyModelCapabilities("openrouter", "meta-llama/llama-3.3-70b-instruct:free"), {
    is_free: true,
    is_vision: false,
  });
  assert.deepEqual(classifyModelCapabilities("mock", "mock-sage-v1"), {
    is_free: true,
    is_vision: false,
  });
});

test("buildPlanRiskSummary computes risk counts, policy split, and workspace scope", () => {
  const summary = buildPlanRiskSummary({
    workspace_root: "/app/demo",
    steps: [
      { tool_id: "filesystem.list", risk_estimate: "safe" },
      { tool_id: "filesystem.read", risk_estimate: "low" },
      { tool_id: "filesystem.write", risk_estimate: "medium" },
      { tool_id: "shell.execute", risk_estimate: "high" },
    ],
  });
  assert.equal(summary.total_steps, 4);
  assert.deepEqual(summary.by_risk, { safe: 1, low: 1, medium: 1, high: 1 });
  assert.equal(summary.allow_count, 2);
  assert.equal(summary.ask_required_count, 2);
  assert.equal(summary.workspace_scope, "/app/demo");
  assert.deepEqual(summary.unique_tools, ["filesystem.list", "filesystem.read", "filesystem.write", "shell.execute"]);
});

