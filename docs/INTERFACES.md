# Core Interfaces

> Status: **Phases 1–10 implemented (5A agent loop, 5B delegation,
> 6 workspace/planning/task + voice, 7 autonomy, 8 vision capture,
> 9 hardening, 10 HUD)**. Section 1 is implemented as
> the provider abstraction and health contract (`greatsage.intelligence`);
> sections 6 and 7 remain implemented (`greatsage.core.registry`,
> `greatsage.configuration`); §9 documents the implemented memory interfaces
> (`greatsage.memory`); §10 documents the implemented tool system
> (`greatsage.tools`); §11 documents the implemented agent system
> (`greatsage.agent`); the remaining sections stay design contracts for later
> phases. Notation: Python typing + dataclass sketches; exact package layout
> may shift, semantics must not.

## 1. AIProvider Abstraction

```python
class ProviderCapabilities:
    streaming: bool
    tool_calls: bool
    structured_output: bool
    model_ids: list[str]
    context_window: int | None
    max_output_tokens: int | None

class GenerationRequest:
    messages: list[Message]
    model: str | None           # provider-selected if None
    temperature: float | None
    max_tokens: int | None
    tools: list[ToolSpec] | None
    response_schema: dict | None    # structured output
    timeout_seconds: float | None

class GenerationResult:
    text: str
    tool_calls: list[ToolCall] | None
    model: str
    usage: TokenUsage | None
    finish_reason: str

class AIProvider(Protocol):
    def get_capabilities(self) -> ProviderCapabilities: ...
    def generate(self, request: GenerationRequest) -> GenerationResult: ...
    def stream(self, request: GenerationRequest) -> Iterator[StreamChunk]: ...
    def tool_call(self, request: ToolCallRequest) -> ToolCallResult: ...
    def health_check(self) -> ProviderHealth: ...
    def cancel(self, request_id: str) -> None: ...
```

Requirements:

- synchronous + streaming responses
- tool calls
- structured output (`response_schema`)
- model identification and token/context metadata where available
- cancellation (`cancel(request_id)`)
- timeout handling (per-request override)

### Initial providers

| Provider | Uses | Notes |
|---|---|---|
| `LocalModelProvider` | Ollama (or equivalent local engine) | nothing hard-coded until hardware benchmarking |
| `OpenCodeProvider` | OpenCode HTTP server (default `http://127.0.0.1:4096`) | coding/deliberate-agent tasks only; wrapped as an AIProvider so the core never depends on it directly |
| `NimProvider` (`nim`) | NVIDIA NIM, OpenAI-compatible `https://integrate.api.nvidia.com/v1` | optional remote provider, disabled by default; key from `api_key_env`; native tool calls with wire-name translation |

Future providers: registration via config (type + factory), no core changes.

### Model router

`intelligence/` exposes a router that selects a provider per request based on
configurable criteria: task class (coding vs reasoning vs quick reply),
provider health, availability, resource budget. Routes are config-driven
(`config/sage.example.yaml → ai`), never hard-coded in core.

### Phase 2 implementation (`greatsage/intelligence/`)

The Phase 0 sketch became an executable provider layer. The core-facing
surface differs in names but preserves every semantic:

```python
# greatsage/intelligence/models.py
class AIRequest:            # was GenerationRequest
    request_id: str
    messages: list[Message] # role: system|user|assistant|tool; content is
                            # str or list[TextPart | ToolCallPart]
    system_prompt: str | None
    model: str | None
    temperature: float | None
    max_tokens: int | None
    tools: list[ToolDefinition] | None
    metadata: dict          # e.g. {"task_kind": "coding", "provider": ...}
    timeout: float | None

class AIResponse:           # was GenerationResult
    request_id: str
    provider: str
    model: str
    content: str
    finish_reason: FinishReason
    usage: TokenUsage | None    # None when provider reports nothing
    tool_calls: list[ToolCall] | None
    metadata: dict

class StreamChunk:          # provider-neutral streaming unit
    kind: "text" | "tool_call" | "metadata" | "completion" | "error"
```

- `AIProvider` (abstract base in `greatsage/intelligence/provider.py`) exposes
  `provider_id()`, `capabilities()`, `health()`, `init()`/`stop()`,
  `generate(request)` (async), `stream(request)` (async generator), and
  `cancel(request_id)`. `stream()` is gated on the STREAMING capability and
  raises `ProviderCapabilityError` otherwise — unsupported features are
  explicit errors, never silent no-ops.
- Capabilities are an enum (`Capability`): TEXT_GENERATION, STREAMING,
  TOOL_CALLING, VISION, STRUCTURED_OUTPUT, CANCELLATION, LOCAL, REMOTE,
  CODE_EXECUTION. Providers advertise only what they actually support.
- Requests validate on construction (empty messages, tool messages without
  `tool_call_id`, temperature/max_tokens/timeout ranges).
- Mock provider (`greatsage/intelligence/mock.py`): deterministic responses,
  streaming, configurable latency/failure, born READY — the test workhorse
  and fail-safe default.
- Adapters (`ollama.py`, `opencode.py`) talk HTTP via stdlib `urllib`; the
  `transport.py` helper distinguishes server errors from network failures so
  unreachable services degrade to UNAVAILABLE instead of raising.

## 2. Event Envelope

```python
@dataclass(frozen=True)
class Event:
    id: str                    # uuid
    type: str                  # e.g. "TaskCompleted"
    timestamp: datetime
    session_id: str | None
    task_id: str | None
    source: str                # "core", "tools", "intelligence.opencode"
    payload: dict              # typed per event type, JSON-serializable
```

Rules: immutable, JSON-serializable, validated against per-type payload
schemas. Consumers subscribe by type; delivery is in-order per emitter source.

## 3. Task Model

```python
@dataclass
class Task:
    id: str
    objective: str
    constraints: list[str]
    priority: int
    state: TaskState            # QUEUED RUNNING PAUSED COMPLETED FAILED CANCELLED
    steps: list[TaskStep]
    active_step: str | None
    dependencies: list[str]     # task ids
    owner: str                  # provider/agent id
    created_at: datetime
    updated_at: datetime
    retry_policy: RetryPolicy   # max_attempts, backoff, retryable_errors
    completion_criteria: list[VerificationCheck]
    metadata: dict

@dataclass
class VerificationCheck:
    kind: Literal["build", "test", "lint", "static", "manual", "custom"]
    command: str | None          # for tool-executed checks
    expected: str | None
    status: Literal["pending", "passed", "failed", "skipped"]
    evidence: list[str]          # logs/artifacts proving the outcome
```

**Persistence rule:** task state lives in SQLite, never only in RAM. Tasks
survive app restarts, provider failures, OpenCode disconnections, and network
failures. `updated_at` changes on every state transition.

## 4. Tool Contract

```python
@dataclass
class ToolSpec:
    name: str
    description: str
    input_schema: dict          # JSON Schema
    output_schema: dict         # JSON Schema
    permission_class: str       # e.g. "filesystem.write"
    risk_level: RiskLevel       # READ LOW_WRITE HIGH_WRITE SYSTEM FORBIDDEN
    timeout_seconds: float
    cancellable: bool

class Tool(Protocol):
    spec: ToolSpec
    def validate(self, args: dict) -> None: ...
    def execute(self, args: dict, context: ToolContext) -> ToolResult: ...
    async def cancel(self) -> None: ...
```

