# Python Engine Restoration & Web Observatory Integration Plan

> **Implementation status:** Step 1 is complete on branch
> `integrate/python-engine-web` (Python engine at repo root; Node.js
> Observatory in `web/`; Python suite + web `npm test` 32/32 green; nightly
> gate restored). Steps 2–5 (the live `GREATSAGE_PYTHON_URL` bridge and
> preview-only simulation gate) remain to be built.

> **Core invariant:** **Python stays the sole authority.**
> All security policy checks (`ALLOW` / `ASK` / `DENY`), path/command checks,
> human approvals, SQLite persistence, append-only audit logs, MCP, scheduler,
> voice/vision sensors, and real tool execution live exclusively inside the
> Python engine (`greatsage/`). The Node.js Observatory (`server.mjs` +
> `public/`) is strictly a presentation layer and optional provider/UI proxy.

---

## 1. Why the full Python engine was NOT restored from inside this workspace

This AI Studio container holds only the Node.js Observatory web app plus the
two upgraded Textual TUI files (`greatsage/code/widgets.py` and
`greatsage/code/app.py`). It is **not** a `.git` repository and does **not**
contain your local Windows Python engine (`greatsage/core/`, `greatsage/tools/`,
`greatsage/control/`, `nightly.py`, `pyproject.toml`, or `tests/unit/`).

Rather than fabricating placeholder Python files, restore the real, tested
Python engine straight from your local machine or GitHub history into a clear
branch/layout using the steps below.

---

## 2. Restore the full Python engine to a clean branch/layout

From your local repo (`C:\GREATSAGE\app` or a clean clone of your GitHub repo):

```powershell
# 1. Inspect the commit before the web-only sync replaced/omitted Python files
git log --oneline -n 20

# 2. Preserve the current web Observatory on its own branch
git checkout -b web-observatory
git push -u origin web-observatory

# 3. Create an integration branch rooted at your last full Python commit
git checkout -b integrate/python-engine-web <LAST_PYTHON_COMMIT>

# 4. Option A (recommended): keep Python at repo root and place the web UI in web/
mkdir web
git checkout web-observatory -- server.mjs package.json package-lock.json lib public data/tools.json tests docs/PYTHON_WEB_INTEGRATION.md
Move-Item server.mjs, package.json, lib, public, data, tests web\

# 5. Bring in the upgraded Textual TUI files
git checkout web-observatory -- greatsage/code/widgets.py greatsage/code/app.py

# 6. Verify BOTH suites stay intact
.\.venv\Scripts\python.exe -m pytest            # 2,138 Python tests
cd web; npm install; npm test                   # 32/32 web tests
```

*(Option B: if you prefer keeping the web UI at root for AI Studio sync, place
the full Python package under `python-engine/` instead — both stay completely
isolated with zero filename collisions in `tests/` or `data/`.)*

---

## 3. Target runtime architecture (no simulated tools in live mode)

```text
Browser Observatory (public/)
        │  same-origin HTTP / SSE + per-session token
        ▼
Node.js Observatory Server (server.mjs, port 3000)
  ├── Chat / provider picker / attachments / doc preview  (UI & provider features)
  ├── Preview mode (NO backend URL): read-only sandbox + clear "DEMO STUB" banner
  └── Live mode (GREATSAGE_PYTHON_URL=http://127.0.0.1:8765):
        forwards all state, tool, plan, task, agent, approval, memory, audit
        requests directly to Python loopback — NEVER calls executeSimulatedTool()
        ▼
Python Control Plane (`greatsage serve --port 8765`, loopback only)
  └── ToolService → SecurityPolicy → ApprovalBroker → Executor → AuditLog + SQLite
```

### Key boundary rules
1. **Zero policy bypass:** Node.js never executes shell, filesystem writes,
   GUI clicks, voice capture, or vision capture directly.
2. **Loopback + token only:** Node forwards the per-process loopback token
   from `greatsage serve` (`GREATSAGE_PYTHON_TOKEN` or runtime header). No CORS
   wildcard, no remote unauthenticated bind.
3. **Fail-closed:** If `GREATSAGE_PYTHON_URL` is configured and Python is
   unreachable, return `503 Service Unavailable` with an honest status message
   instead of silently falling back to `executeSimulatedTool()`.
4. **Honest preview badge:** Only when `GREATSAGE_PYTHON_URL` is unset (cloud
   preview / demo mode) may `executeSimulatedTool()` run — and responses keep
   `simulated: true` visibly surfaced in the UI.
5. **Single source of truth for tools:** Export the real registry from Python
   (`greatsage tools list --json`) to generate/refresh `data/tools.json` so the
   66-tool catalog and risk levels never drift.

---

## 4. Endpoint mapping (Web Observatory → `greatsage serve`)

| Web UI feature | Node route | Python backend authority (`127.0.0.1:8765`) |
|---|---|---|
| Health & subsystems | `GET /api/overview`, `/api/system` | `GET /api/overview`, `/api/system` |
| Tool catalog & risk levels | `GET /api/tools` | `GET /api/tools` (`ToolRegistry`, read-only) |
| Dynamic tool routing | `POST /api/tools/route` | Local token-trimming preview (filters Python catalog; grants no authority) |
| Agent runs & live timeline | `POST /api/agent/run`, `GET /api/agent/...` | `AgentOrchestrator` via `ToolService.execute` |
| Approvals queue & decisions | `GET /api/approvals`, `POST /api/approvals/:id` | `ApprovalBroker` (pending-only, one-shot, `critical` denied) |
| Plans & tasks | `/api/plans/*`, `/api/tasks/*` | Deterministic planner + `TaskRunner` (`READY` gate) |
| Memory (metadata-first) | `/api/memory/*` | SQLite `memory.db` (content revealed only on explicit call) |
| Audit log & runtime logs | `GET /api/audit`, `GET /api/logs` | Append-only redacted audit log + bounded log tail |
| Voice / Vision / Scheduler / Delegation | `/api/services/*` | Python subsystem health + explicit ASK-gated actions |

---

## 5. Implementation sequence (small, verifiable steps)

1. **Restore branch & verify green baselines**: Run Section 2 so both the
   Python suite and `web/` `npm test` (32/32) pass on `integrate/python-engine-web`.
2. **Add `GREATSAGE_PYTHON_URL` proxy module** (`lib/python-bridge.mjs`):
   forwards `/api/*` state/tool/approval/audit/memory/plan/task requests to
   `127.0.0.1:8765` with loopback validation, timeouts, secret redaction, and
   fail-closed `503` handling.
3. **Gate `executeSimulatedTool()`**: Throw/refuse whenever
   `GREATSAGE_PYTHON_URL` is set; use it only in explicit demo/container mode.
4. **Sync `data/tools.json` from Python**: Add a one-command script
   (`greatsage tools list --json > web/data/tools.json`) so risk levels and
   tool IDs match the real Python registry verbatim.
5. **Run end-to-end verification on Windows**:
   - Start `greatsage serve --port 8765`
   - Start Observatory with `GREATSAGE_PYTHON_URL=http://127.0.0.1:8765 npm start`
   - Verify a `safe` read returns real host data, a `medium`/`high` tool pauses
     for a real one-shot approval card, a `critical` tool is denied, and every
     event lands in the real Python audit log.
