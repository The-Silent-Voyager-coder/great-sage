/**
 * Pure helpers for Great Sage Stage 1.5 chat upgrades:
 * - Ordered live vision fallback candidate selection (never silent mock)
 * - Transient error classification for multimodal failover
 * - Opt-in coverage-gated Memory recall context formatting
 * - Approval-gated photo/video summary preview builder (with secret redaction)
 */
import { hashChunk, scanAndRedactSecrets } from "./doc-ingest.mjs";
import { recallMemories } from "./raphael-gates.mjs";

export const VISION_FALLBACK_ORDER = Object.freeze([
  { provider: "nim", model: "nvidia/nemotron-3.5-super-vl-120b-a12b" },
  { provider: "openrouter", model: "nvidia/nemotron-3.5-super-vl:free" },
  { provider: "openrouter", model: "google/gemma-4-31b-it:free" },
  { provider: "openrouter", model: "google/gemma-4-26b-a4b-it:free" },
  { provider: "openai", model: null },
  { provider: "anthropic", model: null },
  { provider: "gemini", model: null },
  { provider: "mistral", model: "pixtral-large-latest" },
]);

export const MAX_VISION_FALLBACK_ATTEMPTS = 5;
export const MAX_CHAT_RECALL_ITEMS = 5;
export const MAX_CHAT_RECALL_CHARS = 1600;
export const MAX_MEDIA_SUMMARY_CHARS = 4000;

/**
 * Classifies whether an upstream vision failure is transient/capacity-related
 * and worth trying the next live vision candidate.
 */
export function isTransientVisionError(message) {
  const msg = String(message || "");
  if (!msg) return false;
  if (/invalid api key|incorrect api key|unauthorized|api_key_invalid|http 401\b|http 403\b/i.test(msg)) {
    return false;
  }
  if (/content safety screening is temporarily unavailable/i.test(msg)) return true;
  if (/temporarily rate-limited/i.test(msg)) return true;
  if (/http (?:408|429|500|502|503|504)\b/i.test(msg)) return true;
  if (/timed? ?out|aborted due to timeout|econnreset|fetch failed|overloaded|service unavailable/i.test(msg)) {
    return true;
  }
  return false;
}

/**
 * Builds an ordered, deduplicated list of configured LIVE vision candidates.
 * Strictly excludes the offline "mock" provider.
 */
export function buildVisionFallbackCandidates({
  primaryProvider,
  primaryModel,
  getSpec,
  isConfigured,
  getModel,
  allowFallback = true,
  maxAttempts = MAX_VISION_FALLBACK_ATTEMPTS,
}) {
  const seen = new Set();
  const candidates = [];

  function push(providerId, modelOverride) {
    if (!providerId || providerId === "mock") return;
    const spec = getSpec(providerId);
    if (!spec || spec.kind === "mock" || !isConfigured(spec)) return;
    const model = String(modelOverride || getModel(spec) || spec.defaultModel || "").trim();
    if (!model) return;
    const key = `${providerId}::${model}`;
    if (seen.has(key)) return;
    seen.add(key);
    candidates.push({ provider: providerId, model, label: spec.label || providerId });
  }

  push(primaryProvider, primaryModel);
  if (!allowFallback) return candidates;

  for (const entry of VISION_FALLBACK_ORDER) {
    if (candidates.length >= Math.max(1, maxAttempts)) break;
    push(entry.provider, entry.model);
  }
  return candidates.slice(0, Math.max(1, maxAttempts));
}

/**
 * Builds a concise, read-only Memory context block for Chat using Great Sage's
 * existing deterministic coverage-gated recall formula.
 */
