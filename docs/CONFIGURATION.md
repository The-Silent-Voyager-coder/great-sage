# Configuration System

## 1. Principles

- **Externalized, never hard-coded.** Model names, paths, ports, OpenCode
  endpoint, voice engines, permissions, storage locations, resource limits —
  all come from configuration.
- **Validated.** Invalid configuration refuses startup; no silent fallbacks.
- **Layered.** Defaults → config file (`config/sage.yaml`) → environment
  variables → CLI overrides. Later layers win.
- **Secrets in env, never in files.** API keys/tokens live in `.env`
  (git-ignored) or the process environment. Never in YAML, never in source.

## 2. Sources (priority low → high)

| Layer | Location | Use |
|---|---|---|
| 1. Built-in defaults | `configuration/` package | sane minimums |
| 2. User config | `config/sage.yaml` (copy of `sage.example.yaml`) | normal settings |
| 3. Environment | `GREATSAGE_*` variables, `.env` file | machine-specific + secrets |
| 4. CLI flags | `greatsage --...` | per-run overrides |

Convention: env var for config key `security.default_mode` is
`GREATSAGE_SECURITY__DEFAULT_MODE` (double underscore = nesting).

## 3. Schema (authoritative — `config/sage.example.yaml`)

Top-level sections:

| Key | Purpose |
|---|---|
| `core.*` | identity, data/cache/logs/runtime/workspaces/models/backups dirs, timezone |
| `logging.*` | level, format, retention |
| `events.*` | bus queue size, worker count |
| `ai.*` | default/fallback provider, provider registry (`local`/`opencode`/`nim`), endpoints, timeouts |
| `memory.*` | SQLite path, enable flag, auto-save policy, default confidence, retention, embeddings (model/base_url/enable) |
| `tasks.*` | legacy Phase 0 placeholder keys (validated for compatibility, unused by the current runtime) |
| `task.*` | bounded multi-step execution limits + database path |
| `workspace.*` / `planning.*` | discovery scanner / deterministic planner limits + database paths |
| `scheduler.*` | enable flag, max schedules ceiling-guarded, database path |
| `skills.*` | compiled skills enable flag, step/skill ceilings, database path |
| `telegram.*` | enable flag, token env name, allowlisted chat ids, poll/listen bounds |
| `mcp.*` | local stdio MCP enable flag + explicit tool allowlist (read-only default) |
| `agent.*` | bounded agent loop limits (steps, tool calls, wall clock, output bytes, loop threshold) |
| `delegation.*` | executor delegation limits (wall clock, output bytes, permissions, sessions, depth) + default provider |
| `tools.*` | working directory, execution timeout, output cap, allowed/denied roots, per-category default risk |
| `security.*` | mode (`normal`/`lockdown`/`personal`/`development`), auto-approve rules, audit log path |
| `voice.*` | wake word / STT / TTS engine + model selections (mock default; faster-whisper/kokoro/piper/fuzzy opt-in) |

Unknown keys or invalid values → validation errors at startup.

## 4. Secrets Policy

- `.env` / `.env.*` are git-ignored (`.gitignore` enforces this).
- `.env.example` documents variable names only.
- API keys are referenced as `*_env` names, e.g.
  `ai.providers.opencode.api_key_env: "OPENCODE_API_KEY"`; the config loader
  reads the environment at runtime.
- If a configured secret env var is unset and the feature requires it, the
  feature is disabled with a clear log — the core never guesses or fabricates
  credentials.

## 5. Default Paths

