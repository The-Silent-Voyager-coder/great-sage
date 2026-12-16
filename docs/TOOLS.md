# Tool System (Phase 4 implementation)

> Status: **implemented** (`greatsage/tools`, Phase 4). This documents the actual
> implementation: the security pipeline, registry, policy, built-in tools, and
> CLI. The Phase 0 tool contract lives in `docs/INTERFACES.md` §4; this file
> describes what shipped.

## 1. The Security Pipeline

Every tool execution — from an AI request or from the CLI — passes through one
pipeline. There is **no bypass path**:

```text
AI → ToolRequest → ToolRegistry → SecurityPolicy → Permission Decision
    → Approval → Tool Execution → ToolResult → Audit Events
```

- The registry resolves the tool by id and validates its input schema.
- The policy evaluates the request against the security mode and hooks,
  returning a decision: `ALLOW`, `ASK`, or `DENY` — never a boolean.
- `ASK` requests approval from the configured approval provider; without one
  the request is denied.
- `request.allowed_tools`, when present, is enforced before the risk matrix
  as an additional restriction: an unlisted tool is denied even when SAFE,
  and an allowlist never widens permissions (standing-watch schedules).
- Every attempt is published as an event, including denials (spec §32-33).

`ToolService` (`greatsage/tools/service.py`) owns the registry, policy, approval
provider, and event publisher. The CLI `tools execute` command drives this
exact service — executing a tool through the CLI and through an agent is the
same code path.

## 2. Core Models (`greatsage/tools/models.py`)

| Type | Purpose |
|---|---|
| `BaseTool` | Class attribute contract: `id`, `name`, `description`, `version`, `risk_level`, `category`, `capabilities`, `input_schema`, `output_schema`; `execute(args, context) -> ToolResult` |
| `ToolRequest` | `request_id`, `tool_id`, `arguments`, `source` (`ai`/`cli`), `session_id`, `task_id`, optional `allowed_tools` (tightening allowlist) |
| `ToolContext` | `working_directory`, `environment` (scrubbed), `timeout_seconds`, `max_output_bytes` — built by the service from config |
| `ToolResult` | `request_id`, `tool_id`, `success`, `output`, `error`, `metadata`, `duration_ms` |
| `ToolRisk` | `safe` / `low` / `medium` / `high` / `critical` |
| `ToolCategory` | `filesystem`, `process`, `system`, `shell` (implemented); `network`, `gui`, `browser` (implemented, roadmap) |
| `ToolDecision` | `allow` / `ask` / `deny` |
| `ApprovalOutcome` | `approved` / `denied` / `timeout` / `cancelled` |

`validate_arguments(args, schema)` is a small JSON-schema subset validator
(object/string/integer/number/boolean/array, required, min/max lengths and
bounds). Invalid arguments raise `ToolValidationError`.

## 3. Registry (`greatsage/tools/registry.py`)

- `register(tool)` rejects duplicate ids (`ServiceError`) and invalid
  `input_schema`/`output_schema` (`ToolValidationError`).
- `get(tool_id)` raises `ToolNotFoundError` for unknown ids.
- `list_ids()` returns registered ids; `describe(tool_id)` returns the full
  declaration (id, name, description, version, risk_level, category,
  capabilities, input_schema, output_schema).
- `health()` reports `{"status", "tool_count", "tools"}`.

`register_default_tools()` (`greatsage/tools/defaults.py`) registers the Phase 4
foundational set (see §8).

## 4. Policy and Modes (`greatsage/tools/policy.py`)

`SecurityPolicy.from_config(config)` builds the policy from
`security.mode`, `tools.allowed_roots`, `tools.denied_roots`, and the
tool-category default risk levels.

| Mode | Meaning |
|---|---|
| `normal` (default) | risk matrix below (low auto-approved when `allow_auto_approve_read`) |
| `lockdown` | only SAFE tools allowed; everything else denied |
| `personal` | daily preset: as `normal`, plus `medium` file writes (inside allowed roots), network research, and browser opens auto-allowed; screen/sensor tools stay ASK-gated |
| `development` | as `normal`, plus all `medium` tools auto-allowed (including screen/sensor) |

