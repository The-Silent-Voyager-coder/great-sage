/**
 * Dynamic tool router & context budget optimizer.
 * Keeps LLM prompt windows lean by selecting only the top matching tools per prompt
 * instead of dumping every registered tool definition into each call.
 */

const CATEGORY_HINTS = Object.freeze({
  filesystem: ["file", "files", "folder", "dir", "directory", "path", "read", "write", "mkdir", "hash", "sha256", "checksum", "tree", "stat", "search", "grep", "code"],
  system: ["system", "os", "cpu", "ram", "memory", "disk", "storage", "uptime", "gpu", "cuda", "hardware", "env", "environment"],
  process: ["process", "pid", "port", "ports", "listening", "running", "tasklist"],
  shell: ["shell", "command", "terminal", "exec", "execute", "binary", "which", "cli"],
  git: ["git", "commit", "diff", "branch", "branches", "blame", "log", "repo", "repository", "status", "history"],
  network: ["web", "url", "http", "https", "fetch", "webfetch", "dns", "domain", "search", "research", "online", "article", "page", "markdown"],
  vision: ["vision", "screen", "screenshot", "frame", "ocr", "image", "capture", "locate", "ground", "moondream", "box", "coordinates", "compare"],
  voice: ["voice", "mic", "microphone", "audio", "stt", "tts", "speak", "transcribe", "listen", "wake", "whisper", "kokoro"],
  memory: ["memory", "memories", "remember", "recall", "digest", "forget", "fact", "provenance"],
  planning: ["plan", "plans", "planning", "step", "steps", "graph", "dependency", "draft", "roadmap"],
  skills: ["skill", "skills", "procedure", "workflow", "evaluate", "rollback", "propose"],
  analysis: ["analyze", "analysis", "forecast", "pert", "estimate", "json", "validate", "regex", "diff", "math", "calc", "calculate", "arithmetic", "sum", "number"],
  browser_gui: ["browser", "chrome", "open", "click", "gui", "window", "desktop", "screenshot"],
  integrations: ["telegram", "message", "chat", "homeassistant", "ha", "light", "lights", "sensor", "switch", "smart"],
});

const CORE_ANCHOR_IDS = ["system.info", "filesystem.list"];

export function compactToolDescriptor(tool) {
  return {
    id: tool.id,
    risk: tool.risk_level || "low",
    desc: tool.description || tool.name || "",
  };
}

export function estimateTokens(text) {
  return Math.max(1, Math.ceil(String(text || "").length / 4));
}

export function estimateCatalogTokens(tools) {
  const compact = (Array.isArray(tools) ? tools : []).map(compactToolDescriptor);
  return estimateTokens(JSON.stringify(compact));
}

function tokenize(text) {
  return String(text || "")
    .toLowerCase()
    .replace(/[^a-z0-9_.\-\s]/g, " ")
    .split(/\s+/)
    .filter((t) => t.length >= 2);
}

/**
 * Selects up to `maxTools` relevant tools for a user prompt to minimize context usage.
 */
export function selectToolsForPrompt(tools, prompt, options = {}) {
  const all = (Array.isArray(tools) ? tools : []).filter((t) => t && t.risk_level !== "critical");
  const maxTools = Math.max(2, Math.min(20, Math.round(Number(options.maxTools) || 8)));
  const includeCore = options.includeCore !== false;

  const tokens = tokenize(prompt);
  const tokenSet = new Set(tokens);
  const matchedCategories = new Map();

  for (const [category, words] of Object.entries(CATEGORY_HINTS)) {
    let hits = 0;
    for (const w of words) {
      if (tokenSet.has(w)) hits += 1;
    }
    if (hits > 0) matchedCategories.set(category, hits);
  }

  const scored = all.map((tool) => {
    let score = 0;
    const catHits = matchedCategories.get(tool.category) || 0;
    score += catHits * 3;

    const idParts = String(tool.id || "").toLowerCase().split(".");
    for (const part of idParts) {
      if (tokenSet.has(part)) score += 6;
    }

    const haystack = `${tool.name || ""} ${tool.description || ""}`.toLowerCase();
    for (const tok of tokenSet) {
      if (haystack.includes(tok)) score += 2;
    }

    if (includeCore && CORE_ANCHOR_IDS.includes(tool.id)) {
      score += 0.5;
    }

    // Prefer lower-risk tools on tie-breaks so safe reads surface first
    const riskBonus = tool.risk_level === "safe" ? 0.3 : tool.risk_level === "low" ? 0.2 : 0;
    return { tool, score: score + riskBonus, rawScore: score };
  });

  scored.sort((a, b) => {
    if (b.score !== a.score) return b.score - a.score;
    return String(a.tool.id).localeCompare(String(b.tool.id));
  });

  let picked;
  if (tokens.length === 0) {
    picked = scored.filter((s) => s.tool.risk_level === "safe" || CORE_ANCHOR_IDS.includes(s.tool.id)).slice(0, maxTools);
  } else {
    const positive = scored.filter((s) => s.rawScore >= 1.5);
    picked = positive.slice(0, maxTools);
    if (picked.length < Math.min(2, maxTools) && includeCore) {
      const seen = new Set(picked.map((p) => p.tool.id));
      for (const id of CORE_ANCHOR_IDS) {
        if (picked.length >= maxTools) break;
        const found = scored.find((s) => s.tool.id === id);
        if (found && !seen.has(id)) {
          picked.push(found);
          seen.add(id);
        }
      }
    }
  }

  const selected = picked.map((p) => compactToolDescriptor(p.tool));
  const fullTokens = estimateCatalogTokens(all);
  const selectedTokens = selected.length ? estimateTokens(JSON.stringify(selected)) : 0;
  const tokensSaved = Math.max(0, fullTokens - selectedTokens);
  const savingsPct = fullTokens > 0 ? Number(((tokensSaved / fullTokens) * 100).toFixed(1)) : 0;

  return {
    prompt: String(prompt || "").slice(0, 300),
    total_available: all.length,
    max_tools: maxTools,
    selected_count: selected.length,
    matched_categories: Array.from(matchedCategories.keys()),
    all_tools_est_tokens: fullTokens,
    selected_est_tokens: selectedTokens,
    tokens_saved: tokensSaved,
    savings_pct: savingsPct,
    selected,
  };
}