Defaults assume `C:\GREATSAGE\` as the data root (config override supported):

```text
C:\GREATSAGE\data\         SQLite DBs (memory, tasks), audit log
C:\GREATSAGE\models\       local models (Ollama files, whisper, kokoro, piper voices)
C:\GREATSAGE\workspaces\   active dev workspaces
C:\GREATSAGE\cache\        transient caches
C:\GREATSAGE\logs\         structured logs
C:\GREATSAGE\runtime\      pid/socket/ephemeral
C:\GREATSAGE\backups\      archives for Google Drive
```

## 6. Implementation Notes (Phase 1)

Phase 1 ships the complete loader, validator, and CLI:

- **Loader** (`greatsage/configuration/loader.py`): deep-merges built-in defaults
  (`defaults.py`, mirroring `config/sage.example.yaml`) → YAML file (selected
  by `--config PATH` or `GREATSAGE_CONFIG_PATH`, else `config/sage.yaml` if
  present) → `GREATSAGE_*` environment variables → validates → freezes into typed
  records. When loading with the ambient environment, a repo-root `.env` file
  supplies missing process variables (real environment values win; explicit
  `environ` mappings remain hermetic and never read `.env`), so provider
  secrets such as `OPENCODE_API_KEY` work without restarting a terminal.
- **Validation** (`greatsage/configuration/validation.py`): schema-driven; every
  problem is reported as `section.field = value, Expected: …`; unknown
  sections/fields, wrong types, bad enums, non-absolute paths, invalid
  http(s) URLs (port 1–65535), and missing provider fields are refused with
  `ConfigurationError` — no silent fallbacks, no secrets in messages.
- **Typed config** (`greatsage/configuration/model.py`): frozen dataclasses
  (`SageConfig` + per-section records, `SecurityMode`/`RiskLevel` StrEnums);
  raw dicts never escape the loader.
- **Env vars**: only schema-documented keys are recognized
  (`GREATSAGE_SECTION__FIELD`, `GREATSAGE_AI__PROVIDERS__<NAME>__<FIELD>`);
  unknown `GREATSAGE_*` keys are ignored, and unparseable values fail with a
  `ConfigurationError` naming the variable.
- **CLI**: `greatsage config validate [--config PATH]` prints `Configuration
  valid.` + `Source:` (resolved path or `built-in defaults`), exits `0`/`2`.
- The `Config` object is exposed via the runtime: `Runtime.config
  (greatsage.configuration.model.SageConfig)`.

## 7. AI Provider Configuration (Phase 2)

The `ai.*` schema drives the intelligence layer (`greatsage.intelligence`):

```yaml
ai:
  default_provider: local                      # explicit selection when no
                                               # hint in the request
  fallback_provider: ""                        # optional: used only when the
                                               # configured default is unavailable
  providers:
    local:
      type: local                              # Ollama adapter
      enabled: true
      base_url: http://127.0.0.1:11434
      model: ""                                # provider decides (Ollama tags)
      timeout_seconds: 120
      num_gpu: -1                              # -1 = Ollama default, 0 = CPU-only
    opencode:
      type: opencode
      enabled: false                           # off by default
      base_url: http://127.0.0.1:4096
      api_key_env: ""                          # e.g. "OPENCODE_API_KEY" (server password)
      username_env: ""                         # e.g. "OPENCODE_API_USER" (default "opencode")
      model: ""                                # e.g. "opencode/muse-spark-1.3-contributor-free#medium"
      timeout_seconds: 120