Risk → decision matrix (other modes):

| Risk | `normal` | `personal` | `development` |
|---|---|---|---|
| `safe` | ALLOW | ALLOW | ALLOW |
| `low` | ALLOW when `allow_auto_approve_read` (default true), else ASK | same as `normal` | ALLOW when `allow_auto_approve_read`, else ASK |
| `medium` | ASK | ALLOW (ASK for `gui.screenshot`, `vision.capture`, `vision.locate`, `vision.read`) | ALLOW |
| `high` | ASK | ASK | ASK |
| `critical` | DENY | DENY | DENY |

In `lockdown` mode only `safe` tools are ALLOWed; everything else is DENYed
in every mode.

Rules:

- `critical` tools are denied in **every** mode.
- `lockdown` mode allows only `safe` tools.
- `personal` mode keeps screen captures and OCR (`gui.screenshot`,
  `vision.capture`, `vision.locate`, `vision.read`) ASK-gated even though they
  are `medium`, preserving the voice/vision threat model; all hooks (allowed
  roots, protected files, shell classifier, secret arguments) still apply.
- A policy `ASK` with no approval provider configured is denied
  (`ToolPermissionDeniedError`).
- Denials carry a machine-readable reason, e.g. `"lockdown"`, `"allowed
  roots"`, `"denied root"`, `"protected file"`, `"dangerous"`, `"forbidden"`,
  `"requires approval"`, `"credential"`.

### Hooks (they only tighten, never loosen)

- **PathSecurityHook** (`greatsage/tools/pathsecurity.py`): canonicalizes every
  declared path argument (absolute/relative/`~` expansion), resolves both
  sides of the containment check before comparing them (so `..` cannot escape
  a root lexically), denies paths outside `allowed_roots` or inside
  `denied_roots`, and denies access to
  protected files on **every** declared path argument (including
  `shell.execute`'s `cwd`, Phase 9): `sage-memory.db` (+ `-wal`/`-journal`/`-shm`
  sidecars), `sage-audit.log`, `sage.yaml`, `.env`, `.env.*`, `.envrc`, and any
  path whose stem is `secret`/`token`/`credential`/`api_key`/`password`/
  `private_key`. Committed templates (`.env.example`, `.env.sample`,
  `.env.template`) stay readable. Directories are never treated as protected.
- **ShellCommandHook** (`greatsage/tools/shell_classifier.py`): classifies the
  first token of a `shell.execute` command — `safe` / `restricted` /
  `dangerous` / `forbidden` — case- and `.exe`-insensitive. `safe` commands
  keep the risk, `restricted` escalate to `medium`, `dangerous` escalate to
  `high`, `forbidden` are denied outright (e.g. `format`, `diskpart`, `reg`,
  `bcdedit`, `shutdown`, `del`/`rm`/`rmdir`, `format`). Phase 9: OS installers
  (`msiexec`, `winget`, `choco`, `scoop`), script-host/LOLBin binaries
  (`mshta`, `wscript`, `cscript`, `bitsadmin`, `schtasks`, `wevtutil`,
  `regsvr32`, `cmstp`, `takeown`) are `dangerous`; obfuscated
  `powershell -EncodedCommand` (`-enc`/`-ec`) is `forbidden`; `git config` is
  `restricted` (credential-helper vector), not read-only.
- **SensitiveArgumentHook**: denies arguments whose keys look like
  credentials (`.env`-style markers, `api_key`, `password`, `token`, …) and —
  Phase 9 — `env` mapping entries with secret-shaped keys *or*
  high-confidence secret-format values, plus `command` argv items matching a
  secret format (`greatsage/tools/redaction.py`). Ordinary prose is never denied;
  only `sk-…`, `ghp_…`/`github_pat_…`, `xox…`, `AKIA…`, PEM private-key
  blocks, and JWT-shaped values trigger.

