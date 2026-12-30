"""Local dashboard markup; CSS and JavaScript live in sibling modules."""

from __future__ import annotations

from greatsage.control.web_script import SCRIPT
from greatsage.control.web_styles import STYLES

_TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="greatsage-token" content="__GREATSAGE_TOKEN__">
  <title>Great Sage Control Plane</title>
  <style>
__GREATSAGE_STYLES__
  </style>
</head>
<body>
  <a class="skip-link" href="#main">Skip to content</a>
  <noscript>
    <div class="noscript">
      This dashboard needs JavaScript. The CLI remains available:
      <strong>greatsage --help</strong>.
    </div>
  </noscript>
  <header class="topbar">
    <div class="brand">
      <div class="brand-mark" aria-hidden="true">GS</div>
      <div>
        <h1>Great Sage</h1>
        <div class="sub">Local control plane</div>
      </div>
    </div>
    <div class="topbar-status">
      <span id="overall" class="badge unknown">checking</span>
      <button id="approvals-count" class="badge degraded" type="button" hidden>0 approvals</button>
      <button id="theme-toggle" class="icon-button" type="button"
              aria-label="Toggle light or dark theme" title="Toggle theme">◐</button>
      <div id="version" class="sub"></div>
    </div>
  </header>

  <div class="shell">
    <aside class="sidebar" aria-label="Dashboard sections">
      <nav id="nav" class="nav">
        <div class="nav-group">
          <div class="nav-label">Observe</div>
          <button class="nav-item active" type="button" data-view="overview"
                  aria-current="page">Overview</button>
          <button class="nav-item" type="button" data-view="activity">Activity</button>
          <button class="nav-item" type="button" data-view="services">Services</button>
        </div>
        <div class="nav-group">
          <div class="nav-label">Operate</div>
          <button class="nav-item" type="button" data-view="chat">Chat</button>
          <button class="nav-item" type="button" data-view="agent">Agent</button>
          <button class="nav-item" type="button" data-view="plans">Plans</button>
          <button class="nav-item" type="button" data-view="tasks">Tasks</button>
          <button class="nav-item" type="button" data-view="approvals">Approvals</button>
        </div>
        <div class="nav-group">
          <div class="nav-label">Know</div>
          <button class="nav-item" type="button" data-view="memory">Memory</button>
        </div>
        <div class="nav-group">
          <div class="nav-label">System</div>
          <button class="nav-item" type="button" data-view="system">System</button>
        </div>
      </nav>
      <div class="sidebar-quote" aria-hidden="true">
        <span>&ldquo;</span>
        <p>The Sage does not hurry, yet everything is accomplished.</p>
      </div>
      <div class="sidebar-note">
        <div class="sub">Loopback only</div>
        <div class="sub">Token-gated · audited</div>
      </div>
    </aside>

    <main id="main" class="content">
      <section id="view-overview" class="view active" data-view="overview">
        <section class="hero">
          <div class="hero-copy">
            <div class="eyebrow">THE SAGE'S OBSERVATORY · OVERVIEW</div>
            <h2><span id="greeting">Good evening,</span> <em>Master.</em></h2>
            <p id="hero-summary">All systems are calm. The Sage is listening.</p>
            <div class="hero-rule"></div>
            <div class="hero-meta">
              <span>LAST ACTION <b id="hero-last">—</b></span>
              <span>OVERALL <b id="hero-health">—</b></span>
              <span>COMPONENTS <b id="hero-components">—</b></span>
            </div>
            <div class="actions">
              <button id="quick-chat" class="primary" type="button">Talk to Sage</button>
              <button id="quick-run" type="button">New agent run</button>
              <button id="quick-approvals" type="button">Review approvals</button>
            </div>
          </div>
          <div class="astrolabe" id="astrolabe" role="img"
               aria-label="Great Sage subsystem constellation">
            <svg viewBox="0 0 340 340" aria-hidden="true">
              <g class="astro-orbit">
                <circle class="astro-outer" cx="170" cy="170" r="154"/>
                <circle class="astro-ticks" cx="170" cy="170" r="145"/>
                <circle class="astro-dash" cx="170" cy="170" r="132"/>
                <g class="astro-cross" stroke="currentColor" stroke-width="1">
                  <path d="M170 16v8M170 316v8M16 170h8M316 170h8"/>
                  <path d="M61 61l6 6M279 279l6 6M279 61l-6 6M61 279l6-6"/>
                </g>
              </g>
              <circle class="astro-mid" cx="170" cy="170" r="112"/>
              <circle class="astro-arc" cx="170" cy="170" r="112" transform="rotate(-90 170 170)"/>
              <g class="astro-line">
                <path d="M170 58 233 112 233 228 170 282 107 228 107 112Z"/>
                <path d="M170 58v224M107 112l126 116M233 112 107 228"/>
              </g>
              <g class="astro-nodes">
                <circle cx="170" cy="58" r="3.5"/>
                <circle cx="233" cy="112" r="3.5"/>
                <circle cx="233" cy="228" r="3.5"/>
                <circle cx="170" cy="282" r="3.5"/>
                <circle cx="107" cy="228" r="3.5"/>
                <circle cx="107" cy="112" r="3.5"/>
              </g>
              <circle class="astro-core" cx="170" cy="170" r="48"/>
              <path class="astro-eye" d="M170 126c6.6 3.9 10.9 7.3 10.9 10
                s-4.3 6.1-10.9 10c-6.6-3.9-10.9-6.1-10.9-10s4.3-6.1 10.9-10Z"/>
              <circle cx="170" cy="136" r="2" fill="currentColor"/>
            </svg>
            <div class="astro-center">
              <strong id="astro-health">—</strong><span>SYSTEMS</span><i></i>
            </div>
            <span class="astro-label l-core"><b>CORE</b></span>
            <span class="astro-label l-mind"><b>MIND</b></span>
            <span class="astro-label l-memory"><b>MEMORY</b></span>
            <span class="astro-label l-tools"><b>TOOLS</b></span>
            <span class="astro-label l-agent"><b>AGENT</b></span>
            <span class="astro-label l-control"><b>CONTROL</b></span>
          </div>
        </section>
        <div class="overview-grid">
          <article class="card stat">
            <div class="stat-label">Overall health</div>
            <div id="ov-health" class="stat-value">—</div>
            <div id="ov-health-note" class="stat-note muted">Loading...</div>
          </article>
          <article class="card stat">
            <div class="stat-label">Current run</div>
            <div id="ov-run" class="stat-value">—</div>
            <div id="ov-run-note" class="stat-note muted">Loading...</div>
          </article>
          <article class="card stat">
            <div class="stat-label">Pending approvals</div>
            <div id="ov-approvals" class="stat-value">0</div>
            <div id="ov-approvals-note" class="stat-note muted">Loading...</div>
          </article>
          <article class="card stat">
            <div class="stat-label">Memory</div>
            <div id="ov-memory" class="stat-value">—</div>
            <div id="ov-memory-note" class="stat-note muted">Loading...</div>
          </article>
          <article class="card stat">
            <div class="stat-label">Workspace</div>
            <div id="ov-workspace" class="stat-value">—</div>
            <div id="ov-workspace-note" class="stat-note muted">Loading...</div>
          </article>
          <article class="card stat">
            <div class="stat-label">Delegation</div>
            <div id="ov-delegation" class="stat-value">—</div>
            <div id="ov-delegation-note" class="stat-note muted">Loading...</div>
          </article>
          <article class="card stat">
            <div class="stat-label">Plans</div>
            <div id="ov-plans" class="stat-value">—</div>
            <div id="ov-plans-note" class="stat-note muted">Loading...</div>
          </article>
          <article class="card stat">
            <div class="stat-label">Tasks</div>
            <div id="ov-tasks" class="stat-value">—</div>
            <div id="ov-tasks-note" class="stat-note muted">Loading...</div>
          </article>
        </div>
        <section class="panel overview-help">
          <h2>How this works</h2>
          <p class="muted">
            This page summarizes Great Sage's local services. Nothing runs until
            you explicitly start a bounded agent run, approve a pending action,
            or run an approved plan. Every tool call still crosses the standard
            security pipeline.
          </p>
        </section>
      </section>

      <section id="view-activity" class="view" data-view="activity">
        <div class="view-head">
          <div>
            <div class="eyebrow">THE SAGE'S OBSERVATORY · ACTIVITY</div>
            <h2>Activity</h2>
            <p class="muted">Read-only audit feed and bounded runtime log.</p>
          </div>
          <div class="actions">
            <button id="activity-refresh" type="button">Refresh</button>
          </div>
        </div>
        <div class="two-col">
          <section class="panel">
            <h2>Audit feed</h2>
            <form id="activity-form" class="filters stacked">
              <input id="activity-query" type="search"
                     aria-label="Search audit entries"
                     placeholder="Search audit entries">
              <input id="activity-event" type="text"
                     aria-label="Event name contains"
                     placeholder="Event contains...">
              <input id="activity-source" type="text"
                     aria-label="Audit source"
                     placeholder="Source">
              <button id="activity-apply" type="submit" class="primary">Apply</button>
            </form>
            <div id="activity-note" class="muted"></div>
            <div id="activity-list" class="empty scroll-list">Loading...</div>
          </section>
          <section class="panel">
            <h2>Runtime log</h2>
            <form id="logs-form" class="filters">
              <select id="logs-level" aria-label="Log level">
                <option value="">All levels</option>
                <option value="DEBUG">Debug</option>
                <option value="INFO">Info</option>
                <option value="WARNING">Warning</option>
                <option value="ERROR">Error</option>
              </select>
              <select id="logs-lines" aria-label="Log lines">
                <option value="50">50 lines</option>
                <option value="100" selected>100 lines</option>
                <option value="200">200 lines</option>
              </select>
              <button id="logs-apply" type="submit" class="primary">Apply</button>
            </form>
            <div id="logs-note" class="muted"></div>
            <div id="logs-list" class="empty scroll-list">Loading...</div>
          </section>
        </div>
      </section>

      <section id="view-services" class="view" data-view="services">
        <div class="view-head">
          <div>
            <div class="eyebrow">THE SAGE'S OBSERVATORY · SERVICES</div>
            <h2>Services</h2>
            <p class="muted">Voice, vision, delegation, scheduler, and Telegram health.</p>
          </div>
          <div class="actions">
            <button id="services-refresh" type="button">Refresh</button>
          </div>
        </div>
        <div class="two-col services-grid">
          <section class="panel">
            <h2>Voice</h2>
            <div id="voice-health" class="empty">Loading...</div>
            <form id="voice-transcribe-form">
              <label for="voice-transcribe-text">Transcribe text (mock STT only)</label>
              <input id="voice-transcribe-text" type="text"
                     placeholder="Type a phrase to transcribe">
              <div class="actions">
                <button id="voice-transcribe" type="submit" class="primary">Transcribe test</button>
                <span id="voice-note" class="muted"></span>
              </div>
            </form>
            <div id="voice-transcribe-hint" class="muted"></div>
            <form id="voice-speak-form">
              <label for="voice-speak-text">Text-to-speech test (audio stays local)</label>
              <input id="voice-speak-text" type="text"
                     placeholder="Type a phrase to synthesize">
              <div class="actions">
                <button id="voice-speak" type="submit">Speak test</button>
                <span id="voice-speak-note" class="muted"></span>
              </div>
            </form>
            <h2 class="panel-subhead">Recent transcripts</h2>
            <div id="voice-transcripts" class="empty scroll-list">No transcripts.</div>
          </section>
          <section class="panel">
            <h2>Vision</h2>
            <div id="vision-health" class="empty">Loading...</div>
            <div class="muted">
              Screen capture is a sensor. Use the CLI or the ASK-gated vision tools;
              this dashboard never captures your screen.
            </div>
            <h2 class="panel-subhead">Recent captures</h2>
            <div id="vision-captures" class="empty scroll-list">No captures.</div>
          </section>
          <section class="panel">
            <h2>Delegation</h2>
            <div id="delegation-health" class="empty">Loading...</div>
            <div id="delegation-tasks" class="empty scroll-list">No delegations.</div>
            <div class="muted">
              Starting a delegation needs a scoped permission design, so it stays
              CLI-only for now. Cancelling a running one is safe.
            </div>
          </section>
          <section class="panel">
            <h2>Scheduler</h2>
            <div id="scheduler-health" class="empty">Loading...</div>
            <div id="schedules" class="empty scroll-list">No schedules.</div>
            <div class="actions">
              <button id="schedules-tick" type="button">Run due schedules now</button>
              <span id="schedules-note" class="muted"></span>
            </div>
            <div class="muted">
              No daemon: nothing runs until you tick or use the CLI. Tool schedules
              still pass the security pipeline; ASK-level calls fail closed here.
            </div>
          </section>
          <section class="panel">
            <h2>Telegram</h2>
            <div id="telegram-health" class="empty">Loading...</div>
            <div class="muted">
              Listening is manual. The bot token is never displayed or returned.
            </div>
          </section>
        </div>
      </section>

      <section id="view-chat" class="view" data-view="chat">
        <div class="view-head">
          <div>
            <div class="eyebrow">THE SAGE'S OBSERVATORY · CHAT</div>
            <h2>Chat</h2>
            <p class="muted">
              Talk with Great Sage. Conversation only — no tools.
              Transcripts are saved only on this machine.
            </p>
          </div>
          <div class="actions">
            <button id="chat-new" type="button" class="primary">New chat</button>
            <button id="chat-refresh" type="button">Refresh</button>
          </div>
        </div>
        <div class="chat-layout">
          <aside class="panel chat-sessions-panel" aria-label="Saved conversations">
            <h2>Conversations</h2>
            <p class="panel-lede">Saved locally in sage-chat.db. Never memory.</p>
            <div id="chat-history-note" class="chat-history-note muted"></div>
            <div id="chat-sessions" class="empty chat-session-list">
              No saved conversations yet.
            </div>
            <div class="actions">
              <button id="chat-clear" type="button" class="danger">Clear history</button>
            </div>
          </aside>
          <section class="panel chat-main" aria-label="Conversation">
            <div class="chat-main-head">
              <div>
                <h2 id="chat-title">New conversation</h2>
                <div id="chat-meta" class="muted">
                  Tool-free · stored only on this machine
                </div>
              </div>
              <span class="badge neutral">CHAT</span>
            </div>
            <div id="chat-messages" class="chat-messages" aria-live="polite">
              <div class="chat-empty">
                <div class="chat-empty-mark" aria-hidden="true">GS</div>
                <p>Say something to Great Sage.</p>
                <span class="muted">
                  Replies come from your configured AI provider.
                  No tools are attached to this conversation.
                </span>
              </div>
            </div>
            <form id="chat-form" class="chat-form">
              <label for="chat-input" class="sr-only">Message Great Sage</label>
              <textarea id="chat-input" rows="2" maxlength="8000"
                        placeholder="Message Great Sage (Enter to send)"></textarea>
              <div class="chat-compose-actions">
                <span id="chat-note" class="muted" role="status" aria-live="polite"></span>
                <button id="chat-send" type="submit" class="primary">Send</button>
              </div>
            </form>
          </section>
        </div>
      </section>

      <section id="view-agent" class="view" data-view="agent">
        <div class="view-head">
          <div>
            <div class="eyebrow">THE SAGE'S OBSERVATORY · AGENT</div>
            <h2>Agent</h2>
            <p class="muted">Start one bounded run and watch its state.</p>
          </div>
        </div>
        <section class="panel agent-command">
          <h2>Agent run</h2>
          <p class="panel-lede">
            One prompt, one bounded run, every tool call behind the security gate.
          </p>
          <form id="run-form">
            <label for="prompt">Prompt</label>
            <textarea id="prompt" placeholder="Ask Great Sage to inspect a workspace..."></textarea>
            <div class="row">
              <div>
                <label for="session">Session id</label>
                <input id="session" placeholder="optional">
              </div>
              <div>
                <label for="provider">Provider</label>
                <input id="provider" placeholder="auto">
              </div>
              <div>
                <label for="model">Model</label>
                <input id="model" placeholder="auto">
              </div>
            </div>
            <div class="row">
              <div>
                <label for="steps">Max steps (1-25)</label>
                <input id="steps" type="number" min="1" max="25" placeholder="configured">
              </div>
            </div>
            <div class="actions">
              <button id="run" class="primary" type="submit">Run agent</button>
              <button id="retry" type="button">Re-run prompt</button>
              <button id="cancel" class="danger" type="button" disabled>Cancel run</button>
              <span id="run-error" class="error"></span>
            </div>
          </form>
        </section>
        <div class="agent-grid">
          <section class="panel agent-state">
            <h2>Run state</h2>
            <p class="panel-lede">The current or most recent run, updated live.</p>
            <div id="run-state" class="muted run-state" aria-live="polite">idle</div>
            <h2 class="panel-subhead">Live timeline</h2>
            <div id="timeline" class="timeline empty">No execution yet.</div>
            <h2 class="panel-subhead">Last execution</h2>
            <div id="result" class="empty">No execution yet.</div>
          </section>
          <section class="panel agent-history">
            <h2>Recent agent runs</h2>
            <p class="panel-lede">Metadata only — prompts and model output never enter history.</p>
            <div class="filters">
              <input id="run-search" placeholder="Search runs (id, provider, model, state, error)">
              <select id="run-state-filter" aria-label="Filter runs by state">
                <option value="">All states</option>
                <option value="completed">Completed</option>
                <option value="failed">Failed</option>
                <option value="cancelled">Cancelled</option>
                <option value="timed_out">Timed out</option>
                <option value="limit_reached">Limit reached</option>
              </select>
            </div>
            <div id="runs-note" class="muted"></div>
            <div class="ledger-scroll">
              <div id="runs" class="empty">No runs recorded.</div>
            </div>
            <div id="run-detail"></div>
          </section>
        </div>
      </section>

      <section id="view-plans" class="view" data-view="plans">
        <div class="view-head">
          <div>
            <div class="eyebrow">THE SAGE'S OBSERVATORY · PLANS</div>
            <h2>Plans</h2>
            <p class="muted">Deterministic plans and their verification state.</p>
          </div>
        </div>
        <section class="panel">
          <h2>Create a plan</h2>
          <p class="panel-lede">
            Describe the goal; the Sage decomposes it into ordered, known-safe steps.
          </p>
          <form id="plan-form">
            <label for="plan-goal">Goal</label>
            <textarea id="plan-goal"
                      placeholder="Inspect the workspace and list its files..."
                      required></textarea>
            <label for="plan-workspace">Workspace (optional)</label>
            <select id="plan-workspace">
              <option value="">No workspace</option>
            </select>
            <div class="actions">
              <button id="plan-create" type="submit" class="primary">Create draft plan</button>
              <span id="plan-create-note" class="muted"></span>
            </div>
          </form>
        </section>
        <div class="ledger-grid">
          <section class="panel">
            <h2>Stored plans</h2>
            <p class="panel-lede">Draft, verify, then approve — nothing runs from this list.</p>
            <div class="ledger-scroll">
              <div id="plans" class="empty">No plans.</div>
            </div>
          </section>
          <section class="panel ledger-detail">
            <h2>Plan detail</h2>
            <div id="plan-detail" class="empty detail-placeholder">
              Select a plan to inspect its steps.
            </div>
          </section>
        </div>
      </section>

      <section id="view-tasks" class="view" data-view="tasks">
        <div class="view-head">
          <div>
            <div class="eyebrow">THE SAGE'S OBSERVATORY · TASKS</div>
            <h2>Tasks</h2>
            <p class="muted">Bounded execution over the secure tool pipeline.</p>
          </div>
        </div>
        <div class="ledger-grid">
          <section class="panel">
            <h2>Stored tasks</h2>
            <p class="panel-lede">Every step crosses the secure tool pipeline.</p>
            <div class="ledger-scroll">
              <div id="tasks" class="empty">No tasks.</div>
            </div>
          </section>
          <section class="panel ledger-detail">
            <h2>Task detail</h2>
            <div id="task-detail" class="empty detail-placeholder">
              Select a task to inspect its timeline.
            </div>
          </section>
        </div>
      </section>

      <section id="view-approvals" class="view" data-view="approvals">
        <div class="view-head">
          <div>
            <div class="eyebrow">THE SAGE'S OBSERVATORY · APPROVALS</div>
            <h2>Approvals</h2>
            <p class="muted">Only currently pending requests can be decided here.</p>
          </div>
        </div>
        <div class="approvals-grid">
          <section class="panel">
            <h2>Pending approvals</h2>
            <p class="panel-lede">Only currently pending requests can be decided here.</p>
            <div id="approvals" class="empty">No pending approvals.</div>
          </section>
          <section class="panel approval-guide">
            <div class="eyebrow">THE GATE</div>
            <h2>A human decision, every time</h2>
            <p class="muted">
              An agent may propose an action, but it can never approve one. When a
              call needs permission the run pauses here until you decide.
            </p>
            <div class="guide-rule"></div>
            <ul class="guide-list">
              <li><b>Approve</b> runs the action once through the full security pipeline.</li>
              <li>
                <b>Reject</b> feeds a failed result back to the run; it is never
                retried automatically.
              </li>
              <li><b>Critical</b> tools stay denied in every mode, even with approval.</li>
            </ul>
          </section>
        </div>
      </section>

      <section id="view-memory" class="view" data-view="memory">
        <div class="view-head">
          <div>
            <div class="eyebrow">THE SAGE'S OBSERVATORY · MEMORY</div>
            <h2>Memory</h2>
            <p class="muted">Curated facts and episodes. No automatic conversation storage.</p>
          </div>
          <div class="actions">
            <button id="memory-refresh" type="button">Refresh</button>
            <button id="memory-reindex" type="button">Reindex embeddings</button>
          </div>
        </div>
        <section class="panel">
          <h2>Memory stats</h2>
          <div id="memory-stats" class="overview-grid"></div>
          <p id="memory-note" class="muted"></p>
        </section>
        <section class="panel">
          <h2>Find memories</h2>
          <form id="memory-search-form">
            <div class="filters">
              <input id="memory-query" type="search" placeholder="Search memories (optional)">
              <select id="memory-type">
                <option value="">All types</option>
                <option value="working">working</option>
                <option value="long_term">long_term</option>
                <option value="episodic">episodic</option>
                <option value="semantic">semantic</option>
              </select>
              <button type="submit">Search</button>
            </div>
            <label class="inline-check">
              <input id="memory-semantic" type="checkbox">
              Semantic search (requires local embeddings)
            </label>
          </form>
          <div class="ledger-scroll">
            <div id="memory-list" class="empty">No memories.</div>
          </div>
          <div id="memory-detail"></div>
        </section>
        <section class="panel">
          <h2>Add a memory</h2>
          <form id="memory-add-form">
            <label for="memory-new-content">Content</label>
            <textarea id="memory-new-content" required
                      placeholder="A fact or preference worth keeping..."></textarea>
            <div class="row">
              <div>
                <label for="memory-new-type">Type</label>
                <select id="memory-new-type">
                  <option value="long_term">long_term</option>
                  <option value="working">working</option>
                  <option value="episodic">episodic</option>
                  <option value="semantic">semantic</option>
                </select>
              </div>
              <div>
                <label for="memory-new-source">Source</label>
                <input id="memory-new-source" type="text" value="dashboard">
              </div>
              <div>
                <label for="memory-new-provenance">Provenance</label>
                <input id="memory-new-provenance" type="text" value="user_explicit">
              </div>
            </div>
            <div class="row">
              <div>
                <label for="memory-new-confidence">Confidence</label>
                <input id="memory-new-confidence" type="number"
                       min="0" max="1" step="0.05" value="0.8">
              </div>
              <div>
                <label for="memory-new-expires">Expires (optional ISO-8601)</label>
                <input id="memory-new-expires" type="text"
                       placeholder="2027-01-01T00:00:00+00:00">
              </div>
            </div>
            <div class="actions">
              <button id="memory-add" type="submit" class="primary">Save memory</button>
              <span id="memory-add-note" class="muted"></span>
            </div>
          </form>
          <p class="muted">
            Saves are always deliberate. Content stays hidden in lists and is
            shown only when you choose to reveal it.
          </p>
        </section>
      </section>

      <section id="view-system" class="view" data-view="system">
        <div class="view-head">
          <div>
            <div class="eyebrow">THE SAGE'S OBSERVATORY · SYSTEM</div>
            <h2>System</h2>
            <p class="muted">Component health, hardware, tools, and the effective configuration.</p>
          </div>
          <div class="actions">
            <button id="system-refresh" type="button">Refresh system data</button>
          </div>
        </div>
        <div class="two-col">
          <section class="panel">
            <h2>Components</h2>
            <p class="panel-lede">Every core component and its current health.</p>
            <div class="ledger-scroll">
              <div id="components" class="empty">Loading...</div>
            </div>
          </section>
          <section class="panel">
            <h2>Subsystems</h2>
            <div id="subsystems" class="empty">Loading...</div>
          </section>
          <section class="panel">
            <h2>Safety</h2>
            <div class="muted">
              The dashboard answers only currently pending approvals, starts bounded
              agent runs, and runs approved READY plans through TaskService. It
              cannot execute tools directly, approve itself, or reach beyond
              loopback. Critical tools remain denied.
            </div>
          </section>
          <section class="panel">
            <h2>Workspaces</h2>
            <form id="workspace-scan-form">
              <label for="workspace-root">Scan a workspace root</label>
              <input id="workspace-root" type="text"
                     placeholder="C:/GREATSAGE/workspaces/my-project" required>
              <div class="actions">
                <button id="workspace-scan" type="submit" class="primary">Scan</button>
                <span id="workspace-note" class="muted"></span>
              </div>
            </form>
            <div id="workspaces" class="empty">No workspaces scanned.</div>
          </section>
          <section class="panel">
            <h2>Hardware</h2>
            <div id="hardware" class="empty">Loading...</div>
          </section>
          <section class="panel">
            <h2>AI providers</h2>
            <div id="providers" class="empty">Loading...</div>
          </section>
          <section class="panel">
            <h2>Tools</h2>
            <div class="ledger-scroll">
              <div id="tools-list" class="empty">Loading...</div>
            </div>
            <h2 class="panel-subhead">Recent tool activity</h2>
            <div id="tool-recent" class="empty scroll-list">No tool activity yet.</div>
          </section>
          <section class="panel">
            <h2>Configuration</h2>
            <div class="muted">Read-only view. Secret values are never included.</div>
            <div class="ledger-scroll">
              <div id="config-summary" class="empty">Loading...</div>
            </div>
          </section>
        </div>
      </section>
    </main>
  </div>
  <div id="toast" class="toast" role="status" aria-live="polite"></div>
  <script>
__GREATSAGE_SCRIPT__
  </script>
</body>
</html>
"""

INDEX_HTML = _TEMPLATE.replace("__GREATSAGE_STYLES__", STYLES).replace(
    "__GREATSAGE_SCRIPT__", SCRIPT
)
