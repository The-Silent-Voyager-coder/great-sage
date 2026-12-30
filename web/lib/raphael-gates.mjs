const FRAME_EPSILON = 1e-9;

export const RECALL_STOPWORDS = new Set([
  "a", "an", "and", "are", "as", "at", "be", "by", "can", "did", "do", "does",
  "for", "from", "had", "has", "have", "how", "i", "in", "is", "it", "me",
  "my", "of", "on", "or", "our", "should", "so", "that", "the", "their",
  "them", "then", "there", "these", "this", "to", "us", "was", "we", "were",
  "what", "when", "where", "which", "who", "why", "will", "with", "would",
  "you", "your",
]);

function toFiniteNumber(value) {
  if (typeof value === "number") return Number.isFinite(value) ? value : null;
  if (typeof value === "string" && value.trim() !== "") {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}

/**
 * Validates normalized vision/OCR boxes strictly inside [0, 1].
 * Out-of-frame boxes are dropped with an explicit reason and NEVER clamped.
 */
export function validateNormalizedBoxes(boxes, options = {}) {
  const frameWidth = Math.max(1, Math.min(16384, Math.round(toFiniteNumber(options.frameWidth) ?? 1280)));
  const frameHeight = Math.max(1, Math.min(16384, Math.round(toFiniteNumber(options.frameHeight) ?? 720)));
  const originX = Math.round(toFiniteNumber(options.originX) ?? 0);
  const originY = Math.round(toFiniteNumber(options.originY) ?? 0);
  const maxBoxes = Math.max(1, Math.min(100, Math.round(toFiniteNumber(options.maxBoxes) ?? 50)));

  if (!Array.isArray(boxes)) {
    return {
      accepted: [],
      dropped: [{ index: 0, label: "", reason: "boxes_not_array" }],
      frame: { width: frameWidth, height: frameHeight, origin_x: originX, origin_y: originY },
      clamped: false,
    };
  }

  const accepted = [];
  const dropped = [];

  for (let i = 0; i < Math.min(boxes.length, maxBoxes); i += 1) {
    const raw = boxes[i];
    const label = typeof raw?.label === "string" ? raw.label.trim().slice(0, 120) : `region_${i + 1}`;
    const id = typeof raw?.id === "string" && raw.id.trim() ? raw.id.trim().slice(0, 64) : `box_${i + 1}`;

    if (!raw || typeof raw !== "object") {
      dropped.push({ index: i, id, label, reason: "invalid_box" });
      continue;
    }

    const x = toFiniteNumber(raw.x);
    const y = toFiniteNumber(raw.y);
    const width = toFiniteNumber(raw.width);
    const height = toFiniteNumber(raw.height);

    if (x === null || y === null || width === null || height === null) {
      dropped.push({ index: i, id, label, reason: "invalid_number" });
      continue;
    }
    if (width <= 0 || height <= 0) {
      dropped.push({ index: i, id, label, x, y, width, height, reason: "non_positive_size" });
      continue;
    }
    if (x < -FRAME_EPSILON || y < -FRAME_EPSILON) {
      dropped.push({ index: i, id, label, x, y, width, height, reason: "negative_origin" });
      continue;
    }
    if (x + width > 1 + FRAME_EPSILON) {
      dropped.push({ index: i, id, label, x, y, width, height, reason: "exceeds_frame_x" });
      continue;
    }
    if (y + height > 1 + FRAME_EPSILON) {
      dropped.push({ index: i, id, label, x, y, width, height, reason: "exceeds_frame_y" });
      continue;
    }

    const centerX = Number((x + width / 2).toFixed(6));
    const centerY = Number((y + height / 2).toFixed(6));
    const rawConf = toFiniteNumber(raw.confidence);
    const confidence = rawConf !== null && rawConf >= 0 && rawConf <= 1 ? Number(rawConf.toFixed(4)) : null;

    accepted.push({
      id,
      label,
      x: Number(x.toFixed(6)),
      y: Number(y.toFixed(6)),
      width: Number(width.toFixed(6)),
      height: Number(height.toFixed(6)),
      center_x: centerX,
      center_y: centerY,
      px_x: originX + Math.round(x * frameWidth),
      px_y: originY + Math.round(y * frameHeight),
      px_width: Math.round(width * frameWidth),
      px_height: Math.round(height * frameHeight),
      px_center_x: originX + Math.round(centerX * frameWidth),
      px_center_y: originY + Math.round(centerY * frameHeight),
      confidence,
    });
  }

  return {
    accepted,
    dropped,
    frame: { width: frameWidth, height: frameHeight, origin_x: originX, origin_y: originY },
    clamped: false,
  };
}

export function extractRecallTerms(text) {
  const cleaned = String(text || "")
    .toLowerCase()
    .replace(/[^a-z0-9_.\-\s]/g, " ");
  const seen = new Set();
  const terms = [];
  for (const token of cleaned.split(/\s+/)) {
    if (!token || token.length < 2 || RECALL_STOPWORDS.has(token) || seen.has(token)) continue;
    seen.add(token);
    terms.push(token);
  }
  return terms;
}

/**
 * Deterministic coverage-gated recall matching Great Sage's documented formula:
 * score = 0.5 * relevance + 0.3 * confidence + 0.2 * recency
 * where recency = 1 / (1 + age_days).
 */
export function recallMemories(items, query, options = {}) {
  const nowMs = Number.isFinite(options.nowMs) ? options.nowMs : Date.now();
  const minConfidence = toFiniteNumber(options.minConfidence) ?? 0.3;
  const queryTerms = extractRecallTerms(query);
  const minCoverage = toFiniteNumber(options.minCoverage)
    ?? (queryTerms.length <= 1 ? 1.0 : 0.5);

  const rawList = Array.isArray(items) ? items : [];
  if (!queryTerms.length) {
    return {
      results: [],
      gated_out: rawList.length,
      query_terms: [],
      min_coverage: minCoverage,
      min_confidence: minConfidence,
      reason: String(query || "").trim() ? "query_only_stopwords" : "empty_query",
    };
  }

  const results = [];
  let gatedOut = 0;

  for (const item of rawList) {
    const confidence = Math.max(0, Math.min(1, toFiniteNumber(item?.confidence) ?? 0));
    if (confidence < minConfidence) {
      gatedOut += 1;
      continue;
    }

    const haystack = `${item?.content || ""} ${item?.source || ""} ${item?.provenance || ""}`.toLowerCase();
    const matched = queryTerms.filter((term) => haystack.includes(term));
    const coverage = matched.length / queryTerms.length;

    if (coverage < minCoverage) {
      gatedOut += 1;
      continue;
    }

    const createdMs = Date.parse(item?.created_at || "");
    const ageDays = Number.isFinite(createdMs) ? Math.max(0, (nowMs - createdMs) / 86_400_000) : 0;
    const recency = 1 / (1 + ageDays);
    const relevance = coverage;
    const score = 0.5 * relevance + 0.3 * confidence + 0.2 * recency;

    results.push({
      item,
      score: Number(score.toFixed(4)),
      coverage: Number(coverage.toFixed(4)),
      recency: Number(recency.toFixed(4)),
      matched_terms: matched,
      match_reason: `lexical coverage ${matched.length}/${queryTerms.length} (${matched.join(", ")})`,
    });
  }

  results.sort((a, b) => {
    if (b.score !== a.score) return b.score - a.score;
    return String(b.item?.created_at || "").localeCompare(String(a.item?.created_at || ""));
  });

  return {
    results,
    gated_out: gatedOut,
    query_terms: queryTerms,
    min_coverage: minCoverage,
    min_confidence: minConfidence,
    reason: null,
  };
}

function localDayKey(isoString, timeZone = "UTC") {
  const dt = new Date(isoString);
  if (Number.isNaN(dt.getTime())) return null;
  try {
    const parts = new Intl.DateTimeFormat("en-CA", {
      timeZone,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).formatToParts(dt);
    const y = parts.find((p) => p.type === "year")?.value;
    const m = parts.find((p) => p.type === "month")?.value;
    const d = parts.find((p) => p.type === "day")?.value;
    return y && m && d ? `${y}-${m}-${d}` : null;
  } catch {
    return dt.toISOString().slice(0, 10);
  }
}

function prevDayKey(dayKey) {
  const [y, m, d] = dayKey.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d - 1));
  return dt.toISOString().slice(0, 10);
}