## 5. Environment and Execution Bounds (`greatsage/tools/environment.py`)

- `scrub_environment(environ)` removes Great Sage secret variables
  (`GREATSAGE_*_KEY`, `*_TOKEN`, `*_SECRET`, `*_PASSWORD`, `.env` markers) from
  the environment tools see. Secret-shaped keys are matched with a
  case-insensitive marker check (including plural forms like `credentials`).
- `merge_environment(base, overrides)` rejects non-string values and
  secret-shaped keys — a tool can never smuggle secrets into its own
  environment.
- No tool ever uses `shell=True`; subprocesses are launched with explicit
  argument lists (`subprocess.run(..., shell=False)`).
- Every execution carries a timeout (`tools.execution_timeout_seconds`,
  default 30 s) and bounded output (`tools.max_output_bytes`, default 64 KiB);
  oversized results are replaced with a truncated marker and flagged in
  `result.metadata`.
- `system.info` output is serialized through the env scrubber before it can
  leak environment values.

## 6. Approvals (`greatsage/tools/approval.py`)

`ApprovalProvider` is an abstract base: `request_approval(request, tool,
reason) -> ApprovalOutcome`. The CLI installs a provider that grants approval
only when `--approve` is passed; the runtime leaves it to the caller (UI,
agent harness) to install a provider. With no provider and an `ASK` decision,
the request is denied — a fail-closed default.

## 7. Built-in Tools (Phase 4 set)

| Tool | Risk | Purpose |
|---|---|---|
| `filesystem.list` | safe | list directory entries (optionally recursive, bounded) |
| `filesystem.stat` | safe | file/directory metadata, including symlink target and target existence |
| `filesystem.read` | low | read a text file, bounded by output limit; optional 1-based `start_line`/`end_line` range |
| `filesystem.search` | low | bounded literal/regex content search; optional file-name `path_glob`; skips hidden, binary, and protected files |
| `filesystem.mkdir` | low | create a directory tree (idempotent, never removes) |
| `filesystem.write` | medium | atomic write (or non-atomic with `atomic=false`), content capped, parent required |
| `process.list` | safe | running processes via `tasklist` |
| `process.info` | safe | single-process state by pid: name, memory, session, status, CPU time (read-only) |
| `system.info` | safe | OS/CPU/RAM/storage/GPU/Great Sage version (read-only) |
| `shell.execute` | high* | run a command with explicit argv; `*` final risk after classifier |

## 7b. Built-in Tools (roadmap additions)