`ToolContext` carries session, task, and an **approved-permissions token** —
tools refuse to run without the security layer's approval for their
`permission_class` + path/scope.

## 5. Security Interfaces

```python
class PermissionDecision(Enum):
    ALLOW = "allow"
    ASK = "ask"          # requires explicit user confirmation
    DENY = "deny"

class PermissionManager(Protocol):
    def decide(self, action: SecurityAction) -> PermissionDecision: ...
    def grant(self, decision: PermissionDecision, scope: str, ttl: float | None) -> PermissionGrant: ...
    def revoke(self, grant_id: str) -> None: ...
    def audit(self, entry: AuditEntry) -> None: ...   # append-only
```

All `HIGH_WRITE` / `SYSTEM` / previously-denied actions must be recorded in
the audit log with: timestamp, session, task, action, decision, user response.

## 6. Service Registry

```python
class ServiceRegistry(Protocol):
    def register(self, name: str, service: object, dependencies: list[str]) -> None: ...
    def resolve(self, name: str) -> object: ...
    def health(self) -> dict[str, HealthStatus]: ...   # per-service
    def start_all(self) -> None: ...
    def stop_all(self) -> None: ...
```

Startup order is derived from the dependency graph; shutdown is reverse order.

### Phase 1 implementation (`greatsage/core/registry.py`)

`ServiceRegistry` matches the contract with one deviation: services are
registered with **positional dependencies** (`register(name, service,
dependencies=("...",))`) and `resolve()` is `get()`-like; there is no
per-service `health()` yet — component health is centralized in the runtime's
health registry. `start_all()` topologically orders services (cycles and
missing dependencies are rejected at registration), calls `start()` if
present, and rolls back (reverse stop) the services already started if any
service fails to start.

## 7. Configuration Surface

```python
class Config(Protocol):
    def get(self, dotted_key: str, default: Any = MISSING) -> Any: ...
    def as_dict(self) -> dict: ...
    def validate(self) -> list[ConfigError]: ...
```

Validated on load against the documented schema (`docs/CONFIGURATION.md`).
Invalid config = refused startup, never silent fallback.

### Phase 1 implementation (`greatsage/configuration/`)

The Phase 0 dotted-get surface became executable as typed records instead:

```python
load_config(config_path: str | Path | None = None,
            environ: Mapping[str, str] | None = None) -> LoadedConfig
# LoadedConfig(config: SageConfig, source: str, config_path: Path | None)
```

- Precedence (low → high): built-in defaults → YAML file → `GREATSAGE_*`
  environment variables. CLI `--config PATH` selects the file; env
  `GREATSAGE_CONFIG_PATH` also selects it; otherwise `config/sage.yaml` in the
  repo root is used if present.
- `SageConfig` (frozen dataclasses: `core, logging, events, ai, memory,
  tasks, tools, agent, delegation, workspace, planning, task, scheduler,
  telegram, security, voice`) is typed and immutable — raw dicts are
  never exposed after loading.
- `validate(raw)` reports every schema problem as
  `ConfigProblem(section, field, value, expected)`; missing provider fields,
  unknown fields/sections, wrong types, and out-of-range values are all
  refused. `apply_env` only recognizes schema-documented `GREATSAGE_SECTION__FIELD`
  variables (double underscore), e.g. `GREATSAGE_LOGGING__LEVEL`,
  `GREATSAGE_AI__PROVIDERS__OPENCODE__BASE_URL`, `GREATSAGE_SECURITY__DEFAULT_MODE`.
- Invalid configuration raises `ConfigurationError`; the CLI never starts the
  runtime on invalid config and never logs secret values.

The Phase 1/2 CLI surface (`greatsage` console script, `greatsage/cli.py`):

```text
greatsage --version                     → "greatsage 0.3.0", exit 0
greatsage --help
greatsage config validate [--config PATH]   → "Configuration valid." + "Source: …"
greatsage health [--config PATH]            → per-component + Overall health table
greatsage doctor [--probe] [--config PATH] [--json]
        → read-only installation diagnostics (Python, config, paths, key
          presence, voice engines/assets, vision backends; --probe adds a
          bounded loopback Ollama /api/tags GET); exit 1 on any failure
greatsage ai health [--config PATH] [--json]     → provider health (exit 1 if any unhealthy)
greatsage ai providers [--config PATH] [--json]  → registered providers + capabilities
greatsage ai benchmark [--config PATH] [--json]  → read-only hardware diagnostics
greatsage memory health [--config PATH] [--json] → memory subsystem health (exit 1 if unavailable)
greatsage memory add --text TEXT [--type TYPE] [--source SOURCE] [--provenance KIND]
        [--confidence 0.0..1.0] [--session ID] [--expires-at ISO8601]
        [--show-content] [--config PATH] [--json] → deliberate save (never automatic)
greatsage memory stats [--config PATH] [--json]  → counts by type + subsystem state
greatsage memory list [--config PATH] [--json] [--content] [filters] [--limit N] [--offset N]
greatsage memory get ID [--config PATH] [--json] [--content] [--include-expired] [--include-deleted]
greatsage memory delete ID [--config PATH] [--json]    → auditable soft delete
greatsage memory delete [filters] --yes [--config PATH] [--json]  → bulk (needs a filter + --yes)
greatsage memory search QUERY [--config PATH] [--json] [--content] [--semantic] [filters]
# shared filters: --type, --source, --provenance, --min-confidence,
#                 --session, --include-expired, --include-deleted
greatsage memory digest [--days N] [--session SID] [--config PATH] [--json] [--content]
greatsage memory reindex [--limit N] [--config PATH] [--json]
greatsage memory ingest PATH [--recursive] [--replace] [--max-files N]
        [--max-file-bytes N] [--chunk-chars N] [--max-chunks N]
        [--confidence VALUE] [--config PATH] [--json]
        → explicit local document ingestion into semantic-memory chunks
greatsage tools list [--config PATH] [--json]                 → registered tools
greatsage tools info ID [--config PATH] [--json]              → one declaration
greatsage tools health [--config PATH] [--json]               → service + mode
greatsage tools execute ID [key=value ...] [--approve] [--json]
                        [--session-id SID] [--config PATH] → full pipeline
greatsage briefing [--days N] [--content] [--config PATH] [--json]
greatsage chat [--config PATH] [--text] [--always-on] [--act] [--barge-in]
        [--resume [SESSION_ID]]
        [--no-history] [--history | --show SESSION_ID | --forget SESSION_ID |
         --clear-history --yes] [--json]          → conversation loop
        (voice: mic → transcribe → generate → speak → repeat)
        (text: type → generate → print → repeat; fallback when voice unavailable)
        (--act: --always-on only; spoken requests run through the agent and
         every ASK tool asks aloud for an explicit yes/no)
greatsage voice health [--config PATH] [--json]   → voice subsystem health
greatsage voice warmup [--config PATH] [--json]   → load/cache the STT model
greatsage voice listen (--text TEXT | --audio-path PATH) [--session-id SID]
        transcribe one bounded turn
greatsage voice speak --text TEXT [--out PATH] [--session-id ID]
        synthesize one bounded utterance
greatsage voice shortcut [--remove] [--name NAME] [--act] [--desktop PATH]
        install/remove the Desktop hands-free launcher (--act installs the
        "Great Sage Actions" action-mode launcher)
        (runs `greatsage chat --always-on`)
greatsage schedule add|list|remove|tick|health [--config PATH] [--json]
greatsage telegram health|listen [--once] [--for SECONDS] [--config PATH] [--json]
```