/**
 * Counts consecutive green local-calendar days (mirrors nightly.py contract).
 * Never fabricates missing days.
 */
export function computeStabilityStreak(entries, options = {}) {
  const timeZone = typeof options.timeZone === "string" && options.timeZone.trim()
    ? options.timeZone.trim()
    : "UTC";
  const targetDays = Math.max(1, Math.round(toFiniteNumber(options.targetDays) ?? 30));

  const dayStatus = new Map();
  for (const entry of Array.isArray(entries) ? entries : []) {
    const key = localDayKey(entry?.at || entry?.date, timeZone);
    if (!key) continue;
    const ok = Boolean(entry?.ok);
    const existing = dayStatus.get(key);
    // Any failure on a calendar day keeps that day red.
    dayStatus.set(key, existing === undefined ? ok : (existing && ok));
  }

  const days = Array.from(dayStatus.keys()).sort();
  if (!days.length) {
    return {
      streak_days: 0,
      target_days: targetDays,
      remaining_days: targetDays,
      latest_date: null,
      broken_on: null,
      time_zone: timeZone,
    };
  }

  let cursor = days[days.length - 1];
  let streak = 0;
  let brokenOn = null;
  while (dayStatus.has(cursor)) {
    if (dayStatus.get(cursor) !== true) {
      brokenOn = cursor;
      break;
    }
    streak += 1;
    cursor = prevDayKey(cursor);
  }

  return {
    streak_days: streak,
    target_days: targetDays,
    remaining_days: Math.max(0, targetDays - streak),
    latest_date: days[days.length - 1],
    broken_on: brokenOn,
    time_zone: timeZone,
  };
}