| Tool | Risk | Purpose |
|---|---|---|
| `network.fetch` | medium | bounded read-only HTTP(S) GET; text only, no credentials, binary refused |
| `network.search` | medium | web search returning ranked results (`title`/`url`/`snippet`, default 5, max 10) via Bing's RSS endpoint with an en-US market; results are redacted/bounded and only plain http(s) links are kept. Use `network.webfetch` to read a result. |
| `network.webfetch` | medium | OpenCode-compatible fetch (`url`, `format` = `markdown`/`text`/`html`, optional `timeout` 1–120 s): browser Accept headers, manual redirects (max 10), one Cloudflare-challenge retry, 5 MiB body cap, OpenCode MIME rules, stdlib HTML→Markdown conversion, secrets redacted, output bounded by `tools.max_output_bytes` |
| `network.research` | medium | bounded parallel research: 1–4 queries searched concurrently, top results fetched concurrently (max 6 unique pages), deduplicated, redacted and merged into one cited brief fitted to `tools.max_output_bytes`; public targets only |
| `analysis.forecast` | safe | deterministic seeded PERT Monte Carlo over 1–20 low/most-likely/high estimates: per-item expected values, total mean and p10/p50/p90, optional chance of meeting a target; pure stdlib math, no AI or network |
| `browser.open` | medium | open one validated public http(s) URL in a Google Chrome tab; no shell, no page automation |
| `browser.search` | medium | open a fixed DuckDuckGo search in Chrome for a bounded query (opens a tab only; returns no results) |
| `homeassistant.states` | low | read entity states (needs `HA_BASE_URL` + `HA_TOKEN` env) |
| `homeassistant.call` | high | invoke a service — acts on the home, always ASK-gated |
| `gui.screenshot` | medium | capture primary monitor; metadata unless saved inside allowed roots |
| `gui.click` | high | click at coordinates (Windows-only, always ASK-gated); optional `verify=true` reports whether the screen changed; optional `window` binds the action to a foreground title |
| `gui.type` | high | type into focused window, capped (Windows-only, always ASK-gated); optional `verify=true` reports whether the screen changed; optional `window` binds the action to a foreground title |
| `voice.listen`/`speak`/`wake` | safe | transcription, synthesis, wake-word check (bounded, metadata-only outputs) |
| `vision.capture`/`locate` | medium | capture a bounded screen frame (`monitor` = `primary`, `all`, or a 1-based number; default 320x200, max 1600x1000, 6 MiB) + local VLM grounding (metadata + regions, never pixels); `locate` captures and grounds in one ask-gated call with numbered pixel centers already offset to screen coordinates (`origin_x`/`origin_y`) |
| `vision.read` | medium | capture + local Windows OCR in one ask-gated call; returns redacted text lines with clickable screen centers and monitor metadata, never pixels or saved files |
| `vision.ocr` | safe | local Windows OCR over a stored BMP frame the caller already has; returns bounded, secret-redacted text + numbered lines with frame-relative centers (never pixels) |
| `vision.describe`/`compare` | safe | ground or compare BMP frames the caller already has (metadata + regions, never pixels) |

`filesystem.search` walks a file or directory with `followlinks=False`,
resolves each candidate, and skips anything outside the search root,
protected files, hidden names, binary data, and common vendor/cache
directories. It caps results (default 50, max 200), files (default 500, max
2000), per-file bytes (256 KiB), total bytes (8 MiB), and wall time (10 s),
and reports `truncated` plus scanned counts. Matched lines are secret-redacted
and capped at 300 characters. An optional `path_glob` (for example `*.py`)
filters candidates by file name before any content is read; a single-file
root that does not match the glob yields no matches.

`filesystem.stat` keeps the final path component unresolved so a symlink is
reported as such: `is_symlink`, `link_target`, and `target_exists` are
returned, and a broken link still reports `is_symlink: true` with
`exists: false`. The security policy still resolves the raw argument before
root checks, so a link whose target escapes the allowed roots is denied.

`process.info` reads one process with `tasklist /V` and reports `status`,
`cpu_time`, `session_name`, and `session_number` in addition to name and
memory. The user name and window title from `tasklist` are deliberately not
exposed — both can carry personal data or secrets.

`filesystem.read` accepts optional 1-based `start_line` and inclusive
`end_line` arguments. Ranged reads stream lines, cap a single line at 1 MiB,
and still honor `max_bytes`; `line_start`/`line_end` report the range actually
returned, and `truncated` is true when a cap stopped the range early. The
binary-file refusal probes the first 4096 bytes even when the requested range
starts later.

`network.search`, `network.fetch` and `network.webfetch` resolve the target
host and reject loopback, private, link-local, metadata, multicast, reserved,
and other non-global addresses; every redirect is revalidated before it is
followed. `network.search` returns only URLs/titles/snippets as data — it never
fetches a result link itself, and returned links are restricted to plain
http(s) URLs without credentials. `browser.search` opens a Chrome tab and
returns no results; the tool description says so explicitly so models choose
`network.search` when they need to read results.