Exit codes: `0` success, `1` general failure (e.g. runtime failed to start,
memory not found, memory subsystem unavailable), `2` invalid
configuration/input.

### Chat history

`greatsage chat` and the dashboard Chat view share transcripts in
`core.data_dir/sage-chat.db`: a schema-versioned local SQLite file with
session metadata and a secret-redacted one-line title. History is
local-only, is never read by the memory subsystem or the agent loop, and is
written only by the chat command or an explicit dashboard Chat message.
`--no-history` keeps a CLI run RAM-only; `--resume [SESSION_ID]` loads the
most recent session (or the named one); `--history`, `--show SESSION_ID`,
`--forget SESSION_ID`, and `--clear-history --yes` manage stored sessions.
The dashboard's `ControlChat` opens the same store lazily, exposes
token-gated `/api/chat*` routes, and requires explicit confirmation to
delete one conversation or clear all history. A database failure degrades
the conversation to a bounded in-memory (RAM-only) store rather than failing
chat, and a corrupt or newer-schema database is refused without touching
the file.

## 8. Provider Health Contract

```python
@dataclass
class ProviderHealth:
    provider_id: str
    ok: bool
    latency_ms: float | None
    model_loaded: str | None
    detail: str | None
    last_check: datetime
```

The router uses this for failover decisions: unhealthy opencode → route
elsewhere or report, never hang indefinitely.

### Phase 2 implementation

`greatsage/intelligence/provider.py` implements exactly this shape as
`ProviderHealth` (`provider_id`, `ok`, `latency_ms`, `model_loaded`,
`detail`, `last_check`) plus a `to_dict()` for CLI/JSON output. `health()`
never raises: unreachable providers return `ok=False` with a detail string,
and stopped providers short-circuit before probing. The `intelligence`
runtime health check aggregates providers — HEALTHY when at least one
provider is healthy, UNHEALTHY when none are.

## 9. Memory Interfaces (Phase 3)

Implemented in `greatsage/memory/`; the service depends on the repository
abstraction, never on SQL.

```python
class MemoryType(StrEnum):
    WORKING = "working"          # session-scoped; RAM store, not persisted
    LONG_TERM = "long_term"      # stable facts/preferences, survives sessions
    EPISODIC = "episodic"        # records of Great Sage actions
    SEMANTIC = "semantic"        # document/notes chunks via explicit ingestion

@dataclass(frozen=True)
class Memory:
    id: str                      # "mem_<32 hex>", UUID-based, never sequential
    memory_type: MemoryType
    content: str | dict | list   # plain text (FTS-indexed) or JSON data
    source: str                  # where it came from (session, file, tool, user)
    provenance: str              # canonical kinds: user_explicit, system_event,
                                 # tool_result, document, agent_result, import
    confidence: float            # 0.0..1.0
    created_at: datetime         # timezone-aware UTC
    updated_at: datetime
    expires_at: datetime | None
    metadata: Mapping            # structured extras (JSON column)
    session_id: str | None
    deleted_at: datetime | None  # auditable soft delete

@dataclass(frozen=True)
class MemoryFilter:
    memory_type: MemoryType | None = None
    source: str | None = None
    provenance: str | None = None
    created_after: datetime | None = None
    created_before: datetime | None = None
    expires_before: datetime | None = None
    minimum_confidence: float | None = None
    session_id: str | None = None
    include_expired: bool = False     # default: expired excluded
    include_deleted: bool = False     # default: deleted excluded
```

```python
class MemoryRepository(ABC):            # greatsage/memory/repository.py
    def initialize(self) -> None: ...   # create/migrate schema
    def create(self, memory: Memory) -> None: ...
    def get(self, memory_id, *, include_expired=False,
            include_deleted=False) -> Memory | None: ...
    def update(self, memory: Memory) -> None: ...   # atomic replace
    def delete(self, memory_id, deleted_at) -> bool: ...  # soft delete
    def list(self, filters: MemoryFilter) -> list[Memory]: ...  # created_at DESC, id ASC
    def search(self, query, filters: MemoryFilter) -> list[Memory]: ...
    def expire(self, now: datetime) -> list[str]: ...  # soft-deletes expired
    def count(self, filters: MemoryFilter) -> int: ...
    def stats(self) -> dict: ...
    def health(self) -> RepositoryHealth: ...
    def close(self) -> None: ...
```

`RepositoryHealth`: `accessible`, `schema_valid`, `migrations_current`,
`writable`, `fts_enabled`, `schema_version`, `detail`, `database_path`
(+ `to_dict()`).

```python
class MemoryService:                     # greatsage/memory/service.py
    availability: str                    # "healthy" | "disabled" | "unavailable"

    def remember(self, content, *, memory_type=LONG_TERM, source="",
                 provenance="user_explicit", confidence=None,
                 expires_at=None, metadata=None, session_id=None) -> Memory: ...
    def record_episode(self, *, content, action, source="", confidence=None,
                       expires_at=None, session_id=None) -> Memory: ...
    def add_semantic(self, *, content, source, provenance="document",
                     confidence=None, metadata=None) -> Memory: ...
    def retrieve(self, query=None, *, memory_type=None, source=None,
                 provenance=None, created_after=None, created_before=None,
                 expires_before=None, minimum_confidence=None,
                 session_id=None, include_expired=False,
                 include_deleted=False, limit=50, offset=0) -> MemoryRetrieval: ...
    def recall(self, query, *, limit=5, minimum_coverage=0.5,
               minimum_confidence=0.2) -> MemoryRetrieval: ...
    def get(self, memory_id, *, include_expired=False,
            include_deleted=False) -> Memory: ...
    def update(self, memory_id, *, content=_MISSING, confidence=_MISSING,
               expires_at=_MISSING, metadata=_MISSING) -> Memory: ...
    def forget(self, memory_id) -> None: ...       # auditable soft delete
    def expire(self) -> int: ...                   # sweep → MemoryExpired events
    def working(self, session_id) -> WorkingMemory: ...
    def stats(self) -> dict: ...
    def health(self) -> dict: ...
```

`MemoryRetrieval` = `{items: list[RankedMemory], total: int}`;
`RankedMemory` = `{memory, score, match_reason}`. Ranking is deterministic:
`score = 0.5·relevance + 0.3·confidence + 0.2·recency` where recency =
`1/(1+age_days)`; a match reason (`"listed"` or `"query match: <query>"`)
accompanies every result.

`WorkingMemory` (per-session RAM): `add(content, ttl_seconds, item_id) -> id`,
`get(item_id)`, `remove(item_id)`, `list()` (active items, newest first),
`sweep()`, `clear()`. `WorkingMemoryStore.session(session_id)` returns the
session's store; sessions never share items.

