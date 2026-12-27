# Great Sage — Evolution Roadmap

> **Great Sage — wise one; state your query.**
> Stage 1 of the evolution is **Great Sage**: logic without ego —
> bounded tools, validated config, honest degradation, permissioned
> everything. It computes; it does not want.
>
> Promotion to **Raphael** follows the gates in `docs/EVOLUTION.md`.
> Status: substrate complete, all checks green; roadmap phases below
> build on it, never rewrite it.

## Laws (carried over, renamed)

1. Substrate is frozen — extend, never re-architect.
2. Zero-cost + local-first hold (`docs/DEPENDENCY_POLICY.md` — written
   justification per dependency; stdlib preferred).
3. Every new tool goes through `ToolService.execute` (no bypass); every new
   loop carries bounds, timeouts, audit.
4. Stubs stay honest until replaced: mock → real swaps flip the health
   detail string and the docs in the same commit.
5. **GitHub is read-only by default.** Study freely; downloading anything
   needs the operator's explicit permission, every time.
6. **Game automation needs the operator's ToS judgment.** Botting violates
   most games' terms. The `gui.*` tools are hands, not a player;
   unattended game loops ship only with explicit per-game approval and
   stay ASK-gated. (CoC approval granted 2026-09-10.)

## Great Sage era — shipped

- **Voice given** (Phase A): Whisper STT + Piper TTS + fuzzy wake-word
  (`greatsage voice health|listen|speak`); mocks remain the default,
  real engines opt-in via `config/sage.yaml`.
- **Memory deepened** (Phase B): Ollama `nomic-embed-text` provider,
  `memory search --semantic`, `memory reindex`, `memory digest`.
- **Chores begun** (Phase C, early): `greatsage/scheduler/`
  (`schedule add|list|remove|tick|health`), `network.fetch`,
  `homeassistant.states|call`, corrupt-DB quarantine.
- **Reach** (Phase F, early): Telegram bridge
  (`telegram health|listen`, `/briefing` `/status` `/screenshot`).
- **Hands** (Phase F, early): `gui.screenshot|click|type` (ctypes,
  Windows-only, always ASK-gated, no silent auto-play).

## Next: the Raphael gates (`docs/EVOLUTION.md`)

1. **Eyes** — local VLM grounding: screenshot → coordinates, verified
   live (the CoC loop plays a full session on vision alone).
   ◐ capture + guarded click loop verified 2026-12-20 on a real Clash of
   Clans window (17 pipeline tool calls, 8 verified clicks, clean close).
   Bounds bug fixed 2026-12-20 (regions/OCR lines extending past the frame
   are dropped, never clamped) and Ollama switched from CPU-only to 40-series
   CUDA (~1.7 s at 640×400, ~4.9 s at 1536×960); full vision-only session
   gate stays open pending replay.
2. **Always-on voice** — mic loop with wake-word + barge-in.
   ✅ built 2026-10-17 (`chat --always-on`: wake-gated loop with barge-in,
   `greatsage/voice/always_on.py`, offline-verified state machine/bounds);
   operator spoken mic test passed 2026-12-19 (`chat --test-mic`, default
   mic, peak RMS 852 — “Mic OK — levels look good”).
3. **Wired brain** — a real LLM drives the bounded agent loop end-to-end.
   ✅ demonstrated live 2026-10-16 (`agent run`, local Ollama,
   `llama3.2:1b` and the configured default `llama3.1:8b` both
   tool-calling through the full security pipeline).
4. **Recall gating** — memory decides for itself what to surface.
5. **30-day stability** — nightly green, zero silent fallbacks.
   ◐ day 8/30 scheduled green runs (2026-12-19–2026-12-26 in `Asia/Kolkata`;
   daily task wakes at 03:00 with 12:30/20:00/logon `--if-needed` catch-up
   triggers; accidental wrong-cwd manual run at `2026-12-25T17:13:13Z` logged
   a false `FAIL` on top of the passing scheduled run).

## Progress log