```

Semantics:

- `providers.<name>.type` is an enum: `local` (Ollama adapter), `opencode`
  (remote), or `nim` (NVIDIA NIM, OpenAI-compatible). Unknown or disabled
  types are not registered.
- `base_url` must be a valid http(s) URL (validated with port range).
- `num_gpu` is passed to Ollama as `options.num_gpu`: `-1` leaves the Ollama
  default unchanged, `0` forces CPU-only (useful for models that fail local
  CUDA initialization), and a positive value limits GPU layers. It is only
  sent when the value is `>= 0`. Override with
  `GREATSAGE_AI__PROVIDERS__LOCAL__NUM_GPU`.
- `api_key_env` names an environment variable holding the OpenCode server
  password; `username_env` optionally names one holding the server username
  (default `opencode`). Values are read once at start and used for HTTP
  Basic auth. Never put secrets in YAML.
- `model` is the default model hint for the provider; the provider decides
  when empty (`/api/tags` for Ollama) and the router drops providers whose
  advertised models exclude an explicit request model.
- The default config (`config/sage.example.yaml`, `configuration/defaults.py`)
  enables the local provider only; opencode is disabled until the operator
  flips it on. A missing `ai:` section is valid — defaults apply.
- `default_provider` is a fallback, not a pin: explicit request metadata
  (`metadata.provider`) wins, and an explicitly selected provider that is
  unhealthy is a routing error — never a silent switch to another provider.
- `fallback_provider` is optional (empty by default). When the configured
  `default_provider` is not registered or not `READY`, chat generation and
  agent runs may use `fallback_provider` instead. The fallback must satisfy
  the same requirements (capabilities, model filter, and `TOOL_CALLING` for
  agent runs). An explicit per-request `provider` selection never falls back,
  and a same-name fallback is refused at config validation.
  Override with `GREATSAGE_AI__FALLBACK_PROVIDER`.

### NVIDIA NIM (`ai.providers.nim`)

```yaml
ai:
  providers:
    nim:
      type: "nim"
      enabled: false                         # explicit opt-in
      base_url: "https://integrate.api.nvidia.com/v1"
      api_key_env: "NVIDIA_NIM_API_KEY"      # key lives in the environment
      model: "nvidia/nemotron-3.5-lightning-30b-a3b"
      timeout_seconds: 120
      max_tokens: 1024
```

Semantics:

- NIM is a **remote** provider: enabling it sends prompts to NVIDIA's hosted
  endpoint. That is an operator decision, disabled by default in the example
  config and in `configuration/defaults.py`.
- The key is read from the named environment variable at request time. It is
  never written to config, events, logs, or error messages, and a missing key
  leaves the provider `unavailable` with a detail naming the variable — the
  runtime and other providers keep working.
- Function names on the wire are restricted to `[A-Za-z0-9_-]+`, so the
  adapter translates Great Sage tool ids (`filesystem.read`) to wire names
  (`filesystem_read`) and back. Only advertised names resolve to real tool
  ids; an unknown name stays literal and is rejected by the tool service.
- `max_tokens` is the default completion budget. Reasoning-capable models
  (the default Nemotron does this) spend part of it on internal reasoning, so
  a value that is too small returns empty content with `finish_reason=length`.
  1024 is the tested floor for the default model.
- Health probes `GET /models`; 401/403 marks the provider `unavailable`, an
  empty catalog is `degraded`, and a network failure never raises.
- Streaming ships as SSE text deltas; tool calls are not streamed by this
  adapter (a streaming request with tools is an explicit `ProviderError`).
  Voice chat uses it; the agent loop keeps the non-streaming `generate`
  path.
- Transient upstream failures (HTTP 404, 408, 410, 425, 429, 500, 502, 503,
  504 and connection errors) are retried up to 2 times with exponential
  backoff (0.5 s, 1.0 s; bounded). Non-transient client errors and rejected
  keys fail immediately. Retry logs carry status/attempt only — never the
  API key or response body. Streaming retries only before the first text
  delta is emitted.

CLI: `greatsage ai health|providers|benchmark [--config PATH] [--json]`.
`ai health` exits `1` when any provider is unhealthy (or both are
unavailable — the CLI survives and reports), `2` on config errors.

## 8. Memory Configuration (Phase 3)

The `memory.*` schema drives the memory subsystem (`greatsage.memory`):

```yaml
memory:
  enabled: true                          # false → subsystem disabled (health: healthy no-op)
  database_path: C:/GREATSAGE/data/sage-memory.db
  auto_save_conversations: false         # ALWAYS false in Phase 3 (privacy rule)
  default_confidence: 0.8                # 0.0..1.0 when remember() omits confidence
  retention_days: 365                    # default expiry for working/episodic entries