`network.webfetch` is a behavioural 1:1 port of OpenCode v2.5.1's `webfetch`
tool, translated to the standard library (`greatsage/tools/html_markdown.py`):
the same inputs (`url`, `format` = `text`/`markdown`/`html` defaulting to
`markdown`, optional `timeout` default 30 s / max 120 s), browser-style
`Accept` and `Accept-Language` headers per format, a manual redirect loop for
301/302/303/307/308 (fragment dropped, relative `Location` resolved, maximum
10 hops), one retry with an honest fallback User-Agent when a response is
Cloudflare's `403` + `cf-mitigated: challenge`, a 5 MiB body cap (declared
`Content-Length` and streamed bytes), and OpenCode's MIME rules (image and
non-textual file types are refused; textual types pass through). HTML
responses are converted by a stdlib port of OpenCode's HTML→Markdown
converter — headings, emphasis, links, images, lists, tables, blockquotes,
code fences, definition lists, details/hidden suppression, and deterministic
depth/byte guards — while `format: text` uses its visible-text extractor and
`format: html` returns the raw document. Output is `{"contentType", "output"}`
(relative link hrefs are preserved exactly as written, not rewritten against
the base URL), with format/final URL/truncation in result metadata.

Great Sage deliberately keeps stronger safety than the OpenCode reference:
only public targets and no credentials are allowed on the initial URL and on
every redirect, the tool remains `medium`/ASK-gated, secret-shaped content is
redacted in the output, and large results are cut to a preview with a
truncation marker so they fit the configured `tools.max_output_bytes` limit.
No JavaScript is executed: pages that render their content client-side still
need a browser or an opt-in rendering service.

`network.research` is a bounded fan-out over the same public-target rules as
`network.search` and `network.webfetch`. It accepts 1–4 unique queries (each
capped at 200 characters), runs the searches in a small thread pool, then
fetches up to `fetch_top` (default 2, max 3) top results per query with the
total capped at 6 unique pages. Every URL is validated public-only before a
fetch; a failed search or page becomes a bounded, redacted error entry instead
of failing the whole brief (unless every query failed). Pages are converted
with the same HTML→Markdown path as `network.webfetch`, secret-redacted,
truncated to a bounded excerpt, and the merged JSON output is shrunk
(binary-search over excerpt length) so it fits `tools.max_output_bytes`.
Still `medium` risk and ASK-gated.

`analysis.forecast` is a pure-stdlib, deterministic PERT Monte Carlo tool for
estimates (one or more items, each `{name, low, likely, high}` with
`low <= likely <= high`). It runs 100–20,000 seeded trials (default 5,000),
reports each item's expected value plus total mean and p10/p50/p90, and with
an optional `target` returns the probability the total stays at or below it.
No AI call, no network, no clock dependence: identical arguments return the
same result. Declared `safe`.

`browser.open` and `browser.search` share the same URL policy but hand the
validated URL to Google Chrome instead of fetching it. Chrome is located via
PATH, the Windows App Paths entry, or the standard install directories, and is
started with an explicit argument vector (never a shell). Both tools are
`medium` risk and therefore ASK-gated in `normal` mode. They open a tab only:
no page reading, clicking, form filling, or CDP automation yet. Chrome follows
redirects itself, so the initial URL is validated but a public page may still
redirect to a local target visible in the browser; the user sees the final
address. A search uses a fixed DuckDuckGo URL and a 500-character query cap.

`vision.capture`, `vision.locate`, and `vision.read` are `medium` risk: in the
default `normal` security mode they require approval, matching
`gui.screenshot` and `docs/SECURITY_MODEL.md` section 11. A capture inside an
agent run therefore pauses for a human decision; non-interactive runs deny it.
`vision.describe`, `vision.compare`, and `vision.ocr` only read BMP frames the
caller already has, so they stay `safe`.

`vision.locate` combines capture and grounding in one ASK-gated call: it
returns the capture metadata, a bounded summary, and numbered regions with
pixel `center_x`/`center_y` values ready for `gui.click`. When capturing a
non-primary monitor or `all`, those centers already include the capture's
virtual-screen origin (`origin_x`/`origin_y` in the output), so they can be
passed straight to `gui.click`. An optional absolute `output_path` saves the
BMP for later `vision.compare`; the path is still subject to allowed-root and
protected-file policy before execution.

