# Python Engine & Web Observatory Integration

> **Implementation status:** Complete on branch `integrate/python-engine-web`.
> The real Python engine lives at the repo root; the Node.js Observatory
> lives in `web/`. The live loopback bridge (`GREATSAGE_PYTHON_URL`) and the
> preview-only simulation gate are implemented and verified end to end on
> Windows (see §6). Python remains the sole authority.

> **Core invariant:** **Python stays the sole authority.**
> All security policy checks (`ALLOW` / `ASK` / `DENY`), path/command checks,
> human approvals, SQLite persistence, append-only audit logs, MCP, scheduler,
> voice/vision sensors, and real tool execution live exclusively inside the
> Python engine (`greatsage/`). The Node.js Observatory (`web/server.mjs` +
> `web/public/`) is strictly a presentation layer and optional provider/UI proxy.

---

## 1. Layout

```text
C:\GREATSAGE\app\
├── greatsage\            Python engine (sole authority)
├── config\               Python config (sage.example.yaml; sage.yaml local-only)
├── tests\                Python test suite
├── nightly.py            Nightly stability gate
└── web\                  Node.js Observatory (presentation)
    ├── server.mjs
    ├── lib\python-bridge.mjs
    ├── scripts\sync-tools.mjs
    ├── data\tools.json   Generated from Python registry (31 tools)
    ├── public\           Dashboard UI
    └── tests\            Node test suite
```

Restore/verify from a clean checkout:

```powershell
.\.venv\Scripts\python.exe -m pytest            # full Python suite
cd web
npm install --no-package-lock
npm test                                        # web suite (41 tests)
npm run build
npm run sync:tools                              # refresh data/tools.json from Python
```

---

## 2. Runtime architecture (no simulated tools in live mode)

```text
Browser Observatory (web/public/)
        │  same-origin HTTP + per-server token (X-GreatSage-Token)
        ▼
Node.js Observatory Server (web/server.mjs, port 3000)
  ├── Chat / provider picker / attachments / tool routing   (local UI & provider features)
  ├── Preview mode (GREATSAGE_PYTHON_URL unset):
  │     read-only sandbox + simulated tools clearly marked `simulated: true`
  └── Live mode (GREATSAGE_PYTHON_URL=http://127.0.0.1:8765):
        forwards authority routes directly to Python loopback — NEVER calls
        executeSimulatedTool(); unreachable Python → HTTP 503 fail-closed
        ▼
Python Control Plane (`greatsage serve --port 8765`, loopback only)
  └── ToolService → SecurityPolicy → ApprovalBroker → Executor → AuditLog + SQLite
```

### Key boundary rules

1. **Zero policy bypass.** Node.js never executes shell, filesystem writes,
   GUI clicks, voice capture, or vision capture directly. Every tool execution
   crosses Python `ToolService.execute`.
2. **Loopback + token only.** `GREATSAGE_PYTHON_URL` is validated at startup;
   non-loopback hosts, credentials, paths, queries, and hashes are refused
   (exit 1, no fallback to preview). The bridge reads the per-process Python
   page token from the `GET /` HTML `<meta name="greatsage-token">` tag (or
   uses explicit `GREATSAGE_PYTHON_TOKEN`), re-reads once on HTTP 403, and
   never logs the token.
3. **Fail-closed.** When `GREATSAGE_PYTHON_URL` is set and Python is
   unreachable or rejects auth, authority routes return `503` with an honest
   error (`python_bridge_unreachable`, `python_bridge_auth`, …). There is no
   silent fallback to simulated results.
4. **Honest preview badge.** Only when `GREATSAGE_PYTHON_URL` is unset may
   `executeSimulatedTool()` run; state/run/tool results carry
   `simulated: true` and the UI shows `PREVIEW · simulated`. Live responses
   carry `simulated: false` and the UI shows `LIVE · Python authority`.
5. **Preview-only mutations refused in live mode.** Node-only routes return
   `501 live_mode_unsupported` instead of touching live state:
   - `POST /api/memories/ingest/preview|commit`
   - `POST /api/memories/media-summary/preview|commit`
   - `POST /api/memories/recall-preview`
   - `POST /api/sync/import`
6. **Single source of truth for tools.** `npm run sync:tools`
   (`web/scripts/sync-tools.mjs`) runs Python `greatsage tools list --json` and
   writes `web/data/tools.json`. The real registry has **31 tools**
   (`safe: 11, low: 5, medium: 11, high: 4, critical: 0`), not 66.

---

## 3. Endpoint mapping (Web Observatory → `greatsage serve`)

The Python control plane exposes `/api/state` (not `/api/overview`) and
`/api/activity` (not `/api/audit`). The bridge maps only real Python routes:

| Web UI feature | Node route | Python endpoint (`127.0.0.1:8765`) |
|---|---|---|
| State / HUD / health | `GET /api/state` | `GET /api/state` |
| Tool catalog | `GET /api/tools` | `GET /api/tools` (reshaped to Node view) |
| System / providers | `GET /api/system` | `GET /api/system` |
| Services health | `GET /api/services` | `GET /api/services` |
| Agent run / timeline | `POST /api/agent`, `GET /api/state` | `AgentOrchestrator` via `ToolService.execute` |
| Approval decide | `POST /api/approvals/:id/approve|reject` | `ApprovalBroker` (pending-only, one-shot) |
| Run cancel | `POST /api/agent/cancel` or `/api/run/cancel` | `POST /api/run/cancel` |
| Runs history | `GET /api/runs`, `GET /api/runs/:id` | Metadata-only `sage-agent-runs.db` |
| Plans | `GET/POST /api/plans`, `GET /api/plans/:id`, `POST .../approve|run` | Deterministic planner + `READY` gate |
| Tasks | `GET /api/tasks`, `GET /api/tasks/:id`, `POST .../cancel|resume` | `TaskService` |
| Workspaces | `GET /api/workspaces`, `POST /api/workspaces/scan` | `WorkspaceService` |
| Memory | `GET/POST /api/memories`, `GET .../:id`, `POST .../update|delete|reindex` | SQLite memory (content reveal explicit) |
| Activity / audit | `GET /api/activity` | Append-only redacted `sage-audit.log` |
| Runtime logs | `GET /api/logs` | Bounded `sage.log` tail |
| Voice / scheduler / delegation | `POST /api/voice/transcribe|speak`, `POST /api/schedules/tick`, `POST /api/delegation/:id/cancel` | Existing ASK-gated/loopback services |
| Dynamic tool routing | `POST /api/tools/route` | Local trimming preview over Python catalog (grants no authority) |
| Traces / evolution | `GET /api/traces/summary`, `GET /api/evolution` | Derived from live Python state/tools/runs |

Node-only features that stay local in live mode: chat (tool-free), provider
picker, attachment/doc preview, `/api/tools/route`, and
`/api/vision/validate-bounds`.

---

## 4. Live verification (Windows, December 30, 2026)

Run with `greatsage serve --port 8765 --config config/sage.yaml` and
`GREATSAGE_PYTHON_URL=http://127.0.0.1:8765 npm start` in `web/`. To prove
the full approval/execution pipeline offline, the verification used an
in-process fake NIM-compatible provider on loopback (`127.0.0.1:8799`) that
scripted real tool proposals; **no external model or network was called**.
The provider still went through Python's real `ToolService` pipeline.

Observed evidence:

- `GET /api/state` → `200`, `overall=HEALTHY`, `version=0.3.0`,
  `bridge.mode=live`, `simulated=false`, memory total 6.
- `GET /api/tools` → `31` tools, risks `safe:11, low:5, medium:11, high:4`.
- `GET /api/system` → real Windows host/Python 3.13.10 data, NIM provider
  `ready`, security mode/paths present.
- Safe run (`system.info` via real agent loop) → completed, real tool executed
  (`AgentToolCallCompleted:system.info`), final text carried the real host
  result.
- High-risk run (`shell.execute` `python --version`) → paused with a pending
  approval card (`risk_level=high`, redacted argument preview); approving once
  executed the command and returned `Python 3.13.10`.
- A second high-risk run was rejected → tool call failed, never executed.
- Forbidden command (`format C:`) → denied by policy
  (`command class forbidden: format`), never reached approval or execution.
- `/api/runs` and `/api/runs/:id` returned persisted metadata and tool ids.
- Every task's events (`ToolRequested`, `ToolApprovalRequested`,
  `ToolApproved`/`ToolRejected`/`ToolDenied`, `ToolStarted`,
  `ToolCompleted`) appeared in `C:\GREATSAGE\data\sage-audit.log`.
- `GET /api/services`, `/api/memories`, `/api/activity` all returned live
  Python data; memory list content stayed hidden.
- Bridge unit/integration tests prove unreachable Python returns `503` (no
  simulation), preview mode marks `simulated: true`, non-loopback URL refuses
  startup, and preview-only mutations return `501` in live mode.

No critical tool is registered; `critical` risk remains denied in every mode
by Python policy (covered by Python policy tests).

---

## 5. Verification commands

```powershell
# Python engine
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check greatsage tests nightly.py
.\.venv\Scripts\python.exe -m mypy greatsage nightly.py
.\.venv\Scripts\python.exe -m greatsage config validate --config config\sage.yaml

# Web Observatory
cd web
npm test          # 41 tests
npm run build
npm run sync:tools
```

Last verified: Python suite green, `ruff` clean, `mypy` clean (187 files),
config valid; web `41/41` tests passed, build/lint clean.

---

## 6. Remaining gates (separate from integration)

- **Vision-only Clash of Clans session:** not yet proven; requires operator
  consent, warm GPU grounding, a bounded run, and cleanup/watchdog close.
- **30 green local days:** nightly proof restarted at `1/30` on Dec 30, 2026
  after the previous streak broke; target through Jan 28, 2027.