## 10. Tool System Interfaces (Phase 4)

Implemented in `greatsage/tools/`; every execution — AI or CLI — goes through
`ToolService.execute` (no bypass). Full contract: `docs/TOOLS.md`.

```python
class ToolRisk(StrEnum):     # safe | low | medium | high | critical
class ToolCategory(StrEnum): # filesystem | process | system | shell
                             # network | browser | gui
class ToolDecision(StrEnum): # allow | ask | deny  (never booleans)
class ApprovalOutcome(StrEnum):  # approved | denied | timeout | cancelled

@dataclass(frozen=True)
class ToolRequest:
    request_id: str
    tool_id: str
    arguments: dict = {}
    source: str = "ai"              # "ai" | "cli"
    session_id: str | None = None
    task_id: str | None = None

@dataclass(frozen=True)
class ToolContext:              # built by the service from config
    working_directory: Path
    environment: dict[str, str] # scrubbed — no Great Sage secrets
    timeout_seconds: float
    max_output_bytes: int

@dataclass(frozen=True)
class ToolResult:
    request_id: str
    tool_id: str
    success: bool
    output: Any = None
    error: str | None = None
    metadata: dict = {}
    duration_ms: float = 0.0

class BaseTool:
    id: str                       # e.g. "filesystem.read"
    name: str
    description: str
    version: str
    risk_level: ToolRisk
    category: ToolCategory
    capabilities: tuple[str, ...]
    input_schema: dict            # JSON-schema subset (object/string/…)
    output_schema: dict
    PATH_ARGUMENTS: tuple[str, ...] = ()   # path-checked argument names
    def execute(self, args: dict, context: ToolContext) -> ToolResult: ...
```

```python
class ToolRegistry:                     # greatsage/tools/registry.py
    def register(self, tool: BaseTool) -> None: ...   # dup/id/schema rejected
    def get(self, tool_id: str) -> BaseTool: ...      # ToolNotFoundError
    def list_ids(self) -> tuple[str, ...]: ...
    def describe(self, tool_id: str) -> dict: ...     # full declaration
    def health(self) -> dict: ...                     # status/tool_count/tools

class SecurityPolicy:                   # greatsage/tools/policy.py
    @classmethod
    def from_config(cls, config: SageConfig) -> SecurityPolicy: ...
    def evaluate(self, request, tool) -> tuple[ToolDecision, str]: ...

class ToolService:                      # greatsage/tools/service.py
    availability: str                   # "healthy" | "disabled" | "unavailable"
    approval: ApprovalProvider | None   # public; install to answer ASK
    publisher: Any                      # callable(Event); wired by the runtime
    def start(self, config: SageConfig | None = None) -> None: ...
    def execute(self, request: ToolRequest) -> ToolResult: ...
    def registry(self) -> ToolRegistry: ...
    def health(self) -> dict: ...
    def register_health_check(self, health_registry: HealthRegistry) -> None: ...

class ApprovalProvider(ABC):            # greatsage/tools/approval.py
    def request_approval(self, request: ToolRequest, tool: BaseTool,
                         reason: str) -> ApprovalOutcome: ...
```

Pipeline semantics: policy decisions are `ALLOW`/`ASK`/`DENY`; `ASK` without
a provider is DENY (fail-closed); `critical` is DENY in every mode; hooks
(path roots + protected files, shell classifier, sensitive arguments) only
tighten. Results are capped at `tools.max_output_bytes` with a truncation
marker, and every attempt is published as a `TOOL_*` event carrying
`request_id`/`tool_id`/`risk_level`/`session_id`/`task_id`.
# 11. Agent System Interfaces (Phase 5A)

Authority hierarchy: **AI ≠ authority; Tool Security = authority; Agent
Orchestrator = control flow**. Interface contracts below; see
docs/AGENTS.md for the operating rules.

```python
# greatsage/agent/models.py (provider-neutral; never OpenCode-specific)

class AgentState(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    EXECUTING_TOOL = "executing_tool"
    WAITING_FOR_APPROVAL = "waiting_for_approval"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"
    LIMIT_REACHED = "limit_reached"

class ToolCall:
    id: str
    tool_id: str            # registry id, e.g. "filesystem.read"
    arguments: dict         # structured arguments only
    sequence: int           # 0-based step index

class ToolCallResult:
    call: ToolCall
    success: bool
    output: Any | None
    error: str | None
    duration_ms: float
    state: AgentState | None = None   # terminal/cancelled marker

class AgentResult:
    task_id: str
    state: AgentState
    steps: int
    tool_calls: int
    failed_tool_calls: int
    elapsed_ms: float
    provider: str | None
    model: str | None
    final_text: str | None
    error: str | None
    reason: str | None
    request_id: str
    started_at: str
    finished_at: str | None
    memory_references: int = 0
    session_id: str | None = None
    def to_dict(self) -> dict: ...    # JSON-safe, no prompts, no secrets
```

```python
class AgentLimits:          # greatsage/agent/limits.py (frozen dataclass)
    max_steps: int
    max_tool_calls: int
    max_wall_time_seconds: float
    max_single_tool_calls: int
    max_total_tool_output_bytes: int
    loop_detection_threshold: int

class AgentOrchestrator:    # greatsage/agent/orchestrator.py
    def run(self, task: AgentTask, *, limits: AgentLimits,
            tools: ToolService, intelligence: IntelligenceService,
            memory: MemoryService | None, cancel_token: CancellationToken,
            publisher: Callable[[Event], None]) -> AgentResult: ...

class AgentService:         # greatsage/agent/service.py
    availability: str       # "healthy" | "disabled" | "unavailable"
    def start(self, config: SageConfig) -> None: ...
    def run(self, prompt: str, *, session_id: str | None = None,
            task_id: str | None = None,
            provider: str | None = None, model: str | None = None,
            max_steps: int | None = None,
            approval: ApprovalProvider | None = None,
            system_note: str | None = None,
            source: str = "agent") -> AgentResult: ...
    def cancel(self, task_id: str) -> None: ...
    def history(self, limit: int = 20) -> list[dict]: ...
    def history_get(self, task_id: str) -> dict | None: ...
    def history_health(self) -> dict: ...
    def health(self) -> dict: ...   # available/status/enabled/detail/current/history
    def register_health_check(self, health_registry) -> None: ...

class AgentApprovalProvider:   # greatsage/agent/approval.py
    def approve(self, request_id: str) -> None: ...
    def reject(self, request_id: str) -> None: ...
    def has_pending(self) -> bool: ...
    def request_approval(self, request, tool, reason) -> ApprovalOutcome: ...

class VoiceApprovalProvider:   # greatsage/voice/approval.py
    # Spoken ASK gate for `chat --always-on --act`: speaks the tool, risk,
    # and a redacted argument summary, listens once, and approves only an
    # explicit affirmative phrase. Silence, other speech, and audio failures
    # deny; nothing is remembered between requests.
    def __init__(self, *, speak, listen, announce=None): ...
    def request_approval(self, request, tool, reason) -> ApprovalOutcome: ...
```

### Loop semantics

- Strictly sequential tool calls — one per step, no parallel calls.
- `AgentService._require_tool_calling` gates on provider registry wiring,
  owned provider, `TOOL_CALLING` capability, `READY` state → typed errors,
  never silent fallback.