```

Semantics:

- `enabled` gates the whole subsystem. When `false`, `greatsage health` reports
  the memory component as HEALTHY (a deliberate no-op, not an error), memory
  commands fail cleanly with an "unavailable" message, and no database file
  is created.
- `database_path` is the SQLite file; the parent directory is created on
  first use. Must be an absolute path.
- `auto_save_conversations` exists in the schema but is **forbidden to
  enable** in Phase 3: memory writes require a deliberate save decision
  (`greatsage memory add --text …` or `remember()`). Validation enforces
  `false`.
- `default_confidence` is the confidence applied when a `remember()` call
  does not specify one; values outside 0.0–1.0 are refused.
- `retention_days` sets the default expiration for WORKING and EPISODIC
  memories created without an explicit `expires_at`. LONG_TERM and SEMANTIC
  memories are persistent unless an explicit expiration is given.

Environment overrides use the double-underscore convention:
`GREATSAGE_MEMORY__DATABASE_PATH`, `GREATSAGE_MEMORY__DEFAULT_CONFIDENCE`,
`GREATSAGE_MEMORY__RETENTION_DAYS`.

CLI: `greatsage memory health|add|stats|list|get|delete|search [--config PATH]
[--json]`. `memory add --text …` is the deliberate write path; content is
hidden unless `--show-content`. `memory health` exits `1` when the subsystem
is unavailable (e.g. corrupted database — the file is kept as-is), `2` on
config errors.

## 9. Tool Security Configuration (Phase 4)

The `security.*` + `tools.*` schema drives the tool system (`greatsage.tools`):

```yaml
security:
  mode: normal                        # normal | lockdown | personal | development
  allow_auto_approve_read: true       # `low` risk allowed when true
tools:
  working_directory: C:/GREATSAGE/workspaces   # explicit cwd for every tool
  execution_timeout_seconds: 30.0           # per-run subprocess timeout
  max_output_bytes: 65536                   # output truncation bound
  allowed_roots: [C:/GREATSAGE/workspaces]     # path policy applies here
  denied_roots: []                          # explicit denials win
  terminal:
    default_risk: LOW_WRITE                 # base risk for shell.execute
  browser:
    default_risk: READ                      # base risk (browser tools: medium)
```

Semantics:

- `security.mode` selects the policy matrix: `normal` (safe → allow; low →
  allow when `allow_auto_approve_read` is true — the default — else ask;
  medium/high → ask; critical → deny everywhere), `lockdown` (only `safe`
  tools), `personal` (daily preset: medium writes inside allowed roots,
  network research, and browser tools allowed; screen/sensor tools stay
  ASK-gated; high → ask), `development` (as `normal`, plus all `medium` tools
  allowed). `critical` stays denied and all path/shell/secret hooks still
  apply in every mode.
- `tools.working_directory` is the explicit working directory for every
  tool; `execution_timeout_seconds` bounds every subprocess; output above
  `max_output_bytes` is replaced by a truncation marker.
- `allowed_roots`/`denied_roots` feed the path security hook: reads/writes
  outside the roots are denied; denied roots are denied even when listed as
  allowed. Protected files (`memory.db`, `.env`, secret-stemmed names) are
  always denied.
- `tools.<category>.default_risk` sets the base risk for a category's tools
  (the shell classifier can only raise it).

Environment overrides use the double-underscore convention:
`GREATSAGE_SECURITY__MODE`, `GREATSAGE_TOOLS__ALLOWED_ROOTS`,
`GREATSAGE_TOOLS__EXECUTION_TIMEOUT_SECONDS`.

CLI: `greatsage tools list|info|health|execute [--config PATH] [--json]
[--approve]`. See `docs/TOOLS.md` for the full tool-system contract.
## 10. Agent Section (Phase 5A)

| Key | Default | Ceiling | Purpose |
|---|---|---|---|
| `agent.enabled` | `true` | – | enable the agent service and `greatsage agent` commands |
| `agent.max_steps` | `12` | `25` | maximum generate steps per run |
| `agent.max_tool_calls` | `8` | `50` | maximum tool calls per run |
| `agent.max_wall_time_seconds` | `300` | `1800` | wall-clock budget per run |
| `agent.max_single_tool_calls` | `3` | `10` | repeat budget for one identical tool call |
| `agent.max_total_tool_output_bytes` | `2097152` (2 MiB) | `16777216` | cumulative tool output cap per run |
| `agent.loop_detection_threshold` | `3` | `25` | exact-match tool-call signature bursts |

Rules:

- Limits are validated with hard ceilings in `greatsage/configuration/validation.py`
  (via `greatsage/agent/limits.py`); configuration above a ceiling is refused
  at startup.
- Run-time overrides (`--max-steps`) are clamped: the smaller applicable
  limit wins (config or ceiling).
- `--max-steps N` on `greatsage agent run` overrides the configured step limit
  for that run only, still clamped to the ceiling.

Environment override convention: `GREATSAGE_AGENT__MAX_STEPS`,
`GREATSAGE_AGENT__ENABLED`.

Agent-run history is derived from the configured data root rather than a
separate key: `core.data_dir/sage-agent-runs.db` (metadata only; no prompts or
model text). There is no `agent.history_*` configuration section in this
release. A corrupt/locked history database only disables the history view;
agent runs still execute.

CLI: `greatsage agent health|run|history [--config PATH] [--json]`. See
`docs/AGENTS.md` for the full agent-system contract.
## 11. Workspace / Planning / Task Sections (Phase 6)

```yaml
workspace:
  enabled: true
  max_scan_depth: 3
  max_entries: 500
  scan_timeout_seconds: 10.0
  database_path: C:/GREATSAGE/data/sage-workspace.db
