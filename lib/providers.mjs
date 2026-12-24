/**
 * Multi-provider registry for Great Sage Observatory.
 * Reads API keys exclusively from server-side process.env; never hardcodes secrets.
 */

export const PROVIDER_SPECS = Object.freeze([
  {
    id: "mock",
    label: "Offline Mock",
    className: "MockProvider",
    kind: "mock",
    keyEnv: null,
    modelEnv: null,
    defaultModel: "mock-sage-v1",
    baseUrl: null,
    capabilities: ["chat", "tools"],
  },
  {
    id: "nim",
    label: "NVIDIA NIM",
    className: "NimProvider",
    kind: "openai_compatible",
    keyEnv: "NVIDIA_NIM_API_KEY",
    modelEnv: "NVIDIA_NIM_MODEL",
    defaultModel: "nvidia/nemotron-3.5-super-vl-120b-a12b",
    presetModels: [
      "nvidia/nemotron-3.5-super-vl-120b-a12b",
      "nvidia/nemotron-3.5-lightning-30b-a3b",
    ],
    baseUrl: "https://integrate.api.nvidia.com/v1/chat/completions",
    capabilities: ["chat", "tools"],
  },
  {
    id: "openrouter",
    label: "OpenRouter",
    className: "OpenRouterProvider",
    kind: "openai_compatible",
    keyEnv: "OPENROUTER_API_KEY",
    modelEnv: "OPENROUTER_MODEL",
    defaultModel: "nvidia/nemotron-3.5-super-vl:free",
    presetModels: [
      "nvidia/nemotron-3.5-super-vl:free",
      "nvidia/nemotron-3.5-lightning:free",
      "google/gemma-4-31b-it:free",
      "google/gemma-4-26b-a4b-it:free",
      "openrouter/free",
    ],
    baseUrl: "https://openrouter.ai/api/v1/chat/completions",
    extraHeaders: { "X-Title": "Great Sage Control Plane" },
    capabilities: ["chat", "tools"],
  },
  {
    id: "openai",
    label: "OpenAI",
    className: "OpenAIProvider",
    kind: "openai_compatible",
    keyEnv: "OPENAI_API_KEY",
    modelEnv: "OPENAI_MODEL",
    defaultModel: "gpt-4o-mini",
    baseUrl: "https://api.openai.com/v1/chat/completions",
    capabilities: ["chat", "tools"],
  },
  {
    id: "anthropic",
    label: "Anthropic Claude",
    className: "AnthropicProvider",
    kind: "anthropic",
    keyEnv: "ANTHROPIC_API_KEY",
    modelEnv: "ANTHROPIC_MODEL",
    defaultModel: "claude-3-5-haiku-latest",
    baseUrl: "https://api.anthropic.com/v1/messages",
    capabilities: ["chat", "tools"],
  },
  {
    id: "gemini",
    label: "Google Gemini",
    className: "GeminiProvider",
    kind: "openai_compatible",
    keyEnv: "GEMINI_API_KEY",
    modelEnv: "GEMINI_MODEL",
    defaultModel: "gemini-2.5-flash",
    baseUrl: "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
    capabilities: ["chat", "tools"],
  },
  {
    id: "groq",
    label: "Groq",
    className: "GroqProvider",
    kind: "openai_compatible",
    keyEnv: "GROQ_API_KEY",
    modelEnv: "GROQ_MODEL",
    defaultModel: "llama-3.3-70b-versatile",
    baseUrl: "https://api.groq.com/openai/v1/chat/completions",
    capabilities: ["chat", "tools"],
  },
  {
    id: "deepseek",
    label: "DeepSeek",
    className: "DeepSeekProvider",
    kind: "openai_compatible",
    keyEnv: "DEEPSEEK_API_KEY",
    modelEnv: "DEEPSEEK_MODEL",
    defaultModel: "deepseek-chat",
    baseUrl: "https://api.deepseek.com/chat/completions",
    capabilities: ["chat", "tools"],
  },
  {
    id: "mistral",
    label: "Mistral AI",
    className: "MistralProvider",
    kind: "openai_compatible",
    keyEnv: "MISTRAL_API_KEY",
    modelEnv: "MISTRAL_MODEL",
    defaultModel: "mistral-small-latest",
    baseUrl: "https://api.mistral.ai/v1/chat/completions",
    capabilities: ["chat", "tools"],
  },
  {
    id: "together",
    label: "Together AI",
    className: "TogetherProvider",
    kind: "openai_compatible",
    keyEnv: "TOGETHER_API_KEY",
    modelEnv: "TOGETHER_MODEL",
    defaultModel: "meta-llama/Llama-3.3-70B-Instruct-Turbo",
    baseUrl: "https://api.together.xyz/v1/chat/completions",
    capabilities: ["chat", "tools"],
  },
  {
    id: "xai",
    label: "xAI Grok",
    className: "XAIProvider",
    kind: "openai_compatible",
    keyEnv: "XAI_API_KEY",
    modelEnv: "XAI_MODEL",
    defaultModel: "grok-3-mini",
    baseUrl: "https://api.x.ai/v1/chat/completions",
    capabilities: ["chat", "tools"],
  },
  {
    id: "fireworks",
    label: "Fireworks AI",
    className: "FireworksProvider",
    kind: "openai_compatible",
    keyEnv: "FIREWORKS_API_KEY",
    modelEnv: "FIREWORKS_MODEL",
    defaultModel: "accounts/fireworks/models/llama-v3p3-70b-instruct",
    baseUrl: "https://api.fireworks.ai/inference/v1/chat/completions",
    capabilities: ["chat", "tools"],
  },
  {
    id: "cerebras",
    label: "Cerebras",
    className: "CerebrasProvider",
    kind: "openai_compatible",
    keyEnv: "CEREBRAS_API_KEY",
    modelEnv: "CEREBRAS_MODEL",
    defaultModel: "llama-3.3-70b",
    baseUrl: "https://api.cerebras.ai/v1/chat/completions",
    capabilities: ["chat", "tools"],
  },
  {
    id: "ollama",
    label: "Ollama (Local)",
    className: "OllamaProvider",
    kind: "openai_compatible",
    keyEnv: null,
    urlEnv: "OLLAMA_BASE_URL",
    modelEnv: "OLLAMA_MODEL",
    defaultModel: "llama3.1:8b",
    baseUrl: null,
    capabilities: ["chat", "stream", "tools", "embeddings"],
  },
  {
    id: "custom",
    label: "Custom OpenAI-Compatible",
    className: "CustomOpenAIProvider",
    kind: "openai_compatible",
    keyEnv: "CUSTOM_LLM_API_KEY",
    urlEnv: "CUSTOM_LLM_BASE_URL",
    modelEnv: "CUSTOM_LLM_MODEL",
    defaultModel: "gpt-4o-mini",
    baseUrl: null,
    capabilities: ["chat", "tools"],
  },
]);