- Every tool call flows through `ToolService.execute` (the security
  pipeline) — the service never calls a tool directly.
- Approval: `AgentService` swaps in an `AgentApprovalProvider` for the run
  and restores the previous provider afterwards; `ASK`-gated calls pause
  the state machine in `WAITING_FOR_APPROVAL`.
- Hard limits are enforced against ceilings at the start of every run
  (smaller limit wins); exhaustion ends the run `LIMIT_REACHED` with the
  exact `reason`.
- Cooperative cancellation: `cancel(task_id)` flips the token; checked
  between steps and before each tool call; approval gates also resolve to
  cancelled.
- Conversational prompts (short closed greeting/thanks/identity text with no
  action marker) set `AgentContext.tools_enabled=False`, so the request
  carries `tools=None` exactly like `greatsage chat`; a stray tool proposal
  is not executed and the answer notes it was skipped.

### CLI

```text
greatsage agent health [--config PATH] [--json]
greatsage agent run --prompt TEXT [--session-id SID] [--provider NAME]
                  [--model NAME] [--max-steps N]
                  [--interactive | --control-window TITLE]
                  [--control-minutes N] [--control-actions N]
                  [--json] [--config PATH]
greatsage agent history [--limit N] [--config PATH] [--json]
greatsage traces summary [--config PATH] [--json]
greatsage traces suggest [--config PATH] [--json]
```

`--control-window TITLE` installs a scoped approval provider for the run:
clicks/typing are approved only for exactly that foreground window, plus
metadata-only screen reads, within time and action limits. Other ASK-level
tool calls are denied. It is mutually exclusive with `--interactive`.

Exit codes: `0` completed run / healthy / history available; `1` failure
(unavailable provider, runtime failure, non-completed state, history
unavailable); `2` invalid prompt/configuration.

`AgentService` records every terminal result in
`core.data_dir/sage-agent-runs.db` (schema v3; metadata only: state,
step/tool counts, failed tool-call count, provider/model, timings, redacted
error/reason, prompt length, output length, provider-reported token counts
when available, and ordered `tool_ids` without arguments).
Prompts and model output are never persisted. `agent history` and the control
plane's recent-runs view read this store newest-first; `--json` emits the
stored metadata. `AgentService.trace_summary()`/`trace_suggestions()` (and the
`greatsage traces summary|suggest` CLI) derive deterministic aggregates and
advisory routing/skill suggestions from the same metadata; `estimated_cost_usd`
is `0.0` under the zero-cost rule, and nothing changes routing or config
automatically.

## 12. Workspace / Planning / Task Interfaces (Phase 6)

Deterministic, offline, stdlib-only. Plans never call an AI provider;
tasks execute plan steps exclusively through the Phase 4 tool pipeline
(same allow/ask/deny + audit semantics as `tools execute`).

```python
class WorkspaceService:   # greatsage/workspace/service.py
    def scan(self, root: str | None = None) -> dict: ...
    def info(self, workspace_id: str | None = None,
             root: str | None = None) -> dict | None: ...
    def health(self) -> dict: ...   # available/status/enabled/detail

class PlanningService:    # greatsage/planning/service.py
    def create_plan(self, goal: str, workspace: Any = None,
                    plan_id: str | None = None) -> dict: ...
    def get(self, plan_id: str) -> dict | None: ...
    def list(self) -> list[dict]: ...
    def verify(self, plan_id: str) -> dict: ...
    def approve(self, plan_id: str) -> dict: ...   # DRAFT → READY after verification
    def health(self) -> dict: ...   # available/status/enabled/detail

class TaskService:        # greatsage/task/service.py
    def run(self, plan: str, *, approved: bool = False) -> TaskReport: ...
    # Plan file (.yaml/.json) or plan_id; plan must be READY. approved=True
    # installs a task-scoped approval provider (critical remains denied).
    def resume(self, task_id: str, *, approved: bool = False) -> TaskReport: ...
    # FAILED/TIMED_OUT tasks reopen; successful steps are skipped and failed
    # steps are retried. approved=True installs the same task-scoped provider
    # as run(approved=True); critical tools remain denied.
    def list(self, limit: int = 50) -> list[dict]: ...
    def get(self, task_id: str) -> dict: ...
    def cancel(self, task_id: str) -> dict: ...
    def health(self) -> dict: ...   # available/status/enabled/detail
```

Plan lifecycle mirrors task execution: `READY → RUNNING → COMPLETED |
FAILED | CANCELLED` (`TIMED_OUT` maps to `FAILED`). The plan's
`metadata.task_id` identifies the authoritative task; `resume` moves the
plan back to `RUNNING` and applies the terminal mapping again.

### CLI

```text
greatsage workspace scan [PATH] [--config PATH] [--json]
greatsage workspace info [--id ID] [--path PATH] [--config PATH] [--json]
greatsage workspace health [--config PATH] [--json]
greatsage planning create --goal TEXT [--workspace PATH]
                     [--plan-id ID] [--config PATH] [--json]
greatsage planning get <plan_id> [--config PATH] [--json]
greatsage planning list [--config PATH] [--json]
greatsage planning verify <plan_id> [--config PATH] [--json]
greatsage planning approve <plan_id> [--config PATH] [--json]
greatsage planning health [--config PATH] [--json]
greatsage task run PLAN [--approve] [--verify-only] [--config PATH] [--json]
greatsage task resume <task_id> [--approve] [--config PATH] [--json]
greatsage task list [--limit N] [--config PATH] [--json]
greatsage task get <task_id> [--config PATH] [--json]
greatsage task cancel <task_id> [--config PATH] [--json]
greatsage task health [--config PATH] [--json]
```

Exit codes: `0` success / healthy / completed; `1` not-found, unavailable
subsystem, or non-completed task state; `2` invalid input/configuration
(empty goal/plan id, scan outside allowed roots, malformed plan file).

### Phases 7–10 status (integration notes)

- Phase 8 (vision) and Phase 10 (HUD) CLIs are merged
  (`greatsage vision health|capture|describe`, `greatsage hud|status|dashboard`);
  vision has no `vision.*` config section yet — the service is
  config-independent (see merge-risk notes in the Phase 6–10 QA report).
  Perception extras stay config-independent: `GREATSAGE_VISION_OCR`
  selects `auto`/`stub`/`windows`, `vision.capture`/`locate`/`read` accept
  `monitor` (`primary`/`all`/1-based index), and the tools `vision.ocr` and
  `vision.read` expose local OCR and one-call capture+OCR (see
  `docs/TOOLS.md` §7b).
- Phase 6 voice pipeline CLI is merged (`greatsage voice health|warmup|listen|speak|shortcut`),
  with conversational loop added (`greatsage chat` — voice and text modes).
- Phase 7 (autonomy: planner + task-graph + verification on top of
  `greatsage/planning` + `greatsage/task`) and Phase 9 (security hardening)
  are implemented (`greatsage/planning/graph.py` + `verify.py`,
  `greatsage/tools/redaction.py` + policy tightening — see `docs/AUTONOMY.md`
  and `docs/SECURITY_MODEL.md` §10).

