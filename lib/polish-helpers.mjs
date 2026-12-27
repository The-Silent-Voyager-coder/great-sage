/**
 * Pure helpers for Great Sage Observatory polish upgrades:
 * - Recall simulator preview with explicit gating reasons
 * - SSE stream parsing & OpenAI delta text extraction
 * - Tiny valid 16x16 PNG fixture for live vision health checks
 * - Safe URL validation for Markdown links
 */
import { extractRecallTerms } from "./raphael-gates.mjs";

export const TINY_HEALTHCHECK_PNG_BASE64 =
  "iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAIAAACQkWg2AAAAFklEQVR4nGM4sSKBJMQwqmFUw/DVAAAUudAQw8k/vgAAAABJRU5ErkJggg==";

export const TINY_HEALTHCHECK_PNG_DATA_URL = `data:image/png;base64,${TINY_HEALTHCHECK_PNG_BASE64}`;

function clamp01(value, fallback = 0) {
  const n = Number(value);
  if (!Number.isFinite(n)) return fallback;
  return Math.max(0, Math.min(1, n));
}

/**
 * Evaluates all active memories against the deterministic coverage-gated recall
 * formula and returns both accepted entries and gated-out entries with explicit
 * reasons (never exposing raw secret content).
 */
export function buildRecallPreview(items, query, options = {}) {
  const rawQuery = typeof query === "string" ? query.trim() : "";
  const nowMs = Number.isFinite(options.nowMs) ? options.nowMs : Date.now();
  const minConfidence = options.minConfidence !== undefined ? clamp01(options.minConfidence, 0.3) : 0.3;
  const queryTerms = extractRecallTerms(rawQuery);
  const minCoverage = options.minCoverage !== undefined
    ? clamp01(options.minCoverage, queryTerms.length <= 1 ? 1.0 : 0.5)
    : (queryTerms.length <= 1 ? 1.0 : 0.5);
  const list = Array.isArray(items) ? items : [];

  if (!queryTerms.length) {
    const reason = rawQuery ? "query_only_stopwords" : "empty_query";
    return {
      query: rawQuery,
      query_terms: [],
      min_coverage: Number(minCoverage.toFixed(2)),
      min_confidence: Number(minConfidence.toFixed(2)),
      reason,
      accepted: [],
      gated_out_items: list.slice(0, 60).map((item) => ({
        id: item.id,
        type: item.type || "long_term",
        source: String(item.source || "memory").slice(0, 120),
        provenance: String(item.provenance || "user_explicit").slice(0, 120),
        confidence: Number(clamp01(item.confidence, 0).toFixed(2)),
        coverage: 0,
        score: 0,
        matched_terms: [],
        reason,
        excerpt: String(item.content || "").replace(/\s+/g, " ").trim().slice(0, 96),
      })),
      total_evaluated: list.length,
    };
  }

  const accepted = [];
  const gatedOutItems = [];

  for (const item of list) {
    const confidence = clamp01(item?.confidence, 0);
    const haystack = `${item?.content || ""} ${item?.source || ""} ${item?.provenance || ""}`.toLowerCase();
    const matched = queryTerms.filter((term) => haystack.includes(term));
    const coverage = matched.length / queryTerms.length;
    const createdMs = Date.parse(item?.created_at || "");
    const ageDays = Number.isFinite(createdMs) ? Math.max(0, (nowMs - createdMs) / 86_400_000) : 0;
    const recency = 1 / (1 + ageDays);
    const score = 0.5 * coverage + 0.3 * confidence + 0.2 * recency;
    const cleanExcerpt = String(item?.content || "").replace(/\s+/g, " ").trim();
    const summaryRow = {
      id: item?.id,
      type: item?.type || "long_term",
      source: String(item?.source || "memory").slice(0, 120),
      provenance: String(item?.provenance || "user_explicit").slice(0, 120),
      confidence: Number(confidence.toFixed(2)),
      coverage: Number(coverage.toFixed(2)),
      recency: Number(recency.toFixed(2)),
      score: Number(score.toFixed(3)),
      matched_terms: matched,
      excerpt: cleanExcerpt.length > 110 ? `${cleanExcerpt.slice(0, 109)}…` : cleanExcerpt,
    };

    if (confidence < minConfidence) {
      gatedOutItems.push({ ...summaryRow, reason: "confidence_below_threshold" });
    } else if (coverage < minCoverage) {
      gatedOutItems.push({ ...summaryRow, reason: "coverage_below_threshold" });
    } else {
      accepted.push({
        ...summaryRow,
        reason: "accepted",
        match_reason: `lexical coverage ${matched.length}/${queryTerms.length} (${matched.join(", ")})`,
      });
    }
  }

  accepted.sort((a, b) => b.score - a.score);
  gatedOutItems.sort((a, b) => b.coverage - a.coverage || b.confidence - a.confidence);

  return {
    query: rawQuery,
    query_terms: queryTerms,
    min_coverage: Number(minCoverage.toFixed(2)),
    min_confidence: Number(minConfidence.toFixed(2)),
    reason: null,
    accepted,
    gated_out_items: gatedOutItems.slice(0, 60),
    total_evaluated: list.length,
  };
}

/**
 * Extracts incremental text from an OpenAI-compatible SSE JSON payload.
 */
