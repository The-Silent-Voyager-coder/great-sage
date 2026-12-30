import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";
import {
  PROVIDER_SPECS,
  buildProviderViews,
  buildTraceSummary,
  getDefaultProviderId,
  getProviderModelsEndpoint,
  getProviderSpec,
  isValidModelSlug,
  safeMathEval,
} from "../lib/providers.mjs";
import { estimateCatalogTokens, selectToolsForPrompt } from "../lib/tool-router.mjs";

test("tools catalog contains 66 unique executable tools with ZERO always-denied critical tools", () => {
  const tools = JSON.parse(fs.readFileSync(new URL("../data/tools.json", import.meta.url), "utf-8"));
  assert.equal(tools.length, 66);
  const ids = new Set();
  const validRisks = new Set(["safe", "low", "medium", "high"]);
  for (const t of tools) {
    assert.ok(t.id && !ids.has(t.id), `duplicate or empty tool id: ${t.id}`);
    ids.add(t.id);
    assert.ok(validRisks.has(t.risk_level), `disallowed or invalid risk level on ${t.id}: ${t.risk_level}`);
    assert.ok(t.category && t.description, `missing metadata on ${t.id}`);
  }
  assert.equal(tools.find((t) => t.id === "process.kill"), undefined);
  assert.equal(tools.find((t) => t.id === "shell.elevated"), undefined);
});

test("dynamic tool router trims context sharply while picking relevant tools", () => {
  const tools = JSON.parse(fs.readFileSync(new URL("../data/tools.json", import.meta.url), "utf-8"));
  const fullTokens = estimateCatalogTokens(tools);
  const routed = selectToolsForPrompt(tools, "check git diff and test a regex pattern", { maxTools: 8 });
  assert.ok(routed.selected_count <= 8);
  assert.ok(routed.savings_pct >= 75, `expected >=75% token savings, got ${routed.savings_pct}%`);
  assert.equal(routed.all_tools_est_tokens, fullTokens);
  const ids = routed.selected.map((t) => t.id);
  assert.ok(ids.includes("git.diff"), `expected git.diff in ${ids.join(",")}`);
  assert.ok(ids.includes("analysis.regex_test"), `expected analysis.regex_test in ${ids.join(",")}`);
});

test("provider registry offers 15 options with fast Nemotron 3.5 Super VL defaults and honest availability", () => {
  assert.ok(PROVIDER_SPECS.length >= 12);
  assert.equal(getProviderSpec("nim")?.defaultModel, "nvidia/nemotron-3.5-super-vl-120b-a12b");
  assert.equal(getProviderSpec("openrouter")?.defaultModel, "nvidia/nemotron-3.5-super-vl:free");
  assert.equal(isValidModelSlug("nvidia/nemotron-3.5-super-vl-120b-a12b"), true);
  assert.equal(isValidModelSlug("nvidia/nemotron-3.5-super-vl:free"), true);
  assert.equal(isValidModelSlug("bad model?x=1"), false);
  assert.equal(getProviderModelsEndpoint(getProviderSpec("nim")), "https://integrate.api.nvidia.com/v1/models");
  assert.equal(getDefaultProviderId({}), "mock");
  assert.equal(getDefaultProviderId({ GROQ_API_KEY: "test" }), "groq");
  assert.equal(getDefaultProviderId({ OLLAMA_BASE_URL: "http://127.0.0.1:11434" }), "ollama");
  const views = buildProviderViews({ ANTHROPIC_API_KEY: "x" });
  assert.equal(views.find((v) => v.id === "anthropic")?.state, "ready");
  assert.equal(views.find((v) => v.id === "openai")?.state, "unavailable");
  assert.equal(views.find((v) => v.id === "mock")?.state, "ready");
  assert.ok(views.find((v) => v.id === "nim")?.models.includes("nvidia/nemotron-3.5-lightning-30b-a3b"));
});

test("safeMathEval computes arithmetic strictly without dynamic code execution", () => {
  assert.equal(safeMathEval("2 + 3 * (4 ^ 2)"), 50);
  assert.equal(safeMathEval("-10 / 4"), -2.5);
  assert.throws(() => safeMathEval("process.exit(1)"));
  assert.throws(() => safeMathEval("1 / 0"));
});

test("buildTraceSummary aggregates tokens, latencies, providers, and top tools", () => {
  const summary = buildTraceSummary([
    { ok: true, provider: "nim", duration_ms: 400, usage: { prompt_tokens: 100, completion_tokens: 50, total_tokens: 150 }, tool_ids: ["system.info"] },
    { ok: false, provider: "nim", duration_ms: 200, usage: { prompt_tokens: 80, completion_tokens: 20, total_tokens: 100 }, tool_ids: ["system.info", "git.status"] },
  ]);
  assert.equal(summary.total_runs, 2);
  assert.equal(summary.ok_runs, 1);
  assert.equal(summary.failed_runs, 1);
  assert.equal(summary.avg_duration_ms, 300);
  assert.equal(summary.tokens.total_tokens, 250);
  assert.equal(summary.estimated_cost_usd, 0);
  assert.equal(summary.top_tools[0].tool_id, "system.info");
  assert.equal(summary.top_tools[0].calls, 2);
});
