"""Dashboard stylesheet kept out of the markup module."""

from __future__ import annotations

STYLES = r"""    :root {
      color-scheme: dark;
      --bg: #0b1118;
      --bg-2: #0f1720;
      --panel: #141d27;
      --panel-2: #1a2633;
      --line: #2a3a4b;
      --text: #dce7f2;
      --muted: #91a6bb;
      --accent: #64d2a4;
      --accent-strong: #2f8a6a;
      --warn: #f0b35b;
      --danger: #f06a6a;
      --header-bg: #0f1923;
      --pre-bg: #0b131b;
      --ok-bg: #1d5c47;
      --ok-line: #2f8a6a;
      --ok-text: #eafff5;
      --danger-bg: #5c2424;
      --danger-line: #8a3b3b;
      --danger-text: #ffecec;
      --shadow: 0 8px 24px rgba(0, 0, 0, .18);
      --radius: 12px;
    }
    [data-theme="light"] {
      color-scheme: light;
      --bg: #f2f6fa;
      --bg-2: #e9f0f7;
      --panel: #ffffff;
      --panel-2: #f1f5f9;
      --line: #d3deea;
      --text: #172433;
      --muted: #5c6f82;
      --accent: #0f7a5a;
      --accent-strong: #0b5f46;
      --warn: #9a6200;
      --danger: #b42323;
      --header-bg: #ffffff;
      --pre-bg: #f7fafc;
      --ok-bg: #167a5b;
      --ok-line: #0f6b4e;
      --ok-text: #f4fffb;
      --danger-bg: #b42323;
      --danger-line: #8f1c1c;
      --danger-text: #fff5f5;
      --shadow: 0 8px 24px rgba(20, 40, 60, .08);
    }
    * { box-sizing: border-box; }
    [hidden] { display: none !important; }
    body {
      margin: 0;
      background: var(--bg);
      color: var(--text);
      font: 14px/1.5 "Segoe UI", system-ui, sans-serif;
    }
    button, input, textarea { font-family: inherit; font-size: inherit; }
    a { color: var(--accent); }
    .skip-link {
      position: absolute;
      left: -9999px;
      top: 8px;
      z-index: 20;
      background: var(--panel);
      color: var(--text);
      padding: 8px 12px;
      border: 1px solid var(--line);
      border-radius: 8px;
    }
    .skip-link:focus { left: 12px; }
    .noscript {
      margin: 16px 22px;
      padding: 14px 16px;
      border: 1px solid var(--line);
      border-radius: var(--radius);
      background: var(--panel);
    }
    .topbar {
      display: flex;
      align-items: center;
      gap: 16px;
      padding: 14px 22px;
      border-bottom: 1px solid var(--line);
      background: var(--header-bg);
      position: sticky;
      top: 0;
      z-index: 10;
    }
    .brand { display: flex; align-items: center; gap: 12px; }
    .brand-mark {
      width: 38px;
      height: 38px;
      border-radius: 11px;
      display: grid;
      place-items: center;
      font-weight: 800;
      letter-spacing: .04em;
      color: #06261c;
      background: linear-gradient(135deg, var(--accent), #8be9c4);
    }
    [data-theme="light"] .brand-mark {
      color: #fff;
      background: linear-gradient(135deg, var(--accent), #3cb98b);
    }
    .brand h1 { font-size: 18px; margin: 0; letter-spacing: .01em; }
    .sub { color: var(--muted); font-size: 12px; }
    .topbar-status {
      margin-left: auto;
      display: flex;
      align-items: center;
      gap: 10px;
      flex-wrap: wrap;
      justify-content: flex-end;
    }
    .icon-button {
      width: 34px;
      height: 34px;
      padding: 0;
      display: grid;
      place-items: center;
      border-radius: 9px;
    }
    .shell {
      display: grid;
      grid-template-columns: 220px minmax(0, 1fr);
      max-width: 1500px;
      margin: 0 auto;
      min-height: calc(100vh - 67px);
    }
    .sidebar {
      border-right: 1px solid var(--line);
      padding: 18px 14px;
      display: flex;
      flex-direction: column;
      gap: 18px;
      position: sticky;
      top: 67px;
      align-self: start;
      height: calc(100vh - 67px);
    }
    .nav { display: grid; gap: 4px; }
    .nav-item {
      text-align: left;
      border: 1px solid transparent;
      background: transparent;
      color: var(--muted);
      padding: 9px 12px;
      border-radius: 9px;
      cursor: pointer;
    }
    .nav-item:hover { color: var(--text); background: var(--panel-2); }
    .nav-item.active {
      color: var(--text);
      background: var(--panel);
      border-color: var(--line);
      box-shadow: inset 3px 0 0 var(--accent);
    }
    .nav-item:focus-visible,
    button:focus-visible,
    input:focus-visible,
    textarea:focus-visible,
    a:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    .sidebar-note { margin-top: auto; display: grid; gap: 2px; padding: 0 12px; }
    .content { padding: 24px 26px 54px; min-width: 0; }
    .view { display: none; }
    .view.active { display: block; animation: fade .15s ease-out; }
    @keyframes fade {
      from { opacity: .35; transform: translateY(2px); }
      to { opacity: 1; transform: none; }
    }
    .view-head {
      display: flex;
      align-items: flex-start;
      justify-content: space-between;
      gap: 16px;
      margin-bottom: 16px;
      flex-wrap: wrap;
    }
    .view-head h2 { margin: 0 0 4px; font-size: 22px; letter-spacing: -.01em; }
    .view-head p { margin: 0; }
    .overview-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
      gap: 14px;
      margin-bottom: 16px;
    }
    .card {
      background: var(--panel);
      border: 1px solid var(--line);
      border-radius: var(--radius);
      padding: 16px;
      box-shadow: var(--shadow);
    }
    .stat { display: flex; flex-direction: column; gap: 5px; min-height: 112px; }
    .stat-label {
      color: var(--muted);
      font-size: 12px;
      text-transform: uppercase;
      letter-spacing: .08em;
    }
    .stat-value {
      font-size: 24px;
      font-weight: 700;
      line-height: 1.2;
      overflow-wrap: anywhere;
    }
    .stat-value.healthy { color: var(--accent); }
    .stat-value.degraded { color: var(--warn); }
    .stat-value.unhealthy { color: var(--danger); }
    .stat-note { font-size: 12px; overflow-wrap: anywhere; }
    .panel {
      background: var(--panel);
      border: 1px solid var(--line);
      border-radius: var(--radius);
      padding: 16px;
      margin-bottom: 16px;
      box-shadow: var(--shadow);
    }
    .panel h2 {
      margin: 0 0 12px;
      font-size: 12px;
      text-transform: uppercase;
      letter-spacing: .09em;
      color: var(--muted);
    }
    .panel .panel-subhead { margin-top: 18px; }
    .two-col {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 16px;
      align-items: start;
    }
    .two-col .panel { margin-bottom: 0; }
    .overview-help { margin-top: 4px; }
    label { display: block; color: var(--muted); font-size: 12px; margin: 10px 0 4px; }
    input, textarea, select {
      width: 100%;
      background: var(--panel-2);
      color: var(--text);
      border: 1px solid var(--line);
      border-radius: 8px;
      padding: 8px 10px;
    }
    input::placeholder, textarea::placeholder { color: var(--muted); opacity: .75; }
    textarea { min-height: 104px; resize: vertical; }
    .row { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; }
    .actions { display: flex; gap: 10px; margin-top: 12px; align-items: center; flex-wrap: wrap; }
    button {
      background: var(--panel-2);
      color: var(--text);
      border: 1px solid var(--line);
      border-radius: 8px;
      padding: 7px 13px;
      cursor: pointer;
    }
    button:hover { border-color: var(--muted); }
    button.primary {
      background: var(--ok-bg);
      border-color: var(--ok-line);
      color: var(--ok-text);
    }
    button.danger {
      background: var(--danger-bg);
      border-color: var(--danger-line);
      color: var(--danger-text);
    }
    button:disabled { opacity: .45; cursor: default; }
    .badge {
      display: inline-block;
      padding: 2px 9px;
      border-radius: 999px;
      font-size: 12px;
      font-weight: 600;
      border: 1px solid var(--line);
      background: var(--panel-2);
      color: var(--text);
      white-space: nowrap;
      flex: 0 0 auto;
    }
    .badge.healthy { color: var(--accent); border-color: var(--ok-line); }
    .badge.degraded { color: var(--warn); border-color: #6b532f; }
    .badge.unhealthy, .badge.unknown { color: var(--danger); border-color: #6b2f2f; }
    .badge.neutral { color: var(--muted); border-color: var(--line); }
    button.badge { cursor: pointer; }
    .muted { color: var(--muted); }
    .mono { font-family: Consolas, "Cascadia Mono", monospace; font-size: 12px; }
    .component {
      display: flex;
      justify-content: space-between;
      align-items: baseline;
      gap: 12px;
      padding: 7px 0;
      border-bottom: 1px solid var(--line);
    }
    .component:last-child { border-bottom: 0; }
    .component-note { color: var(--muted); font-size: 12px; margin-top: 2px; }
    .approval {
      border: 1px solid var(--line);
      border-radius: 9px;
      padding: 12px;
      margin-bottom: 10px;
      background: var(--panel-2);
    }
    .approval .head { display: flex; justify-content: space-between; gap: 10px; }
    .risk { color: var(--warn); font-size: 12px; font-weight: 700; }
    pre {
      white-space: pre-wrap;
      word-break: break-word;
      background: var(--pre-bg);
      border: 1px solid var(--line);
      border-radius: 8px;
      padding: 9px;
      margin: 8px 0;
      max-height: 190px;
      overflow: auto;
    }
    .empty { color: var(--muted); padding: 6px 0; }
    .error { color: var(--danger); white-space: pre-wrap; }
    .item { border-bottom: 1px solid var(--line); padding: 9px 0; cursor: pointer; }
    .item:last-child { border-bottom: 0; }
    .item:hover { background: rgba(255, 255, 255, .025); }
    [data-theme="light"] .item:hover { background: rgba(15, 40, 60, .035); }
    .item-head {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 10px;
    }
    .detail { border-top: 1px solid var(--line); margin-top: 12px; padding-top: 12px; }
    .step {
      border-left: 2px solid var(--line);
      padding: 7px 0 7px 10px;
      margin: 7px 0;
    }
    .step.ok { border-left-color: var(--ok-line); }
    .step.bad { border-left-color: var(--danger-line); }
    .step .meta { color: var(--muted); font-size: 12px; }
    .filters {
      display: flex;
      gap: 10px;
      margin: 8px 0;
      align-items: center;
      flex-wrap: wrap;
    }
    .filters input { flex: 1 1 120px; min-width: 0; }
    .filters select { flex: 0 0 auto; width: auto; }
    .filters.stacked input[type="search"] { flex: 1 1 100%; }
    .item-head strong { min-width: 0; overflow-wrap: anywhere; }
    .item.static { cursor: default; }
    .scroll-list { max-height: 460px; overflow-y: auto; padding-right: 4px; }
    .mono.small { font-size: 11px; }
    .component span { min-width: 0; overflow-wrap: anywhere; }
    .component > span:first-child { flex: 0 0 auto; overflow-wrap: normal; }
    .component > span:last-child { text-align: right; }
    .inline-check {
      display: flex;
      align-items: center;
      gap: 8px;
      margin-top: 8px;
      color: var(--muted);
      font-size: 12px;
    }
    .inline-check input { width: auto; }
    .timeline {
      max-height: 340px;
      overflow: auto;
      margin-bottom: 8px;
      padding-right: 4px;
    }
    .timeline .step { margin: 5px 0; }
    .timeline .step .meta { margin-top: 2px; }
    .group-head {
      color: var(--muted);
      font-size: 12px;
      text-transform: uppercase;
      letter-spacing: .06em;
      margin: 14px 0 6px;
    }
    .group-head:first-child { margin-top: 0; }
    .toast {
      position: fixed;
      right: 18px;
      bottom: 18px;
      max-width: min(460px, calc(100vw - 36px));
      padding: 11px 14px;
      border-radius: 9px;
      border: 1px solid var(--danger-line);
      background: var(--danger-bg);
      color: var(--danger-text);
      box-shadow: var(--shadow);
      opacity: 0;
      transform: translateY(8px);
      pointer-events: none;
      transition: opacity .15s ease, transform .15s ease;
      z-index: 30;
    }
    .toast.show { opacity: 1; transform: none; }
    @media (max-width: 980px) {
      .shell { grid-template-columns: 1fr; }
      .sidebar {
        position: static;
        height: auto;
        border-right: 0;
        border-bottom: 1px solid var(--line);
        padding: 12px 18px;
      }
      .nav { display: flex; flex-wrap: wrap; }
      .nav-item { flex: 0 0 auto; }
      .sidebar-note { display: none; }
      .content { padding: 20px 18px 40px; }
      .two-col { grid-template-columns: 1fr; }
      .two-col .panel { margin-bottom: 16px; }
    }
    @media (max-width: 640px) {
      .topbar { align-items: flex-start; flex-wrap: wrap; }
      .topbar-status { width: 100%; justify-content: flex-start; margin-left: 0; }
      .overview-grid { grid-template-columns: 1fr; }
      .row { grid-template-columns: 1fr; }
      .view-head { flex-direction: column; }
      .view-head .actions { width: 100%; }
      .view-head .actions button { flex: 1; }
    }
    .view-head h2:focus,
    .view-head h2:focus-visible { outline: none; }
    @media (prefers-reduced-motion: reduce) {
      *, *::before, *::after {
        animation-duration: .01ms !important;
        transition-duration: .01ms !important;
        scroll-behavior: auto !important;
      }
    }
    @media (pointer: coarse) {
      .nav-item, .actions button, form button, .filters button,
      .filters input, .filters select { min-height: 44px; }
    }"""