export function buildMemoryRecallBlock(activeMemories, query, options = {}) {
  const maxItems = Math.max(1, Math.min(10, Math.floor(Number(options.maxItems) || MAX_CHAT_RECALL_ITEMS)));
  const maxTotalChars = Math.max(200, Math.min(4000, Math.floor(Number(options.maxTotalChars) || MAX_CHAT_RECALL_CHARS)));
  const recalled = recallMemories(activeMemories, query, {
    minConfidence: options.minConfidence ?? 0.3,
    minCoverage: options.minCoverage,
    nowMs: options.nowMs,
  });

  if (!recalled.results.length) {
    return {
      block: "",
      entries: [],
      gated_out: recalled.gated_out || 0,
      reason: recalled.reason || "no_matches",
    };
  }

  const entries = [];
  const lines = [];
  let usedChars = 0;

  for (const row of recalled.results.slice(0, maxItems)) {
    const mem = row?.item || row;
    const clean = String(mem?.content || "").replace(/\s+/g, " ").trim();
    if (!clean) continue;
    const remaining = maxTotalChars - usedChars;
    if (remaining < 40) break;
    const snippet = clean.length > remaining ? `${clean.slice(0, Math.max(0, remaining - 1))}…` : clean;
    usedChars += snippet.length;
    const source = String(mem?.source || "memory").slice(0, 120);
    const type = String(mem?.type || "long_term").slice(0, 32);
    const conf = Number(mem?.confidence ?? 0);
    entries.push({
      id: mem?.id,
      source,
      type,
      score: Number(Number(row?.score || 0).toFixed(3)),
      confidence: Number(conf.toFixed(2)),
      excerpt: snippet.slice(0, 140) + (snippet.length > 140 ? "…" : ""),
    });
    lines.push(`- [${type} · source: ${source} · confidence: ${conf.toFixed(2)}] ${snippet}`);
  }

  if (!entries.length) {
    return { block: "", entries: [], gated_out: recalled.gated_out || 0, reason: "no_matches" };
  }

  const block = [
    "RELEVANT SAVED MEMORY (read-only context opted in by operator for this turn; cite source if referenced; do not invent memories beyond these entries):",
    ...lines,
  ].join("\n");

  return {
    block,
    entries,
    gated_out: recalled.gated_out || 0,
    reason: null,
  };
}

/**
 * Prepares an approval-gated preview for saving a photo/video summary to Memory.
 * Redacts detected secrets and strips all raw image/video data.
 */
export function buildMediaSummaryPreview({
  summary,
  mediaMeta = [],
  type = "episodic",
  confidence = 0.8,
  sourceLabel = "",
  existingMemories = [],
}) {
  const rawSummary = typeof summary === "string" ? summary.trim() : "";
  if (!rawSummary) {
    return { ok: false, error: "summary text must not be empty" };
  }
  const bounded = rawSummary.slice(0, MAX_MEDIA_SUMMARY_CHARS);
  const scan = scanAndRedactSecrets(bounded, { redact: true });
  const safeContent = scan.text.trim();
  if (!safeContent) {
    return { ok: false, error: "summary text is empty after redaction" };
  }

  const safeType = type === "semantic" ? "semantic" : "episodic";
  const safeConfidence = Number.isFinite(Number(confidence))
    ? Math.min(1, Math.max(0, Number(Number(confidence).toFixed(2))))
    : 0.8;

  const cleanMedia = (Array.isArray(mediaMeta) ? mediaMeta : [])
    .slice(0, 6)
    .filter((m) => m && typeof m === "object")
    .map((m) => ({
      kind: m.kind === "video" ? "video" : "image",
      name: String(m.name || "media").replace(/[^A-Za-z0-9._\- ]/g, "_").slice(0, 120),
      frame_count: Math.max(1, Math.min(12, Math.round(Number(m.frame_count) || 1))),
      duration_sec: Number.isFinite(Number(m.duration_sec)) ? Number(Number(m.duration_sec).toFixed(1)) : null,
      width: Number.isFinite(Number(m.width)) ? Math.round(Number(m.width)) : null,
      height: Number.isFinite(Number(m.height)) ? Math.round(Number(m.height)) : null,
    }));

  const defaultSource = cleanMedia.length
    ? `media:${cleanMedia.map((m) => m.name).join(",")}`.slice(0, 160)
    : "media:summary";
  const source = typeof sourceLabel === "string" && sourceLabel.trim()
    ? sourceLabel.trim().slice(0, 160)
    : defaultSource;

  const contentHash = hashChunk(safeContent);
  const duplicate = (Array.isArray(existingMemories) ? existingMemories : []).some(
    (m) => m && !m.deleted && m.metadata?.content_hash === contentHash
  );

  return {
    ok: true,
    preview: {
      content: safeContent,
      type: safeType,
      provenance: "media_summary",
      source,
      confidence: safeConfidence,
      secret_warnings: scan.hits,
      redacted: scan.hits > 0,
      content_hash: contentHash,
      short_hash: contentHash.slice(0, 12),
      duplicate,
      truncated: rawSummary.length > MAX_MEDIA_SUMMARY_CHARS,
      media: cleanMedia,
    },
  };
}
