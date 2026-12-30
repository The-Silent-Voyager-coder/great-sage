import assert from "node:assert/strict";
import test from "node:test";
import {
  buildMediaSummaryPreview,
  buildMemoryRecallBlock,
  buildVisionFallbackCandidates,
  isTransientVisionError,
} from "../lib/chat-upgrades.mjs";
import { getProviderSpec } from "../lib/providers.mjs";

test("isTransientVisionError distinguishes temporary outages from auth/config errors", () => {
  assert.equal(isTransientVisionError("HTTP 503: content safety screening is temporarily unavailable"), true);
  assert.equal(isTransientVisionError("HTTP 429: temporarily rate-limited upstream"), true);
  assert.equal(isTransientVisionError("The operation was aborted due to timeout"), true);
  assert.equal(isTransientVisionError("HTTP 502: Bad Gateway"), true);
  assert.equal(isTransientVisionError("HTTP 401: invalid api key"), false);
  assert.equal(isTransientVisionError("HTTP 403: forbidden"), false);
  assert.equal(isTransientVisionError("API_KEY_INVALID"), false);
});

test("buildVisionFallbackCandidates orders live vision models, excludes mock, and honors allowFallback", () => {
  const configured = new Set(["nim", "openrouter", "openai"]);
  const mockGetModel = (spec) => spec.defaultModel;
  const chain = buildVisionFallbackCandidates({
    primaryProvider: "nim",
    primaryModel: "nvidia/nemotron-3.5-super-vl-120b-a12b",
    getSpec: getProviderSpec,
    isConfigured: (s) => configured.has(s.id),
    getModel: mockGetModel,
    allowFallback: true,
  });

  assert.ok(chain.length >= 4);
  assert.equal(chain[0].provider, "nim");
  assert.equal(chain[1].provider, "openrouter");
  assert.ok(chain.some((c) => c.model === "google/gemma-4-31b-it:free"));
  assert.ok(chain.some((c) => c.provider === "openai"));
  assert.equal(chain.some((c) => c.provider === "mock"), false);

  const uniqueKeys = new Set(chain.map((c) => `${c.provider}::${c.model}`));
  assert.equal(uniqueKeys.size, chain.length);

  const pinned = buildVisionFallbackCandidates({
    primaryProvider: "nim",
    primaryModel: "nvidia/nemotron-3.5-super-vl-120b-a12b",
    getSpec: getProviderSpec,
    isConfigured: (s) => configured.has(s.id),
    getModel: mockGetModel,
    allowFallback: false,
  });
  assert.equal(pinned.length, 1);
  assert.equal(pinned[0].provider, "nim");
});

test("buildMemoryRecallBlock gates low-confidence entries and formats concise read-only attribution", () => {
  const nowMs = Date.UTC(2026, 11, 24, 12, 0, 0);
  const items = [
    {
      id: "mem_1",
      type: "semantic",
      source: "docs/MEMORY.md",
      provenance: "document",
      content: "Observatory uses coverage-gated recall with confidence thresholds.",
      confidence: 0.9,
      created_at: new Date(nowMs - 86_400_000).toISOString(),
    },
    {
      id: "mem_2",
      type: "working",
      source: "scratch",
      provenance: "user_explicit",
      content: "Observatory recall scratch note with low confidence.",
      confidence: 0.1,
      created_at: new Date(nowMs).toISOString(),
    },
    {
      id: "mem_3",
      type: "long_term",
      source: "dashboard",
      provenance: "user_explicit",
      content: "Completely unrelated grocery item reminder for apples.",
      confidence: 0.95,
      created_at: new Date(nowMs).toISOString(),
    },
  ];

  const hit = buildMemoryRecallBlock(items, "how does observatory recall work", { nowMs });
  assert.equal(hit.entries.length, 1);
  assert.equal(hit.entries[0].id, "mem_1");
  assert.equal(hit.entries[0].source, "docs/MEMORY.md");
  assert.ok(hit.block.includes("RELEVANT SAVED MEMORY"));
  assert.equal(hit.block.includes("apples"), false);
  assert.ok(hit.gated_out >= 1);

  const stopOnly = buildMemoryRecallBlock(items, "what is the", { nowMs });
  assert.equal(stopOnly.entries.length, 0);
  assert.equal(stopOnly.block, "");
  assert.equal(stopOnly.reason, "query_only_stopwords");
});

test("buildMediaSummaryPreview redacts secrets, validates input, detects duplicates, and strips raw data", () => {
  assert.equal(buildMediaSummaryPreview({ summary: "   " }).ok, false);

  const first = buildMediaSummaryPreview({
    summary: "Whiteboard diagram showing API token api_key=sk-1234567890abcdef1234 for staging.",
    mediaMeta: [{ kind: "image", name: "board.png", width: 1280, height: 720, data_url: "data:image/png;base64,SHOULD_NOT_KEEP" }],
    type: "episodic",
    confidence: 0.85,
  });

  assert.equal(first.ok, true);
  assert.equal(first.preview.redacted, true);
  assert.ok(first.preview.secret_warnings >= 1);
  assert.equal(first.preview.content.includes("sk-1234567890abcdef1234"), false);
  assert.equal(first.preview.content.includes("[REDACTED]"), true);
  assert.equal(JSON.stringify(first.preview).includes("SHOULD_NOT_KEEP"), false);
  assert.equal(first.preview.provenance, "media_summary");
  assert.equal(first.preview.type, "episodic");
  assert.equal(first.preview.duplicate, false);

  const dup = buildMediaSummaryPreview({
    summary: first.preview.content,
    mediaMeta: [{ kind: "image", name: "board.png" }],
    existingMemories: [{ id: "mem_existing", deleted: false, metadata: { content_hash: first.preview.content_hash } }],
  });
  assert.equal(dup.ok, true);
  assert.equal(dup.preview.duplicate, true);
});