## 13. Local Control Plane (`greatsage serve`)

A loopback-only presentation/control surface over the existing services. It
does **not** add a tool path: agent runs go through `AgentService`, plan/task
runs go through `TaskService.run`/`resume` with explicit approval, tool calls
still go through `ToolService.execute`, and approvals still use
`ApprovalBroker` + the `ASK` gate.

```text
greatsage serve [--host 127.0.0.1] [--port 8765] [--config PATH]
greatsage serve --background [--host 127.0.0.1] [--port 8765] [--config PATH]
greatsage serve status [--config PATH]
greatsage serve stop [--config PATH]
```

- Binds loopback only (`127.0.0.1`/`localhost`); non-loopback hosts are
  refused.
- `--background` starts a detached child and returns after the dashboard
  answers. A JSON state file (`greatsage-serve.json`) and console log
  (`greatsage-serve.log`) live under `core.runtime_dir`; the page token is
  never written to either file.
- `serve status` reports `running`, `unresponsive`, `stale`, or `stopped`
  (exit `0` only when running). `serve stop` verifies the dashboard answers
  before terminating the recorded PID, then clears the state file.
- The HTML page carries a per-server token; every `/api/*` request must send
  `X-GreatSage-Token`, and the `Host` header must match the bound loopback
  endpoint (DNS-rebinding defense).
- `GET /` — offline dashboard (no external assets).
- `GET /api/state` — HUD status, agent/planning/task health, current/last
  execution, pending approvals, bounded recent agent runs, bounded
  plan/task summaries, a cached read-only overview of memory,
  workspace, and delegation state (`hud.sections`), and a bounded
  metadata-only live timeline for the current/last agent run
  (`run.timeline`; no prompts or tool-argument values).
- Chat (tool-free, local history):
  - `GET /api/chat/sessions` — bounded saved-conversation metadata and
    `history_available` / `history_detail` (never transcripts).
  - `GET /api/chat/sessions/<session_id>` — one stored transcript with
    messages for the Chat view.
  - `POST /api/chat` — body `{message, session_id?}`; generates one reply
    through `IntelligenceService.generate` with `tools=None` and
    `metadata.source="chat"` (no ToolService, MCP, agent run, or memory
    write), persists the exchange in `core.data_dir/sage-chat.db`, and
    returns the session and bounded transcript. A second concurrent send
    returns `409`.
  - `POST /api/chat/sessions/<session_id>/delete` and
    `POST /api/chat/clear` — require `{"confirm": true}`; delete one
    conversation or all saved conversations. History changes return `409`
    while a reply is generating.
- `GET /api/activity` — read-only audit feed (`query`, `event` substring,
  `source`, `limit`). The audit log is the durable event store: every bus
  event is appended there, so the feed shows runtime activity without a
  second history. Records are redacted and bounded again on read; a missing
  audit file reports `available: false` instead of an error.
- `GET /api/logs` — newest-first bounded tail of `core.logs_dir/sage.log`
  (`level`, `lines`). Parsed JSON records are redacted/bounded; malformed
  lines surface as `raw` records with no crash.
- `GET /api/tools` — registered tool declarations (id, name, description,
  risk, category, capabilities — never schemas or argument values) plus
  recent `Tool*` audit events. It does not execute a tool.
- `GET /api/system` — read-only hardware (platform, CPU, RAM, GPU/VRAM,
  storage), provider snapshot with advertised models, and a curated
  effective-configuration summary. Secret values are never included; the
  summary carries public settings and paths only.
- `GET /api/services` — read-only voice/vision/delegation/scheduler/telegram
  health plus bounded metadata (recent transcripts, recent captures,
  delegation tasks, schedules). No capture, synthesis, or tick happens here.
- `POST /api/voice/transcribe` — body `{text}`; explicit transcript test.
  Audio input is never accepted and the microphone is never opened; the text
  path requires the mock STT engine (real engines need audio, which stays in
  the CLI).
- `POST /api/voice/speak` — body `{text}`; explicit local TTS test. Audio is
  stored locally and only metadata is returned; it is never played by the
  dashboard and no output path is accepted.
- `POST /api/schedules/tick` — body `{"confirm": true}`; one bounded scheduler
  pass through `SchedulerService.tick`. Tool schedules still execute through
  `ToolService` policy (ASK fails closed without a provider).
- `POST /api/delegation/<task_id>/cancel` — request cancellation of a running
  delegation through `DelegationService.cancel`. Starting a delegation is not
  exposed.
- `GET /api/runs` / `GET /api/runs/<task_id>` — read-only persisted agent-run
  metadata (state, counts, provider/model, timings, redacted error/reason,
  lengths). Prompts and model text are never returned.
- `GET /api/plans` / `GET /api/plans/<plan_id>` — read-only plan summaries and
  detail (status, linked `task_id`, steps, tool ids, risk estimates,
  redacted/bounded argument previews).
- `POST /api/plans` — body `{goal, workspace_id? | workspace_root?}`; creates a
  deterministic DRAFT plan for a previously scanned workspace. It plans only:
  no AI call, no tool execution, no approval authority.
- `GET /api/workspaces` — bounded summaries of stored workspace scans.
- `POST /api/workspaces/scan` — body `{root}`; runs one bounded scan through
  `WorkspaceService.scan`, which applies the same allowed-root path checks as
  the CLI. Returns the bounded summary.
- `POST /api/plans/<plan_id>/approve` — body `{"approved": true}`; runs the
  existing planning verification/human gate (DRAFT → READY).
- `POST /api/plans/<plan_id>/run` — body `{"approved": true}`; only READY
  plans, starts `TaskService.run(plan_id, approved=True)`, returns `202`.
- `GET /api/tasks` / `GET /api/tasks/<task_id>` — read-only task history/detail;
  step output is omitted, errors are redacted/bounded, and task detail carries
  a merged `timeline` of plan steps plus per-step status/duration/error
  (metadata only, never raw output).
- `GET /api/memories` — metadata-only memory list/search (`query`, `type`,
  `source`, `provenance`, `min_confidence`, `semantic`, `limit`, `offset`).
  Content is never included in list responses.
- `GET /api/memories/<memory_id>` — memory metadata; add `?reveal=1` to return
  the stored content for an explicit user reveal.
- `POST /api/memories` — body `{content, type?, source?, provenance?,
  confidence?, expires_at?, session_id?}`; the deliberate save path
  (`MemoryService.remember`), never automatic.
- `POST /api/memories/<memory_id>/update` — edit `content`, `confidence`, or
  `expires_at`; provenance/source/type/session are preserved.
- `POST /api/memories/<memory_id>/delete` — body `{"confirm": true}` required;
  performs the auditable soft delete (`MemoryService.forget`).
- `POST /api/tasks/<task_id>/cancel` — request cancellation through
  `TaskService.cancel` (works for the active task and persisted pending/paused
  tasks).
- `POST /api/tasks/<task_id>/resume` — body `{"approved": true}`; resumes a
  failed/timed-out/paused/pending task through
  `TaskService.resume(task_id, approved=True)`.
- `POST /api/agent` — `{prompt, session_id?, provider?, model?, max_steps?}`;
  starts one bounded agent run and returns `202`.