| Date | Increment | Status |
|---|---|---|
| 2026-09-05 | Roadmap written; `memory digest` | Committed, pushed (Sage era) |
| 2026-09-06 | Legacy models housed; `briefing` | Committed, pushed (Sage era) |
| 2026-09-08/09 | Scheduler, tools, Telegram, embeddings, real voice, quarantine | Committed, pushed (Sage era) |
| 2026-09-12/13 | **Rebrand P1–P4**: Great Sage surface, `greatsage/` package, GREATSAGE env/root/names, great-sage dist | This evolution |
| 2026-10-16 | OpenCode **v2 API** provider rewrite (Basic auth, prompt-then-poll, poll-based delegation); voice STT live (vosk); P0/P1 hardening (poll pacing, memory refs in agent prompt, voice/vision tools registered, env int_list, honest provider states, dead-code sweep); docs reconciliation; **gate 3 wired brain demonstrated** (`agent run` → `system.info` → answer, local Ollama) | This evolution |
| 2026-10-16 | **Eyes capture half**: real primary-monitor capture (GDI via shared `capture_primary_monitor_bmp`) behind the vision backend ABC with nearest-neighbor scaling, `GREATSAGE_VISION_BACKEND` selection, honest `backend=gdi` health; verified live (frame ≠ stub, pipeline 57ms) | This evolution |
| 2026-10-17 | **Eyes grounding half**: `OllamaGrounding` (local `moondream`) — stdlib BMP→PNG, bounded strict-JSON prompt (`num_predict` cap), tolerant region parsing (flat/box/array/truncated shapes, out-of-range dropped, never fabricated), `GREATSAGE_VISION_GROUNDING` selection; verified live: GDI capture → moondream → real coordinates through the tool pipeline (141ms capture, 7.5s grounding) | This evolution |
| 2026-10-17 | **Always-on voice loop built** (`greatsage/voice/always_on.py` + `chat --always-on`): wake-gated WAKE⇄CONVERSING state machine, one-breath wake+command, idle return, barge-in (polled detector stops playback), fully injectable + offline-tested; bug pass: semantic-filter parity, spec-fetch retry cap, honest loop outcomes | This evolution |
| 2026-10-17 | **Brain swap: Spark-X2.5-4B-Q8** (iFlytek/XHToken, Apache-2.0, native tools + 1M ctx) as the local model. Ollama upgraded 0.30.6→0.40.6 (`spark2_5` support); benchmark vs llama3.1:8b: agent task completed 12.7s vs 126s-failure, warm ~12 tok/s at 3.7 GB VRAM (llama spilled to CPU); chat runs `think=false` via request metadata (agent keeps deliberation); `config/sage.yaml` swapped | This evolution |
| 2026-11-21 | **Verified hands**: `gui.click`/`gui.type` can set `verify=true` to capture before/after frames within the approved HIGH call and report `screen_changed`, `change_ratio`, and `NOTHING CHANGED`; new SAFE `vision.compare`; top-down GDI BMPs accepted; `vision.describe` returns clickable pixel centers. Metadata only — pixels never enter results, events, or logs | PR #23 |
| 2026-11-23 | **Bounded code search**: `filesystem.search` (LOW) finds literal/regex matches in a file or directory with case sensitivity, result/file/byte/time caps, truncation metadata, secret-redacted snippets, and skips for hidden, binary, protected, and vendor/cache files; candidate paths are resolved and containment-checked | PR #24 |
| 2026-11-23 | **Ranged reads**: `filesystem.read` accepts 1-based `start_line`/`end_line`, streams the range under the byte cap, and reports the actual `line_start`/`line_end` plus truncation; pairs with search for targeted file inspection | PR #25 |
| 2026-11-24 | **One-call eyes**: `vision.locate` captures and grounds in one SAFE call, returning numbered regions with `center_x`/`center_y` ready for `gui.click`; optional absolute BMP output feeds `vision.compare` | PR #26 |
| 2026-11-25 | **Conversational runs stay tool-free**: short closed greeting/thanks/identity prompts run with `tools=None` (like `greatsage chat`) via a deterministic intent guard; action words and long prompts keep the full catalog, and a stray tool proposal is skipped with a visible note | PR #27 |
| 2026-11-25 | **Numeric argument repair**: the Ollama provider converts `"1024"`/`"0.5"` strings to integers/numbers only for schema-declared fields, cutting a measured local-model failure (8B sent `max_bytes: "1000"`); non-numeric text stays a string so validation still rejects it | PR #28 |
| 2026-12-06 | **NVIDIA NIM provider**: optional OpenAI-compatible remote provider (`ai.providers.nim`) with native tool calls, health via `/models`, key from the environment, and bidirectional wire-name translation (`filesystem.read` ⇄ `filesystem_read`); shared tool-argument repair moved to `intelligence/toolargs.py`, and the CLI replaces characters the console cannot encode instead of crashing. Measured 2–9 s agent runs with `nvidia/nemotron-3.5-lightning-30b-a3b` | PR #29 |
| 2026-12-07 | **One decision per approval**: the broker drops a request from its pending queue the moment it is decided and the provider keeps the first decision, so `agent run --interactive` never re-prompts for the same call and a stray second answer cannot flip an approval into a denial | PR #30 |
| 2026-12-08 | **Bounded hardware probes**: the benchmark and `system.info` GPU/Ollama probes send child output to a temporary file instead of a pipe and bound the wait with `Popen.wait`, so an auto-started Windows grandchild (the Ollama app behind `ollama list`) can no longer keep the process blocked after the timeout; the local full suite no longer hangs at `ai benchmark` (measured: benchmark 1.3 s, `system.info` tool 0.1 s) | PR #31 |
| 2026-12-08 | **Dashboard clarity**: the control page renders agent/planning/task subsystem health with the service's detail text, shows execution errors in both the run list and Last execution panel, clears transient action errors after 8 s instead of pinning them, explains unavailable subsystems in empty lists, and counts pending approvals in the header | PR #33 |
| 2026-12-08 | **Tool detail pass**: `filesystem.stat` keeps the final path component unresolved so it reports `is_symlink`, `link_target` (Windows extended-length prefixes stripped), and `target_exists` (broken links included); `filesystem.search` accepts a bounded `path_glob` file-name filter; `process.info` reads `tasklist /V` for status, CPU time, and session fields (user name and window title deliberately withheld) | PR #32 |
| 2026-12-10 | **Ask-gated screen capture**: `vision.capture` and `vision.locate` are `medium` risk instead of `safe`, so the default `normal` mode pauses for approval before reading screen pixels; non-interactive agent runs deny capture, matching `gui.screenshot` and the voice/vision threat model. `vision.describe`/`vision.compare` stay `safe` because they only inspect stored frames | This PR |
| 2026-12-12 | **Natural hands-free voice**: Kokoro-82M ONNX replaces Piper as the default TTS (`af_heart`, 24 kHz; CUDA 12/cuDNN 9 wheels → <1 s/sentence, CPU fallback); faster-whisper resamples any mic rate; the wake loop acknowledges a bare "Great Sage" with "Yes?", streams replies sentence-by-sentence while NIM generates (`think=false`), offers opt-in headphone barge-in, and installs a Desktop launcher (`greatsage voice shortcut`); NIM gains SSE streaming without reasoning delay; STT punctuation no longer defeats exit commands, and the control token / MCP stdio transports reject malformed input cleanly | This PR |
| 2026-12-13 | **Desktop control, first slice**: `browser.open`/`browser.search` launch validated public http(s) URLs in Chrome (no shell, no page automation); `gui.click`/`gui.type` accept a `window` title and fail unless it is foreground; `agent run --control-window TITLE` grants a time/action-limited session for that window only (auto-approves window-matched clicks/typing and metadata-only reads; everything else denied); game input remains intentionally out of scope | This PR |
| 2026-12-13 | **Hands-free actions**: `greatsage chat --always-on --act` routes spoken requests through the bounded agent; every ASK-level tool speaks the exact tool, risk, and a secret-redacted argument summary and approves only an explicit yes for that one request (silence, other speech, and audio failures deny; nothing is remembered). Default chat stays tool-free; tool calls still cross `ToolService.execute` | This PR |
| 2026-12-16 | **OpenCode-style webfetch + bounded research + deterministic forecast**: `network.webfetch` ports OpenCode's HTML→Markdown fetch with manual redirect validation and output caps; `network.research` fans out 1–4 searches to bounded public page fetches into one cited brief; `analysis.forecast` is a seeded PERT Monte Carlo estimate tool | `0ad06b4`, `4720878` |
| 2026-12-16 | **Skills and standing-watch schedules**: a local SQLite catalog of compiled procedures (`greatsage skills …`) compiles parameters into READY plans executed only through `TaskService`→`ToolService`; the scheduler gains `skill`/`agent` watch kinds with optional `allowed_tools` (tightening-only, enforced in `SecurityPolicy`), `quiet_hours`, and no standing approval (ASK fails closed) | `32a91fd` |
| 2026-12-16 | **Recall gating, honest speech acts, NIM retries**: agent memory context uses coverage-gated `MemoryService.recall`; chat/agent system notes separate observation from inference and state intent before tools (metadata-only intention logs); NIM retries transient statuses/connection errors with bounded backoff (streaming retries only before the first text chunk) | `03da9c1` |
| 2026-12-16 | **Trace and token accounting**: agent history schema v3 records provider-reported token counts and ordered `tool_ids`; `greatsage traces summary|suggest` reports deterministic outcome/latency/token aggregates ($0.00 zero-cost pricing note) and advisory routing/skill suggestions that never change config or routing. **Document ingestion**: `greatsage memory ingest PATH` chunks allowed-root text/code documents into provenance-tagged semantic memories with hash idempotence, soft-delete `--replace`, and no content in events | This PR |
| 2026-12-16 | **Perception breadth + setup**: multi-monitor capture (`monitor` = primary/all/N, screen-offset region centers), larger bounded captures (1600x1000, 6 MiB), and local Windows OCR via `vision.ocr` (stored BMP, SAFE) and `vision.read` (capture+OCR, ASK-gated) with secret redaction and no pixels/text in events; `greatsage doctor` read-only diagnostics and a `scripts/install-windows.ps1`/`.cmd` local installer (venv, editable install, config bootstrap, Desktop launchers) | This PR |
| 2026-12-17 | **Maturity sweep**: voice engine/model names validated at config load; example YAML matches built-in defaults exactly (`tasks.*` marked legacy); control dashboard shows run token usage and ordered tool ids, memory embedding status with confirm-gated reindex, and the `skills` config summary; HUD reports embedding status; `nightly.py` logs to configured `core.data_dir`, counts consecutive calendar days, and rejects invalid input early; installer checks existing `.venv` Python >= 3.11; CI permissions/triggers and package metadata tightened | This PR |
| 2026-12-19 | **Native code terminal + stability gate start**: `greatsage code` runs as a full-screen Textual app (themed chrome, selectable transcript/Markdown, slash commands, one-shot modal permission cards) while keeping the line-oriented fallback; approval cards show the executor's redacted, bounded request summary, and Ctrl+C copies selected transcript/prompt text before cancelling or quitting. `nightly.py` logged a green run (1/30 consecutive green days; daily 03:00 local check registered) | `598e5ee`, `94c934e` |
| 2026-12-19 | **Operator microphone test passed**: live `greatsage chat --test-mic` on the default mic captured speech at peak RMS 852 (“Mic OK — levels look good”), closing the open operator item on the always-on voice gate | local run |
| 2026-12-20 | **Nightly green (2/30) + live vision-control smoke**: `nightly.py` passed config, tests, lint, and types (day 2/30). A bounded real Clash of Clans session loaded and ran 17 pipeline tool calls (GDI captures, one local `moondream` locate, 8 guarded `gui.click` actions with screen-change verification, all completed) before closing cleanly; local grounding remains too slow (30 s at 640×400; 1600×1000 timed out) and returned an out-of-frame region center, so the full vision-only session gate stays open | local run |
| 2026-12-20 | **Vision + stability fixes**: region/OCR boxes must fit inside the frame (`x+width <= 1`, `y+height <= 1`; out-of-frame boxes dropped, never clamped) with regression tests; restarted Ollama with GPU detection — the server started Dec 8 had run CPU-only, now uses CUDA RTX 4050, with live `moondream` grounding ~1.7 s at 640×400 and ~4.9 s at 1536×960 (was 30 s / timeout). `nightly.py` counts streak days in `core.timezone` (with `tzdata` for Windows) and supports `--if-needed`; scheduled task gained WakeToRun plus 12:30/20:00/logon catch-ups and a successful manual start (result 0) | `a4533a3` |
| 2026-12-20 | **Tool-free chat honesty fix**: a live dashboard conversation revealed the model echoing the old prompt's "I'd need to check" and then claiming to check live weather with fabricated temperatures; the chat system prompt now states explicitly that chat has no tools, cannot browse/read/run or check live weather/news/prices/schedules, never says it is checking, and never invents live facts. Regression assertions cover the prompt contract in chat/agent tests | This PR |
| 2026-12-24 | **Version bumped `0.3.0` → `0.8.0`**: reflects 3/5 completed Raphael gates (Always-on voice, Wired brain, Recall gating) plus the shipped Observatory web control plane — dark + warm matte parchment light mode, streaming SSE chat with Stop/rename/export/search/pinning, searchable modal picker across 463+ live ready models (`All`/`Pinned`/`Free`/`Vision` filters & pins), document ingestion & redacted media summaries, restored 66-tool catalog, and read-only pre-approval risk summaries with strict approval gates intact (32/32 tests green). `1.0.0` remains reserved until the open **Eyes** full vision-only session replay and **30-day stability** streak pass. | v0.8.0 |
| 2026-12-26 | **Stability log audit (8/30 scheduled green)**: local `C:\GREATSAGE\data\stability-log.jsonl` confirms passing scheduled runs on every `Asia/Kolkata` calendar day from `2026-12-19` through `2026-12-26` (8/30; 22 remaining). Row 13 (`2026-12-25T17:13:13Z`, `False`) was an accidental manual `nightly.py --check` invocation from `C:\Users\ASUS` rather than `C:\GREATSAGE\app` (missing `tests`/`greatsage`), sitting alongside the real passing `2026-12-25T05:58:26Z` run. | local log |