planning:
  enabled: true
  max_plan_steps: 25
  database_path: C:/GREATSAGE/data/sage-plans.db
task:
  enabled: true
  max_steps: 25
  per_step_timeout_seconds: 30.0
  total_timeout_seconds: 600.0
  database_path: C:/GREATSAGE/data/sage-tasks.db
```

Rules:

- Limits are validated with hard ceilings in `greatsage/configuration/
  validation.py` (via `greatsage/workspace/limits.py`,
  `greatsage/planning/limits.py`, `greatsage/task/limits.py`); configuration
  above a ceiling is refused at startup.
- `enabled: false` gates the whole subsystem (healthy no-op in
  `greatsage health`; commands fail cleanly with an "unavailable" message).

Environment override convention: `GREATSAGE_WORKSPACE__MAX_ENTRIES`,
`GREATSAGE_PLANNING__MAX_PLAN_STEPS`, `GREATSAGE_TASK__MAX_STEPS`.

CLI: `greatsage workspace scan|info|health`, `greatsage planning
create|get|list|verify|approve|health`, `greatsage task
run|resume|list|get|cancel|health` (see `docs/INTERFACES.md` §12). `task run`
requires a READY plan and `--approve` installs a task-scoped approval provider;
`task resume` reopens failed/timed-out tasks and retries failed steps, with
the same explicit `--approve` option when high-risk steps need re-approval.

Note: the Phase 6 voice pipeline adds a `voice:` section (wake_word / stt
/ tts engine + model selections, see `config/sage.example.yaml`).
For `voice.stt.engine: faster-whisper`, `model` is a Whisper model name
(`tiny.en`, `base.en`, `small.en`); run `greatsage voice warmup` once to
cache it under `{models_dir}/whisper/`, after which transcription is
cache-only and fully offline.
Vision (Phase 8) defines no `vision.*` config keys — its service is
config-independent; the capture backend, grounding, and OCR select
automatically (GDI when on Windows, VLM when the local Ollama vision model is
present, Windows OCR when PowerShell is available) and can be overridden
per-machine with the environment variables
`GREATSAGE_VISION_BACKEND` (`auto` | `stub` | `gdi`),
`GREATSAGE_VISION_GROUNDING` (`auto` | `stub` | `ollama`, optional
`GREATSAGE_VISION_GROUNDING_MODEL`), and `GREATSAGE_VISION_OCR` (`auto` |
`stub` | `windows`). Capture bounds are code constants (1600x1000, 6 MiB
default / 12 MiB ceiling), not config keys. Phase 7 (autonomy) and Phase 9 (security)
add no new config sections by design: Phase 7 ships as
`greatsage/planning/graph.py` + `verify.py` over the Phase 6 `planning:` /
`task:` blocks, and Phase 9 ships as `tools/redaction.py` + policy
tightening under the existing `security:` / `tools:` blocks.

## 11.1 Voice Section (local-first voice)

Fresh installs and tests default to deterministic mock engines (no downloads,
no model files); real engines are explicit config opt-ins. Engine and model
names are validated at config load, so a typo is refused instead of silently
falling back.

```yaml
voice:
  wake_word:
    enabled: false
    model: "keyword"           # keyword | fuzzy | mock
  stt:
    engine: "mock"             # mock | faster-whisper
    model: "base.en"           # used when engine is "faster-whisper"
    language: "en"
  tts:
    engine: "mock"             # mock | kokoro | piper | offline
    voice: "en_GB-alan-medium" # Kokoro: "af_heart"; Piper: voice model name