- `POST /api/run/cancel` (alias `/api/agent/cancel`) — reject outstanding
  approvals and request cancellation of the active agent or task run.
- `POST /api/approvals/<request_id>/approve|reject` — decide only a currently
  pending request; stale ids return `404`. Pending approval entries returned
  by `/api/state` include the broker's redacted/bounded `description` request
  summary, which the dashboard renders with the rest of the approval card.
- One execution at a time is enforced across agent and task runs; a second
  start returns `409`. Plan approval/run and task resume require explicit
  `{"approved": true}` in the body, and a plan must already be READY before it
  can run. `critical` tools remain denied in every mode.
- Prompt/body limits are enforced locally; `max_steps` is bounded to 25.

The dashboard uses a sidebar shell (Overview, Activity, Services, Chat, Agent,
Plans, Tasks, Approvals, Memory, System) and an Overview landing page with health,
current-run, approval, memory, workspace, delegation, plan, and task
summaries. The Chat view lists saved conversations, opens transcripts, sends
tool-free messages, and confirms conversation deletion/clear; it shows an
honest RAM-only notice when `sage-chat.db` is unavailable. The Agent view
adds a bounded live timeline from `AGENT_*` events,
grouped approval cards, run-history search/state filters, and the final answer
for the current/last run. The Services view reports voice/vision/delegation/
scheduler/Telegram health and bounded metadata; it never captures the screen
or microphone. It renders
component and subsystem health (agent/planning/task status with the service's
own detail text), shows the latest execution error in both the run list and
the Last execution panel, and clears transient action errors after 8 seconds
instead of leaving them pinned. The Overview summaries are read-only and
cached; they add no execution path or approval authority. Empty
runs/plans/tasks lists explain an unavailable subsystem rather than claiming
there is simply no data.

The read-only `interface` HUD remains unchanged; `control/` is the separate,
interactive module.

## 14. Audit Inspection (read-only)

```text
greatsage audit tail [--lines N] [--config PATH] [--json]
greatsage audit search QUERY [--limit N] [--config PATH] [--json]
```

`tail` returns the newest entries (default 20, max 200); `search` returns the
newest matches first (default 50, max 500). Both read
`security.audit_log`, never create or modify it, and re-apply secret redaction
on read. Text mode prints a bounded operational line; `--json` prints the
parsed entries, with malformed lines surfaced as redacted `raw` records.

## 15. Local MCP Server (`greatsage mcp`)

```text
greatsage mcp tools [--config PATH] [--json]
greatsage mcp serve --stdio [--config PATH]
```

- The transport is newline-delimited JSON-RPC 2.0 over stdin/stdout
  (MCP stdio). Stdout carries protocol messages only; logs go to stderr and
  the configured rotating log file.
- `initialize`, `ping`, `tools/list`, and `tools/call` are supported.
  Notifications (`notifications/*`) produce no response.
- `mcp.allowed_tools` is the complete exposure list. The default allowlist is
  read-only: `filesystem.list`, `filesystem.stat`, `filesystem.read`,
  `process.list`, `process.info`, `system.info`.
- MCP names are namespaced (`greatsage_<tool_id with dots replaced>`), for
  example `greatsage_system_info`. Clients cannot request an unlisted tool.
- Every `tools/call` becomes a `greatsage.tools.models.ToolRequest` with
  `source="mcp"` and goes through `ToolService.execute`: normal policy, path
  checks, approval gate, bounded execution, and `TOOL_*` audit events. There
  is no direct tool invocation path.
- The server installs no approval provider, so an `ASK` decision fails
  closed. `critical` tools remain denied.
- The normal conversation loop (`greatsage chat`) is tool-free by contract:
  it constructs `AIRequest` with `tools=None` and never consults the MCP
  server. MCP is for coding/agent clients, not ordinary chat.
- `greatsage mcp tools` reports the resolved allowlist without accepting
  calls. `mcp.enabled: false` makes both commands fail cleanly.

OpenCode local-server configuration:

```json
"mcp": {
  "great-sage": {
    "type": "local",
    "command": ["greatsage", "mcp", "serve", "--stdio"],
    "disabled": false
  }
}
```

Do not add shell/write/gui tools to the allowlist by default. If they are
added, policy still governs each call, and `ASK` remains fail-closed under
stdio.

## 16. Skills (Compiled Procedures) and Standing-Watch Schedules

Full contract: `docs/SKILLS.md`.

```python
# greatsage/skills/models.py
class ParameterType(StrEnum):  # string | integer | number | boolean
class SkillParameter:           # name, type, required, default, description, choices
class SkillStep:                # sequence, description, tool_id, arguments, acceptance_criteria, rollback_hint
class Skill:                    # id, name, description, parameters, steps, max_risk, metadata, timestamps

# greatsage/skills/service.py
class SkillsService:
    def start(self, config: SageConfig | None = None) -> None: ...
    def shutdown(self) -> None: ...
    def add_skill(self, definition: dict[str, Any] | Skill) -> dict[str, Any]: ...
    def get(self, skill_id: str) -> dict[str, Any] | None: ...
    def list(self) -> list[dict[str, Any]]: ...
    def remove(self, skill_id: str) -> dict[str, Any]: ...
    def compile(self, skill_id: str, parameters: dict[str, Any] | None = None) -> Plan: ...
    def run(self, skill_id: str, parameters: dict[str, Any] | None = None, *, approved: bool = False) -> TaskReport: ...
    def propose(self, suggestions: Sequence[Mapping[str, Any]]) -> dict[str, Any]: ...
    def evaluate(self, skill_id: str, parameters: dict[str, Any] | None = None, *, approved: bool = False) -> dict[str, Any]: ...
    def evaluations(self, skill_id: str, limit: int = 20) -> list[dict[str, Any]]: ...
    def update_skill(self, skill_id: str, definition: dict[str, Any] | Skill, *, note: str = "") -> dict[str, Any]: ...
    def rollback(self, skill_id: str, *, to: int) -> dict[str, Any]: ...
    def versions(self, skill_id: str) -> list[dict[str, Any]]: ...
    def allowed_tool_ids(self, skill_id: str) -> tuple[str, ...]: ...
    def health(self) -> dict[str, Any]: ...
```

Rules:

- Parameter placeholders `{{name}}`; exact match keeps typed value, embedded
  text is stringified; unknown/undeclared placeholders fail validation.
- Step tool risk must be ≤ `skill.max_risk`; `critical` tools and
  `max_risk: critical` are refused. Runtime policy hooks still run unchanged.
- Execution always compiles a READY `Plan` and goes through
  `TaskService.run` → `ToolService.execute`. No direct tool invocation.
- `approved=True` installs the task-scoped approval provider for that run
  only; critical tools stay denied.
- Trace-to-skill promotion (A2): `propose` renders deterministic drafts from
  advisory `save_skill` hints without saving or executing; `evaluate` runs
  one compilation through `TaskService` → `ToolService.execute` and stores
  `TaskReport`-derived evidence (step success/duration/redacted error/state
  only; no arguments/outputs; free-text acceptance criteria are display-only,
  never auto-passed); `update_skill`/`rollback` maintain immutable
  `skill_versions` rows and restore a prior definition as a new version
  (side-effect reversal is out of scope). Schema v2 migrates v1 databases in
  place and backfills version 1 snapshots.