/**
 * Honest 5-gate Raphael readiness snapshot.
 * Never marks local Windows hardware/streak gates complete from a headless container.
 */
export function buildRaphaelStatus({
  nimConfigured = false,
  openrouterConfigured = false,
  ollamaVisionUrl = "",
  toolsCount = 0,
  memoryCount = 0,
} = {}) {
  const visionGroundingConfigured = Boolean(ollamaVisionUrl || openrouterConfigured);
  const gates = [
    {
      id: "eyes",
      name: "Eyes (local VLM grounding)",
      status: "partial",
      scope: "local_windows",
      web_status: "bounds_validator_active",
      evidence: "Strict out-of-frame box drop validator active in web plane; docs record RTX 4050 moondream ~1.7s at 640x400 and 17-call CoC smoke run (2026-12-20).",
      remaining: visionGroundingConfigured
        ? "Run a full vision-only session replay on your local Windows machine with GDI capture."
        : "Configure local OLLAMA_BASE_URL (or OpenRouter vision model) and run a full vision-only session replay on your local Windows machine.",
    },
    {
      id: "always_on_voice",
      name: "Always-on voice",
      status: "verified_local_doc",
      scope: "local_windows",
      web_status: "mock_text_only",
      evidence: "Docs record wake-gated loop + barge-in built and operator mic test passed (peak RMS 852, 2026-12-19).",
      remaining: "Keep running locally in Windows Python runtime (browser container has no microphone daemon).",
    },
    {
      id: "wired_brain",
      name: "Wired brain",
      status: nimConfigured || openrouterConfigured ? "verified" : "partial",
      scope: "web_plane",
      web_status: nimConfigured ? "nim_ready" : openrouterConfigured ? "openrouter_ready" : "mock_only",
      evidence: nimConfigured
        ? `NVIDIA NIM configured server-side across ${toolsCount} cataloged tools behind the policy pipeline.`
        : openrouterConfigured
          ? `OpenRouter configured server-side across ${toolsCount} cataloged tools behind the policy pipeline.`
          : "No live LLM key active in this environment; running deterministic offline mock.",
      remaining: nimConfigured || openrouterConfigured
        ? "None for this gate."
        : "Set NVIDIA_NIM_API_KEY or OPENROUTER_API_KEY in server environment secrets.",
    },
    {
      id: "recall_gating",
      name: "Recall gating",
      status: "verified",
      scope: "web_plane",
      web_status: "active",
      evidence: `Coverage-gated recall active (0.5 relevance + 0.3 confidence + 0.2 recency, stopword filter) over ${memoryCount} live memories.`,
      remaining: "None for this gate.",
    },
    {
      id: "stability_30d",
      name: "30-day stability",
      status: "in_progress",
      scope: "local_windows",
      web_status: "tracked_from_docs",
      evidence: "Day 8/30 scheduled green runs (2026-12-19–2026-12-26 IST) in local stability-log.jsonl. Note: accidental wrong-cwd manual run at 2026-12-25T17:13:13Z logged a false FAIL alongside the passing scheduled run.",
      remaining: "22 more consecutive green local nightly.py runs (and prune wrong-cwd row 13 so nightly.py --check counts 8/30).",
    },
  ];

  const verifiedCount = gates.filter((g) => g.status === "verified" || g.status === "verified_local_doc").length;
  return {
    stage: "Great Sage",
    target_stage: "Raphael",
    verified_gates: verifiedCount,
    total_gates: gates.length,
    promotion_ready: verifiedCount === gates.length,
    honest_note: "Local Windows hardware gates (GDI capture, RTX 4050 replay, mic loop, and 30-day nightly streak) cannot be executed or forged from this headless Linux container.",
    gates,
  };
}