```

- **Recommended real voice.** Set `voice.stt.engine: "faster-whisper"`
  (Whisper model names: `tiny.en`, `base.en`, `small.en`; run
  `greatsage voice warmup` once to cache the model under
  `{models_dir}/whisper/`, after which transcription is offline) and
  `voice.tts.engine: "kokoro"` with `voice.tts.voice: "af_heart"` for a warm
  American female 24 kHz voice.
- **Kokoro assets.** Kokoro-82M ONNX produces 24 kHz speech; model assets live
  under `{models_dir}/kokoro/` (`kokoro-v1.0.onnx`, `voices-v1.0.bin`) and are
  downloaded once by the operator, never at synthesis time.
- **GPU is optional.** `pip install -e ".[voice-gpu]"` installs
  `onnxruntime-gpu` 1.22 (CUDA 12 / cuDNN 9) and the NVIDIA runtime wheels;
  the backend exposes their DLL directories automatically and selects
  `CUDAExecutionProvider`. Without it Kokoro runs on CPU — roughly 9–12 s per
  sentence on the reference laptop, usable for tests but not conversation.
- **Warmup.** `greatsage voice warmup` loads the STT model; the always-on loop
  warms TTS at start. `greatsage voice speak --text ...` synthesizes one
  utterance, and `greatsage voice listen --audio-path ...` transcribes one file.
- **Wake word.** `keyword` is transcript-based; `fuzzy` is a stdlib tolerant
  text matcher. Both work with the always-on loop without extra dependencies
  or model downloads.
- **Hands-free conversation.** `greatsage chat --always-on` (or
  `python -m greatsage chat --always-on`) enters the wake-gated loop: say
  "Great Sage" and it answers "Yes?", or "Great Sage, <question>" in one
  breath. `greatsage voice shortcut` installs a Desktop launcher for the same
  command (`.cmd`; `--remove` deletes it).
- **Hands-free actions.** Add `--act` (with `--always-on`) to route spoken
  requests through the bounded agent instead of plain chat. Every ASK-level
  tool speaks the exact action and a redacted argument summary, then listens
  once for an explicit "yes" or "no"; silence and other answers deny. There
  is no config key for this mode and no standing approval — it is a per-run
  CLI opt-in. `greatsage voice shortcut --act` installs a separate
  "Great Sage Actions" Desktop launcher for this mode; the original
  conversation launcher is unchanged.
- **Bounded audio.** Wake mode never records continuously: each utterance is a
  one-shot microphone capture with speech-onset detection, a 1 s pre-roll, and
  a 1.2 s silence close. Barge-in (stopping a reply when you speak) is opt-in
  with `--barge-in`: it is off by default because laptop speakers feed the
  reply back into the microphone. Use headphones when enabling it.
- **Piper remains selectable** for older voices under `{models_dir}/piper/`
  (`engine: "piper"`), but it is not the default.

## 12. Scheduler / Skills / Telegram Sections

```yaml
scheduler:
  enabled: true
  max_schedules: 50          # ceiling 200, refused above it
  database_path: C:/GREATSAGE/data/sage-scheduler.db