export function getProviderSpec(id) {
  return PROVIDER_SPECS.find((p) => p.id === id) || null;
}

export function getProviderModel(spec, env = process.env) {
  if (!spec) return "";
  if (spec.modelEnv && typeof env[spec.modelEnv] === "string" && env[spec.modelEnv].trim()) {
    return env[spec.modelEnv].trim();
  }
  return spec.defaultModel;
}

export function isValidModelSlug(model) {
  if (typeof model !== "string") return false;
  const trimmed = model.trim();
  if (!trimmed || trimmed.length > 120) return false;
  return /^[A-Za-z0-9][A-Za-z0-9_.:/\-]{0,119}$/.test(trimmed);
}

export function getProviderModelsEndpoint(spec, env = process.env) {
  if (!spec || spec.kind === "mock") return null;
  if (spec.kind === "anthropic") {
    return "https://api.anthropic.com/v1/models";
  }
  const chatUrl = getProviderEndpoint(spec, env);
  if (!chatUrl) return null;
  if (!/^https?:\/\//i.test(chatUrl)) return null;
  return chatUrl.replace(/\/chat\/completions$/i, "/models");
}

export function getProviderEndpoint(spec, env = process.env) {
  if (!spec) return null;
  if (spec.urlEnv) {
    const raw = typeof env[spec.urlEnv] === "string" ? env[spec.urlEnv].trim().replace(/\/+$/, "") : "";
    if (!raw) return null;
    if (spec.id === "ollama") {
      return raw.endsWith("/chat/completions") ? raw : `${raw}/v1/chat/completions`;
    }
    return raw.endsWith("/chat/completions") ? raw : `${raw}/chat/completions`;
  }
  return spec.baseUrl;
}

export function isProviderConfigured(spec, env = process.env) {
  if (!spec) return false;
  if (spec.kind === "mock") return true;
  if (spec.urlEnv) {
    return Boolean(getProviderEndpoint(spec, env));
  }
  return Boolean(spec.keyEnv && typeof env[spec.keyEnv] === "string" && env[spec.keyEnv].trim());
}

export function getDefaultProviderId(env = process.env) {
  const priority = [
    "nim",
    "openrouter",
    "openai",
    "anthropic",
    "gemini",
    "groq",
    "deepseek",
    "mistral",
    "together",
    "xai",
    "fireworks",
    "cerebras",
    "ollama",
    "custom",
  ];
  for (const id of priority) {
    const spec = getProviderSpec(id);
    if (isProviderConfigured(spec, env)) return id;
  }
  return "mock";
}

export function buildProviderViews(env = process.env) {
  const opencodeConfigured = Boolean(
    (env.OPENCODE_API_KEY || env.OPENCODE_SERVER_PASSWORD || "").trim()
  );
  const views = PROVIDER_SPECS.map((spec) => {
    const ready = isProviderConfigured(spec, env);
    const model = getProviderModel(spec, env);
    let detail;
    if (spec.kind === "mock") {
      detail = "Deterministic offline provider (always available)";
    } else if (ready) {
      detail = spec.urlEnv
        ? `${spec.label} configured via ${spec.urlEnv}`
        : `${spec.label} configured via server environment`;
    } else {
      detail = spec.urlEnv
        ? `missing environment variable ${spec.urlEnv}`
        : `missing environment variable ${spec.keyEnv}`;
    }
    const presets = Array.isArray(spec.presetModels) ? spec.presetModels : [];
    const modelList = Array.from(new Set([ready || spec.kind === "mock" ? model : spec.defaultModel, ...presets].filter(Boolean)));
    return {
      id: spec.id,
      label: spec.label,
      class: spec.className,
      state: ready ? "ready" : "unavailable",
      detail,
      capabilities: spec.capabilities,
      models: modelList,
    };
  });
  views.push({
    id: "opencode",
    label: "OpenCode",
    class: "OpenCodeProvider",
    state: opencodeConfigured ? "degraded" : "unavailable",
    detail: opencodeConfigured
      ? "OpenCode server not reachable in container"
      : "disabled (OPENCODE_API_KEY unset)",
    capabilities: ["chat", "delegation"],
    models: [],
  });
  return views;
}

export function buildConfigProviders(env = process.env) {
  return PROVIDER_SPECS.filter((s) => s.kind !== "mock").map((spec) => ({
    name: spec.id,
    label: spec.label,
    type: spec.id,
    enabled: isProviderConfigured(spec, env),
    base_url: getProviderEndpoint(spec, env) || spec.baseUrl || "",
    model: getProviderModel(spec, env),
  }));
}

export function isValidChatProvider(id) {
  return id === "auto" || Boolean(getProviderSpec(id));
}

export function safeMathEval(expression) {
  const src = String(expression || "").trim();
  if (!src || src.length > 160) throw new Error("expression must be 1-160 characters");
  if (!/^[0-9+\-*/().\s^%]+$/.test(src)) throw new Error("only numbers and + - * / % ^ ( ) are allowed");
  let pos = 0;
  function skipWs() { while (pos < src.length && /\s/.test(src[pos])) pos += 1; }
  function parseExpr() {
    let left = parseTerm();
    while (true) {
      skipWs();
      if (src[pos] === "+") { pos += 1; left += parseTerm(); }
      else if (src[pos] === "-") { pos += 1; left -= parseTerm(); }
      else break;
    }
    return left;
  }
  function parseTerm() {
    let left = parsePower();
    while (true) {
      skipWs();
      if (src[pos] === "*") { pos += 1; left *= parsePower(); }
      else if (src[pos] === "/") {
        pos += 1;
        const r = parsePower();
        if (r === 0) throw new Error("division by zero");
        left /= r;
      } else if (src[pos] === "%") {
        pos += 1;
        const r = parsePower();
        if (r === 0) throw new Error("modulo by zero");
        left %= r;
      } else break;
    }
    return left;
  }
  function parsePower() {
    const base = parseUnary();
    skipWs();
    if (src[pos] === "^") {
      pos += 1;
      return Math.pow(base, parsePower());
    }
    return base;
  }
  function parseUnary() {
    skipWs();
    if (src[pos] === "-") { pos += 1; return -parseUnary(); }
    if (src[pos] === "+") { pos += 1; return parseUnary(); }
    return parsePrimary();
  }
  function parsePrimary() {
    skipWs();
    if (src[pos] === "(") {
      pos += 1;
      const val = parseExpr();
      skipWs();
      if (src[pos] !== ")") throw new Error("unmatched parenthesis");
      pos += 1;
      return val;
    }
    const start = pos;
    while (pos < src.length && /[0-9.]/.test(src[pos])) pos += 1;
    if (pos === start) throw new Error("unexpected token");
    const num = Number(src.slice(start, pos));
    if (!Number.isFinite(num)) throw new Error("invalid number");
    return num;
  }
  const value = parseExpr();
  skipWs();
  if (pos !== src.length) throw new Error("unexpected trailing input");
  if (!Number.isFinite(value)) throw new Error("non-finite result");
  return Number(value.toFixed(10));
}

export function buildTraceSummary(entries) {
  const list = Array.isArray(entries) ? entries : [];
  let promptTokens = 0;
  let completionTokens = 0;
  let totalTokens = 0;
  let durationSum = 0;
  let durationCount = 0;
  let okCount = 0;
  let errCount = 0;
  const byProvider = {};
  const byTool = {};

  for (const e of list) {
    if (e.ok) okCount += 1;
    else errCount += 1;
    if (Number.isFinite(e.duration_ms)) {
      durationSum += e.duration_ms;
      durationCount += 1;
    }
    if (e.usage) {
      if (Number.isFinite(e.usage.prompt_tokens)) promptTokens += e.usage.prompt_tokens;
      if (Number.isFinite(e.usage.completion_tokens)) completionTokens += e.usage.completion_tokens;
      if (Number.isFinite(e.usage.total_tokens)) totalTokens += e.usage.total_tokens;
    }
    const pid = e.provider || "unknown";
    if (!byProvider[pid]) byProvider[pid] = { runs: 0, total_tokens: 0, avg_ms: 0, _ms: 0 };
    byProvider[pid].runs += 1;
    if (e.usage && Number.isFinite(e.usage.total_tokens)) byProvider[pid].total_tokens += e.usage.total_tokens;
    if (Number.isFinite(e.duration_ms)) byProvider[pid]._ms += e.duration_ms;

    for (const tid of Array.isArray(e.tool_ids) ? e.tool_ids : []) {
      byTool[tid] = (byTool[tid] || 0) + 1;
    }
  }

  for (const pid of Object.keys(byProvider)) {
    byProvider[pid].avg_ms = byProvider[pid].runs ? Math.round(byProvider[pid]._ms / byProvider[pid].runs) : 0;
    delete byProvider[pid]._ms;
  }

  const topTools = Object.entries(byTool)
    .sort((a, b) => b[1] - a[1])
    .slice(0, 10)
    .map(([tool_id, calls]) => ({ tool_id, calls }));

  return {
    total_runs: list.length,
    ok_runs: okCount,
    failed_runs: errCount,
    avg_duration_ms: durationCount ? Math.round(durationSum / durationCount) : 0,
    tokens: {
      prompt_tokens: promptTokens,
      completion_tokens: completionTokens,
      total_tokens: totalTokens,
    },
    estimated_cost_usd: 0,
    pricing_note: "Zero-cost tracking ($0.00 default; provider billing depends on your external account plan).",
    by_provider: byProvider,
    top_tools: topTools,
    recent: list.slice(0, 20),
  };
}