**Perception breadth (multi-monitor, larger captures, OCR).**
`vision.capture`, `vision.locate`, `vision.read`, and the CLI `vision capture`
accept `monitor` = `primary` (default), `all` (bounding box of every monitor),
or a 1-based monitor number. GDI capture enumerates monitors via
`EnumDisplayMonitors` and reports `monitor_count`, `origin_x`, `origin_y`, and
the bounded monitor layout; the stub backend has one synthetic monitor and
rejects other indices. Dimension caps are 1600x1000 with a 6 MiB default
image cap (12 MiB ceiling), and all captures remain ASK-gated. Local OCR uses
Windows' built-in `Windows.Media.Ocr` through a bounded PowerShell child with
an explicit argv list and timeout — no shell, no network, no model download;
`GREATSAGE_VISION_OCR` (`auto` | `stub` | `windows`) overrides backend
selection. The stub OCR backend is honestly unavailable and never fabricates
text. Recognized text is untrusted, secret-dense screen content: lines and
total characters are capped, high-confidence secrets are redacted, and the
text is returned only in the tool result (never events, logs, or memory) with
no pixel bytes. `vision.read` is not auto-approved by a `--control-window`
session; stored-frame inspection (`vision.ocr`) remains SAFE like
`vision.describe`.

Visual verification is opt-in and metadata-only. `gui.click`/`gui.type` with
`verify=true` capture an ephemeral frame before and after the action (within
the already-approved HIGH call), wait `wait_ms` (0–3000, default 400), and
return `screen_changed`, `change_ratio`, `changed_pixels`, and a summary such
as `NOTHING CHANGED`. Pixel bytes are never returned, saved, logged, or
published in events. `vision.compare` performs the same bounded comparison on
two user-supplied BMP paths and is SAFE/READ-class. A failed pre-action
capture aborts the action; a failed post-action capture still reports the
action as successful but `verified=false` with `verify_error`. Regions are
bounded (default 6, max 32) and ordered by changed-pixel count.

`gui.click`/`gui.type` also accept an optional `window` title substring. When
present, the tool reads the foreground window title and fails before acting if
the title does not contain the expected text (case-insensitive). This binds an
approved action to the window the operator intended; it does not grant
approval by itself.

A **scoped control session** is an explicit operator grant:
`greatsage agent run --control-window TITLE` installs
`ScopedControlApprovalProvider` for that run. It auto-approves `gui.click` and
`gui.type` only when the request names exactly that window, plus metadata-only
`gui.screenshot` / `vision.capture` / `vision.locate` calls (no saved pixels),
for at most `--control-minutes` (default 5, max 15) and
`--control-actions` (default 20, max 100). Every other ASK-level tool is
denied, and the GUI tool still verifies the foreground window before acting.
The grant lives only in that process: `Ctrl+C` cancels the run and the session
ends. `--control-window` and `--interactive` are mutually exclusive.

Game-automation note: the `gui.*` tools are hands, not a player. Botting
violates most games' terms (Supercell bans CoC botting accounts), so
unattended game loops need explicit per-game operator approval — see
`docs/ROADMAP.md` rule 6. There is deliberately no silent auto-play path.

Intentional absences: **no `filesystem.delete`/`remove` tool** and **no
`process.terminate`/`kill` tool** (spec §20, §22). Browser page automation
(CDP), tab management, and form filling are not implemented yet; `browser.*`
opens validated URLs only.

## 8. Configuration

```yaml
security:
  mode: normal                    # normal | lockdown | personal | development
  allow_auto_approve_read: true   # auto-approve `low` risk (default true)
tools:
  working_directory: C:/GREATSAGE/workspaces   # explicit cwd for every tool
  execution_timeout_seconds: 30.0
  max_output_bytes: 65536
  allowed_roots: [C:/GREATSAGE/workspaces]     # path checks apply here
  denied_roots: []                          # explicit denials win
  terminal:
    default_risk: LOW_WRITE                 # base risk for shell.execute
  browser:
    default_risk: READ                      # base risk (browser tools: medium)
```