skills:
  enabled: true
  max_steps: 12              # ceiling 25
  max_skills: 200            # ceiling 500
  database_path: C:/GREATSAGE/data/sage-skills.db
telegram:
  enabled: false             # flip on after BotFather + allowlist (see below)
  token_env: "TELEGRAM_BOT_TOKEN"
  allowed_chat_ids: []       # your chat id(s) only; strangers get no reply
  poll_timeout_seconds: 20   # ceiling 50
  max_listen_seconds: 600    # ceiling 3600
```

Rules: `scheduler` and `skills` follow the standard subsystem pattern
(enabled gate + ceiling validation). `telegram` additionally fails `health` as
unavailable until a token is present in the named env var AND at least one
chat is allowlisted. The token never appears in files, logs, or events.

CLI: `greatsage schedule add|list|remove|tick|health`,
`greatsage skills create|list|get|remove|run|health`,
`greatsage skills propose|evaluate|evaluations|versions|update|rollback`,
`greatsage telegram health|listen`. See `docs/SKILLS.md` for skill and
standing-watch schedule payloads (`skill` / `agent` kinds, `allowed_tools`
allowlist, `quiet_hours`, no standing approval) and for trace-to-skill
promotion (read-only drafts, evaluated `TaskReport` evidence, versioned
rollback; side-effect reversal is out of scope).

## 13. Memory Embeddings

```yaml
memory:
  # ... base keys as in §8 ...
  embeddings_enabled: false
  embedding_model: "nomic-embed-text"
  embedding_base_url: "http://127.0.0.1:11434"
```

Rules: off by default; enabling requires the embedding model pulled once
(`ollama pull nomic-embed-text`). Saves auto-embed best-effort (backend
down = save stands, vector missing); explicit `--semantic` search fails
loudly instead of falling back. Vectors live in the local
`memory_embeddings` table and die with their memory (`forget`/`delete`).
CLI: `greatsage memory search QUERY --semantic`, `greatsage memory reindex`,
`greatsage memory ingest PATH` (explicit local document ingestion; uses the
`tools.allowed_roots`/`denied_roots` path policy and stores provenance-tagged
`SEMANTIC` chunks — no new config keys and no automatic ingestion).

## 14. Local Control Plane (no config section)

`greatsage serve` has no `control.*` YAML keys: it is a runtime presentation
surface over the existing subsystems. Bind/port are CLI flags only
(`--host 127.0.0.1` / `--port 8765`), and non-loopback hosts are refused.
The page token is generated per process; it is never written to config,
logs, events, or the background state file.

Background mode uses `core.runtime_dir` for two ephemeral files:
`greatsage-serve.json` (pid/host/port/url/timestamps/log path) and
`greatsage-serve.log` (child stdout/stderr). `greatsage serve status|stop`
read the state file; stop only terminates after the loopback dashboard
answers. See `docs/INTERFACES.md` §13 and `docs/SECURITY_MODEL.md` §13.

## 15. MCP Section (post-Phase 10)

```yaml
mcp:
  enabled: true
  allowed_tools:
    - "filesystem.list"
    - "filesystem.stat"
    - "filesystem.read"
    - "process.list"
    - "process.info"
    - "system.info"