Scheduler schedule kinds now include `skill` and `agent` in addition to
`briefing` and `tool`:

- `skill` payload: `skill_id`, optional `params` object, optional
  `allowed_tools` list, optional `quiet_hours` `{start, end}`.
- `agent` payload: `prompt` (≤2000 chars), optional `provider`, `model`,
  `max_steps` (1..25), `allowed_tools`, `quiet_hours`.
- Payloads with `approved` or `approval` are rejected. Scheduled agent runs
  use a denying approval provider; skill/tool schedules have none, so `ASK`
  decisions fail closed. `ToolRequest.allowed_tools` is enforced in
  `SecurityPolicy` and can only tighten (never widen) the risk decision.
- `quiet_hours` uses `core.timezone` (handles windows crossing midnight)
  and skips due runs untouched; `tick` reports `skipped`/`skipped_count`.

```text
greatsage skills create --file PATH [--config PATH] [--json]
greatsage skills list|get|remove|health [--config PATH] [--json]
greatsage skills run SKILL_ID [--param KEY=VALUE ...] [--params JSON]
        [--approve] [--config PATH] [--json]
greatsage skills propose [--out DIR] [--config PATH] [--json]
greatsage skills evaluate SKILL_ID [--param KEY=VALUE ...] [--params JSON]
        [--approve] [--config PATH] [--json]
greatsage skills evaluations SKILL_ID [--limit N] [--config PATH] [--json]
greatsage skills versions SKILL_ID [--config PATH] [--json]
greatsage skills update SKILL_ID --file PATH [--note TEXT] [--config PATH] [--json]
greatsage skills rollback SKILL_ID --to N [--config PATH] [--json]
greatsage schedule add --kind skill --skill SKILL_ID [--params JSON]
        [--allowed-tools a,b] [--quiet-hours HH:MM-HH:MM]
greatsage schedule add --kind agent --prompt TEXT [--max-steps N]
        [--provider NAME] [--model NAME] [--allowed-tools a,b]
        [--quiet-hours HH:MM-HH:MM]
```

## 17. Interactive Code Terminal (`greatsage code`)

A local coding front door over the Phase 5B delegation layer. It adds
presentation, local saved sessions, and inline approval prompts only; it
never executes a tool or reaches the executor directly.

```text
greatsage code [--workspace PATH] [--provider NAME] [--model SELECTOR]
        [--resume SESSION_ID] [--no-color] [--plain] [--config PATH]
```

- Interactive terminals get a full-screen native terminal app built with
  Textual (`greatsage/code/app.py`, `widgets.py`, `view.py`): a slim top bar
  (brand, workspace, status chip `● ready` / `◇ working Ns` /
  `◇ cancelling…`, session id), a centered welcome screen while empty (block
  wordmark gradient, `C O D E   O B S E R V A T O R Y` subtitle, tagline,
  clickable example prompts that only fill the composer), then a scrollable
  selectable transcript of raised dark user-message panels with a gold accent
  bar, Markdown-rendered assistant replies (links display-only, never
  auto-opened), notices, progress lines, bordered info panels, a result line,
  and an animated working spinner. The filled composer holds a `SageInput`
  with Up/Down history, an inline `Sage  provider · state  model …` metadata
  row, and a key-hint footer (`/help commands · Ctrl+P palette · Enter send`,
  busy mode `Ctrl+C cancel`, plus `policy gates active`). `Ctrl+P` opens
  Textual's command palette with built-in commands and `Code:` shortcuts that
  submit the existing slash commands. Textual restores the terminal on exit
  and the farewell is printed afterward.
- Mode selection: non-TTY streams, `TERM=dumb`, `--plain`, `--no-color`, and
  `NO_COLOR` use the line-oriented Observatory output; if Textual is
  unavailable the CLI prints a warning on stderr and falls back to that mode.
  Both modes share `CodeTerminal` through the `CodeView`/`DelegationHooks`
  protocols (`greatsage/code/view.py`) and the same security pipeline.
  OpenCode's own TUI is a Bun/SolidJS application and is deliberately not
  embedded; the layout borrows only general terminal-agent conventions with
  Great Sage's own sage/gold identity.
- `--workspace` defaults to the current directory; the resolved directory
  still passes `DelegationManager` path policy. A workspace outside approved
  roots asks for approval, and an unapproved workspace refuses to delegate.
  The approved workspace is forwarded to OpenCode as the v2 session
  `location.directory`.
- `--provider` must be a registered provider advertising `DELEGATION`;
  `--model` is a `provider/model#variant` selector forwarded to the
  provider's `create_session(model=...)` (default: provider-configured model).
- `--resume` loads a saved local session (`code_<token>` id), its transcript,
  workspace, provider, and model. Explicit CLI values override saved values;
  stale saved values produce visible warnings and fall back safely.
- The terminal is interactive: plain prompts become `DelegationRequest`
  values, `ASK`-level executor permissions open a modal `PERMISSION GATE`
  card (tool, bounded/redacted executor `request` summary, risk, reason,
  redacted details preview, one-shot warning) with Reject / Approve once
  buttons and focus defaulting to Reject. Only an explicit `y`/`yes` or the
  Approve once button approves that one request; `n`/Esc, Enter on the default
  button, unknown keys leaving the gate open until decided, EOF, timeout, and
  Ctrl+C deny. `critical` tools remain denied and there is no standing
  approval. In the line-oriented fallback the same gate is a stdin `[y/N]`
  prompt with the same answer rule.
- Progress lines come from `DELEGATION_PROGRESS` events (ids/reasons only;
  no prompts, model text, or secrets). Ctrl+C copies selected transcript or
  prompt text to the clipboard (showing a short notice; the transcript
  highlight clears afterward) when something is selected; otherwise it
  requests delegation cancellation while busy, rejects outstanding approvals,
  and returns to the prompt. On an open approval gate Ctrl+C cancels the
  delegation.
- Slash commands: `/help`, `/status`, `/new`, `/sessions`, `/resume [ID]`,
  `/provider [NAME]`, `/model [SELECTOR|default]`, `/workspace [PATH]`,
  `/diff`, `/quit` (alias `/exit`).
- Sessions live in `core.data_dir/sage-code.db` (schema v1, local-only):
  `code_sessions` metadata plus bounded `code_messages` transcripts (roles
  `user`/`assistant`/`notice`, redacted one-line titles). Rows are created
  with the first message, so launching and leaving does not save an empty
  session. A newer schema is refused without touching the file; a corrupt or
  unavailable database degrades to an in-memory store for that run. The store
  is never read by memory or the agent loop.
- Rendering is bounded and untrusted text is sanitized: the line-oriented
  fallback uses stdlib-only sage/gold ANSI chrome when stdout is a TTY (or
  `--no-color`/`NO_COLOR`/`TERM=dumb` disables it), and both modes strip
  control characters and redact secrets before display. Textual is a
  declared presentation dependency (`docs/DEPENDENCY_POLICY.md` §5).
- Exit codes: `0` terminal exited normally (including EOF/Ctrl+C at the
  prompt), `1` runtime/startup or saved-session failure, `2` invalid
  arguments/provider/configuration.