export function extractDeltaTextFromSsePayload(payload) {
  if (!payload || typeof payload !== "object") return "";
  const delta = payload?.choices?.[0]?.delta;
  if (!delta || typeof delta !== "object") return "";
  if (typeof delta.content === "string") return delta.content;
  if (Array.isArray(delta.content)) {
    return delta.content
      .map((part) => (typeof part === "string" ? part : part?.type === "text" && typeof part.text === "string" ? part.text : ""))
      .join("");
  }
  return "";
}

/**
 * Splits a raw SSE stream chunk buffer into complete `data:` / event records
 * and returns the trailing partial remainder.
 */
export function parseSseBuffer(buffer) {
  const normalized = String(buffer || "").replace(/\r\n/g, "\n");
  const blocks = normalized.split("\n\n");
  const remainder = blocks.pop() || "";
  const events = [];
  for (const block of blocks) {
    if (!block.trim()) continue;
    let event = "message";
    const dataLines = [];
    for (const line of block.split("\n")) {
      if (!line || line.startsWith(":")) continue;
      if (line.startsWith("event:")) {
        event = line.slice(6).trim() || "message";
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trimStart());
      }
    }
    if (dataLines.length) {
      events.push({ event, data: dataLines.join("\n") });
    }
  }
  return { events, remainder };
}

/**
 * Strictly allows only http(s) URLs for Markdown links.
 */
export function isSafeMarkdownUrl(rawUrl) {
  const value = String(rawUrl || "").trim();
  if (!/^https?:\/\/[^\s<>"'`]+$/i.test(value)) return false;
  try {
    const parsed = new URL(value);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}

/**
 * Formats a chat session into a clean Markdown document for export.
 */
export function formatChatExportMarkdown(title, messages = []) {
  const safeTitle = String(title || "Great Sage Conversation").trim() || "Great Sage Conversation";
  const lines = [`# ${safeTitle}`, ""];
  for (const msg of Array.isArray(messages) ? messages : []) {
    if (!msg || typeof msg !== "object") continue;
    const role = msg.role === "user" ? "You" : "Great Sage";
    const meta = [];
    if (msg.created_at) meta.push(String(msg.created_at));
    if (msg.role !== "user" && msg.provider) {
      meta.push(`${msg.provider}${msg.model ? ` / ${msg.model}` : ""}`);
    }
    lines.push(`## ${role}${meta.length ? ` (${meta.join(" · ")})` : ""}`, "");
    if (Array.isArray(msg.attachments) && msg.attachments.length) {
      lines.push(`_Attachments: ${msg.attachments.map((a) => a.name || "file").join(", ")}_`, "");
    }
    if (Array.isArray(msg.media) && msg.media.length) {
      lines.push(`_Media: ${msg.media.map((m) => m.name || m.kind || "media").join(", ")}_`, "");
    }
    lines.push(String(msg.content || "").trim(), "");
    if (msg.fallback_note) lines.push(`> ${msg.fallback_note}`, "");
  }
  return lines.join("\n").trim() + "\n";
}

const VISION_MODEL_PATTERN = /(^|[^a-z])(vl|vision|pixtral|llava|moondream|gemini|gpt-4o|gpt-4\.1|gpt-5|claude-3|claude-4|gemma-3|gemma-4|llama-4|omni|multimodal|qwen[\d._-]*vl|nemotron[\d._-]*vl)([^a-z]|$)/i;

/**
 * Deterministic heuristic capability flags for instant zero-latency filtering
 * across 460+ live models (honestly labeled as heuristics, not live probes).
 */
export function classifyModelCapabilities(providerId, modelId) {
  const pid = String(providerId || "").trim().toLowerCase();
  const mid = String(modelId || "").trim().toLowerCase();
  const isFree = pid === "mock"
    || mid.endsWith(":free")
    || mid.includes("/free")
    || /(^|[:/_-])free($|[:/_-])/i.test(mid);
  const isVision = pid !== "mock" && VISION_MODEL_PATTERN.test(mid);
  return { is_free: Boolean(isFree), is_vision: Boolean(isVision) };
}

/**
 * Read-only pre-approval risk & step summary for a plan.
 * Never alters or bypasses approval gates.
 */
export function buildPlanRiskSummary(plan) {
  const steps = Array.isArray(plan?.steps) ? plan.steps : [];
  const byRisk = { safe: 0, low: 0, medium: 0, high: 0 };
  const tools = new Set();
  let askRequired = 0;

  for (const step of steps) {
    const rawRisk = String(step?.risk_estimate || step?.risk_level || "low").toLowerCase();
    const risk = rawRisk === "safe" || rawRisk === "low" || rawRisk === "medium" || rawRisk === "high"
      ? rawRisk
      : "medium";
    byRisk[risk] += 1;
    if (risk === "medium" || risk === "high") askRequired += 1;
    if (step?.tool_id) tools.add(String(step.tool_id));
  }

  return {
    total_steps: steps.length,
    by_risk: byRisk,
    allow_count: byRisk.safe + byRisk.low,
    ask_required_count: askRequired,
    unique_tools: Array.from(tools),
    workspace_scope: plan?.workspace_root || "default workspace",
  };
}