```

Rules:

- `enabled` gates `greatsage mcp tools` and `greatsage mcp serve`.
- `allowed_tools` is the complete MCP exposure list, in Great Sage tool-id
  form (dots, not MCP names). Only registered tools in this list are
  advertised; unknown entries are logged and skipped.
- The default list is read-only. Adding `filesystem.write`, `shell.execute`,
  `gui.*`, or similar does not grant automatic execution: each call still
  enters `ToolService.execute`, and the stdio server has no approval provider,
  so `ASK`-level calls fail closed.
- Every call is audited as `source="mcp"` with a per-server session id.
- Normal `greatsage chat` never receives these tools: it sends `tools=None`
  and is conversation-only.
- Environment overrides: `GREATSAGE_MCP__ENABLED` and
  `GREATSAGE_MCP__ALLOWED_TOOLS` (comma-separated tool ids).
- No `mcp` network listener exists. The transport is local stdio; loopback
  HTTP MCP is intentionally not implemented.

CLI: `greatsage mcp tools [--config PATH] [--json]`,
`greatsage mcp serve --stdio [--config PATH]`.

## 16. Installation and Diagnostics (no config keys)

`scripts/install-windows.ps1` (wrapped by `scripts/install-windows.cmd` for
double-click use) is a zero-cost local installer: it checks Python 3.11+,
creates/reuses `.venv`, installs the editable package (optional `-Dev`,
`-GpuVoice`, `-WarmupVoice` switches), copies `config/sage.example.yaml` to
`config/sage.yaml` only when missing (never overwrites), validates config,
installs the two Desktop launchers, and runs diagnostics. `-DryRun` prints
the plan without changing files. It never writes secrets and makes no model
downloads unless `-WarmupVoice` is passed.

`greatsage doctor [--probe] [--config PATH] [--json]` is a read-only
diagnostic report: Python version, configuration validity, writable core
directories (missing directories are noted as created on first run), key
environment-variable presence (names only, never values), voice engine
packages and model assets, and selected vision capture/OCR backends. With
`--probe` it also performs one bounded loopback `GET /api/tags` against the
configured local Ollama endpoint. It creates no files and exits `1` when any
check fails.

## 17. Interactive Code Terminal (no config section)

`greatsage code` has no `code.*` YAML keys. It reuses:

- `delegation.*` for enabled/default provider and bounded run limits,
- `ai.providers.*` for registered providers, endpoints, model defaults, and
  the optional `DELEGATION` capability,
- `tools.allowed_roots`/`denied_roots` and `tools.working_directory` through
  the normal delegation path policy,
- `core.data_dir` for the local `sage-code.db` session history.

CLI flags are per-run only: `--workspace PATH` (default current directory),
`--provider NAME`, `--model provider/model#variant`, `--resume SESSION_ID`,
`--no-color`, and `--plain`. Interactive terminals get the full-screen native
Textual app by default (slim top bar with workload/provider/session state, a
centered welcome screen with gradient wordmark and clickable example prompts,
scrollable selectable transcript with Markdown replies and bordered info
panels, filled composer with inline provider/model metadata, `Ctrl+P` command
palette, and modal one-shot permission gates showing the executor's bounded
`request` summary); Textual restores the terminal on exit and the farewell
prints afterward. `Ctrl+C` copies selected transcript or prompt text when
there is a selection, otherwise cancels the active delegation or exits when
idle. Non-TTY output, `TERM=dumb`, `--plain`, `--no-color`, and `NO_COLOR`
use the line-oriented Observatory output; if Textual cannot be imported the
CLI warns on stderr and falls back to that mode. The terminal is interactive
by design (prompts and slash commands); it is not a non-interactive batch
command. Textual is a justified runtime dependency for this presentation
layer (`docs/DEPENDENCY_POLICY.md` §5); it adds no config keys.

`delegation.enabled` must be true and a registered provider must advertise
delegation (normally the `opencode` provider with `opencode serve` running);
otherwise the banner explains what to enable and prompts are refused before
any delegation is attempted. Environment overrides follow the standard
`GREATSAGE_DELEGATION__*` / `GREATSAGE_AI__PROVIDERS__*` conventions.