Environment overrides use the double-underscore convention, e.g.
`GREATSAGE_TOOLS__ALLOWED_ROOTS`, `GREATSAGE_SECURITY__MODE`.

## 9. CLI (`greatsage tools`)

```text
greatsage tools list [--config PATH] [--json]      → every registered tool
greatsage tools info ID [--config PATH] [--json]   → one tool declaration
greatsage tools health [--config PATH] [--json]    → service health + mode
greatsage tools execute ID [--json] [--approve]    → run one tool through the
        [--session-id SID] [--config PATH]      →   full security pipeline
        [key=value ...]
```

- `tools execute` uses `ToolService.execute` — the identical pipeline agents
  use. Medium/high-risk tools without `--approve` fail with "no approval
  provider configured" (exit 1); denied commands/paths exit 1 with the denial
  reason; invalid arguments or unknown tools exit 2.
- `--json` prints the full `ToolResult` (including `metadata` and
  `duration_ms`); text mode prints a summary.
- Audit events for CLI executions are published exactly like AI executions.

## 10. Audit Events (spec §32-33)

Published by the service on the event bus (source `tools`); payloads carry
`request_id`, `tool_id`, `risk_level`, `source`, `session_id`, `task_id` —
and never complete sensitive arguments:

| Event | Meaning |
|---|---|
| `TOOL_REQUESTED` | attempt starts (unknown tool → immediately `TOOL_FAILED`) |
| `TOOL_ALLOWED` | policy allowed (directly or after approval) |
| `TOOL_APPROVAL_REQUESTED` | policy asked; awaiting approval |
| `TOOL_APPROVED` / `TOOL_REJECTED` | approval provider outcome |
| `TOOL_STARTED` | execution began |
| `TOOL_COMPLETED` / `TOOL_FAILED` | execution outcome (+ `duration_ms`, `error`) |
| `TOOL_DENIED` | every denial, with reason |

Publisher failures are logged and never break execution; without a publisher
nothing is emitted (CLI/unit tests), but the decision flow is unchanged.

## 11. Failure Isolation

`ToolService.start()` never raises: configuration problems leave the service
`unavailable` with a detail string while the rest of the runtime keeps
working. The service registers a `tools` runtime health check — HEALTHY when
healthy or disabled, UNHEALTHY when unavailable. A `system.info`-style crash
inside a tool becomes a failed result with `error`, never a crashed process.

## 12. Out of Scope (Phase 4)

The AI tool-calling loop (model chooses tools from `AIRequest.tools`) shipped
as Phase 5A (`docs/AGENTS.md`) and OpenCode delegation of tool calls shipped
as Phase 5B (`greatsage/delegation/`). Network tools (`network.fetch`,
`network.search`, `network.webfetch`, `homeassistant.*`) and GUI tools
(`gui.*`) shipped as roadmap additions (§7b); browser open/search tools were
added later and still open validated URLs only (`browser.search` opens a tab
and returns no results — use `network.search` to read results). Deleting
files and killing processes are intentionally impossible through the tool
system.

## 13. MCP Transport (post-Phase 10)

`greatsage mcp serve --stdio` exposes only `mcp.allowed_tools` to an MCP
client. It is a transport adapter, not a parallel pipeline:

- `tools/list` reads the registry declarations for allowlisted tools.
- `tools/call` builds a normal `ToolRequest` (`source="mcp"`) and calls
  `ToolService.execute`; the same registry validation, policy, path checks,
  approval gate, execution bounds, and `TOOL_*` events apply.
- The stdio server has no approval provider, so `ASK` is denied.
- The default allowlist is read-only: list/stat/read files, list/info
  processes, system info. `shell.execute`, write tools, and `gui.*` are not
  exposed by default.
- MCP tool names are namespaced (`greatsage_system_info`); unlisted names are
  rejected without touching the registry.
- `greatsage chat` is intentionally excluded: it never receives tool
  definitions (`tools=None`), even when MCP is enabled.