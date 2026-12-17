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
      .sidebar-quote { display: none; }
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
    }
    /* ---- Sage's Observatory skin ---- */
    :root {
      --bg: #050a0c;
      --bg-2: #0a171a;
      --panel: rgba(17, 29, 32, .62);
      --panel-2: rgba(12, 22, 25, .78);
      --line: rgba(214, 236, 228, .11);
      --text: #e9f2ee;
      --muted: #9fb4ad;
      --accent: #61dcaa;
      --accent-strong: #1f9c71;
      --warn: #f0bb72;
      --danger: #ff8b8b;
      --header-bg: rgba(5, 10, 12, .78);
      --pre-bg: #071013;
      --ok-bg: #1f9c71;
      --ok-line: #2fbf8f;
      --ok-text: #eafff5;
      --danger-bg: #5c2424;
      --danger-line: #8a3b3b;
      --danger-text: #ffecec;
      --shadow: 0 28px 70px rgba(0, 0, 0, .34), inset 0 1px 0 rgba(255, 255, 255, .075);
      --radius: 20px;
      --display: "Iowan Old Style", "Palatino Linotype", "Book Antiqua", Palatino, Georgia, serif;
      --mono: "Cascadia Code", Consolas, "SFMono-Regular", monospace;
      --gold: #e7c583;
    }
    [data-theme="light"] {
      --bg: #e8efea;
      --bg-2: #eef4ef;
      --panel: rgba(255, 255, 255, .68);
      --panel-2: rgba(255, 255, 255, .86);
      --line: rgba(18, 48, 38, .13);
      --text: #14231d;
      --muted: #51675f;
      --accent: #0d7b59;
      --accent-strong: #075740;
      --warn: #865700;
      --danger: #b42323;
      --header-bg: rgba(232, 239, 234, .86);
      --pre-bg: #f7faf8;
      --ok-bg: #0f7a5a;
      --ok-line: #0b6448;
      --ok-text: #f4fffb;
      --danger-bg: #b42323;
      --danger-line: #8f1c1c;
      --danger-text: #fff5f5;
      --shadow: 0 24px 60px rgba(30, 55, 44, .10), inset 0 1px 0 rgba(255, 255, 255, .8);
      --gold: #8a6420;
    }
    body {
      background:
        radial-gradient(ellipse 44% 40% at 8% 4%, rgba(37, 160, 116, .22), transparent 70%),
        radial-gradient(ellipse 46% 44% at 96% 88%, rgba(22, 92, 116, .24), transparent 72%),
        radial-gradient(ellipse 28% 26% at 58% -4%, rgba(190, 145, 72, .10), transparent 72%),
        linear-gradient(135deg, var(--bg), var(--bg-2) 52%, #071013);
      background-attachment: fixed;
      font: 13px/1.55 "Segoe UI Variable", "Segoe UI", system-ui, sans-serif;
    }
    [data-theme="light"] body {
      background:
        radial-gradient(ellipse 44% 40% at 8% 4%, rgba(65, 170, 130, .12), transparent 70%),
        radial-gradient(ellipse 46% 44% at 96% 88%, rgba(70, 130, 160, .10), transparent 72%),
        linear-gradient(135deg, var(--bg), var(--bg-2) 52%, #e2ece5);
    }
    .topbar {
      background: linear-gradient(180deg, rgba(5, 10, 12, .92), rgba(5, 10, 12, .58));
      backdrop-filter: blur(16px);
      border-bottom: 1px solid rgba(214, 236, 228, .08);
      padding: 12px 26px;
    }
    [data-theme="light"] .topbar {
      background: linear-gradient(180deg, rgba(232, 239, 234, .95), rgba(232, 239, 234, .72));
    }
    .brand-mark {
      width: 42px;
      height: 42px;
      border-radius: 50%;
      background: transparent;
      border: 1px solid rgba(231, 197, 131, .42);
      color: var(--gold);
      font: 600 13px var(--display);
      letter-spacing: .06em;
      box-shadow: inset 0 0 0 5px rgba(231, 197, 131, .045), 0 0 24px rgba(231, 197, 131, .08);
    }
    [data-theme="light"] .brand-mark {
      color: var(--gold);
      background: transparent;
      border-color: rgba(138, 100, 32, .42);
    }
    .brand h1 {
      font: 600 15px var(--display);
      letter-spacing: .15em;
      text-transform: uppercase;
    }
    .sub {
      font-size: 9px;
      letter-spacing: .18em;
      text-transform: uppercase;
      color: var(--muted);
    }
    .shell {
      grid-template-columns: 240px minmax(0, 1fr);
      max-width: 1520px;
      min-height: calc(100vh - 67px);
    }
    .sidebar {
      background: var(--panel);
      border-right: 1px solid var(--line);
      padding: 20px 14px;
      gap: 16px;
      backdrop-filter: blur(20px) saturate(135%);
      box-shadow: inset 0 1px 0 rgba(255, 255, 255, .06);
    }
    .nav { gap: 3px; }
    .nav-item {
      min-height: 41px;
      padding: 10px 13px;
      border-radius: 11px;
      font-size: 12px;
      color: var(--muted);
      transition: background .16s, border-color .16s, color .16s, transform .16s;
    }
    .nav-item:hover {
      background: rgba(255, 255, 255, .04);
      color: var(--text);
      transform: translateY(-1px);
    }
    .nav-item.active {
      color: var(--accent);
      background: linear-gradient(90deg, rgba(97, 220, 170, .12), rgba(97, 220, 170, .02));
      border-color: rgba(97, 220, 170, .18);
      box-shadow: inset 3px 0 0 var(--accent), 0 0 22px rgba(97, 220, 170, .06);
    }
    .sidebar-note {
      margin-top: 10px;
      border-top: 1px solid var(--line);
      padding: 12px 10px 0;
      font-size: 9px;
      letter-spacing: .14em;
      text-transform: uppercase;
    }
    .sidebar-quote {
      margin: auto 6px 12px;
      padding: 14px 12px;
      border-left: 1px solid rgba(231, 197, 131, .3);
      color: var(--muted);
      font: italic 11.5px/1.65 var(--display);
    }
    .sidebar-quote span {
      display: block;
      color: var(--gold);
      font: 400 20px/0 var(--display);
      margin-bottom: 8px;
    }
    .sidebar-quote p { margin: 0; }
    .content { padding: 26px 30px 60px; }
    .view-head h2 {
      font: 500 30px var(--display);
      letter-spacing: -.025em;
    }
    .view-head p { color: var(--muted); font-size: 12px; }
    .overview-grid {
      grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
      gap: 16px;
      margin-bottom: 18px;
    }
    .card, .panel {
      background: var(--panel);
      border: 1px solid var(--line);
      border-radius: var(--radius);
      box-shadow: var(--shadow);
      backdrop-filter: blur(20px) saturate(140%);
      position: relative;
    }
    .card::before, .panel::before {
      content: "";
      position: absolute;
      inset: 0 10% auto 0;
      height: 1px;
      background: linear-gradient(
        90deg,
        rgba(255, 255, 255, .24),
        rgba(231, 197, 131, .06),
        transparent
      );
      pointer-events: none;
    }
    .card {
      padding: 18px;
      min-height: 132px;
      transition: transform .16s, border-color .16s;
    }
    .card:hover {
      transform: translateY(-2px);
      border-color: rgba(214, 236, 228, .2);
    }
    .stat { gap: 6px; }
    .stat-label {
      font-size: 9px;
      letter-spacing: .16em;
      color: var(--muted);
    }
    .stat-value {
      font: 500 30px/1.05 var(--display);
      letter-spacing: -.03em;
    }
    .stat-value.healthy { color: var(--accent); }
    .stat-value.degraded { color: var(--warn); }
    .stat-value.unhealthy { color: var(--danger); }
    .stat-note { font-size: 10px; color: var(--muted); }
    .panel { padding: 20px; }
    .panel h2 {
      font: 600 19px var(--display);
      text-transform: none;
      letter-spacing: -.015em;
      color: var(--text);
    }
    button {
      min-height: 36px;
      border-radius: 11px;
      border: 1px solid rgba(214, 236, 228, .2);
      background: rgba(255, 255, 255, .025);
      color: var(--text);
      padding: 8px 14px;
      font-size: 11px;
      font-weight: 650;
      transition: transform .15s, background .15s, border-color .15s;
    }
    button:hover {
      transform: translateY(-1px);
      background: rgba(255, 255, 255, .055);
      border-color: rgba(214, 236, 228, .28);
    }
    button.primary {
      background: linear-gradient(180deg, #72e3b6, #4fce9b);
      border-color: transparent;
      color: #04251a;
      box-shadow: 0 12px 30px rgba(52, 190, 136, .18), inset 0 1px 0 rgba(255, 255, 255, .4);
    }
    button.primary:hover { background: linear-gradient(180deg, #83ecc2, #5ad7a5); }
    button.danger {
      background: rgba(255, 139, 139, .09);
      border-color: rgba(255, 139, 139, .22);
      color: var(--danger);
    }
    input, textarea, select {
      background: rgba(0, 0, 0, .18);
      border: 1px solid rgba(214, 236, 228, .18);
      border-radius: 10px;
      padding: 9px 11px;
      color: var(--text);
      font-size: 12px;
    }
    [data-theme="light"] input, [data-theme="light"] textarea, [data-theme="light"] select {
      background: rgba(255, 255, 255, .55);
    }
    input:focus, textarea:focus, select:focus {
      border-color: var(--accent);
      outline: 2px solid rgba(97, 220, 170, .12);
    }
    label {
      font-size: 9px;
      letter-spacing: .14em;
      text-transform: uppercase;
      color: var(--muted);
    }
    .badge {
      font-size: 9px;
      letter-spacing: .08em;
      text-transform: uppercase;
      padding: 3px 9px;
      background: rgba(128, 150, 142, .06);
    }
    .badge.healthy {
      color: var(--accent);
      border-color: rgba(97, 220, 170, .2);
      background: rgba(97, 220, 170, .08);
    }
    .badge.degraded {
      color: var(--warn);
      border-color: rgba(240, 187, 114, .22);
      background: rgba(240, 187, 114, .08);
    }
    .badge.unhealthy, .badge.unknown {
      color: var(--danger);
      border-color: rgba(255, 139, 139, .2);
      background: rgba(255, 139, 139, .08);
    }
    .badge.neutral { color: var(--muted); }
    .mono { font-family: var(--mono); font-size: 11px; }
    /* hero */
    .hero {
      position: relative;
      display: grid;
      grid-template-columns: minmax(0, 1.12fr) minmax(280px, .88fr);
      align-items: center;
      gap: 18px;
      min-height: 330px;
      padding: 30px 34px;
      margin-bottom: 18px;
      overflow: hidden;
      background: linear-gradient(135deg, rgba(22, 38, 39, .72), rgba(10, 20, 23, .52));
      border: 1px solid var(--line);
      border-radius: var(--radius);
      box-shadow: var(--shadow);
      backdrop-filter: blur(20px) saturate(140%);
    }
    [data-theme="light"] .hero {
      background: linear-gradient(135deg, rgba(255, 255, 255, .74), rgba(235, 244, 238, .58));
    }
    .hero::before {
      content: "";
      position: absolute;
      inset: 0 8% auto 0;
      height: 1px;
      background: linear-gradient(
        90deg,
        rgba(255, 255, 255, .28),
        rgba(231, 197, 131, .08),
        transparent
      );
      pointer-events: none;
    }
    .hero::after {
      content: "";
      position: absolute;
      inset: auto -7% -55% 39%;
      height: 95%;
      background: radial-gradient(ellipse at center, rgba(97, 220, 170, .14), transparent 66%);
      pointer-events: none;
      filter: blur(10px);
    }
    .hero-copy { position: relative; z-index: 2; min-width: 0; }
    .eyebrow {
      display: flex;
      align-items: center;
      gap: 10px;
      font-size: 8px;
      letter-spacing: .26em;
      color: var(--gold);
      text-transform: uppercase;
    }
    .eyebrow::before {
      content: "";
      width: 26px;
      height: 1px;
      background: linear-gradient(90deg, var(--gold), transparent);
    }
    .hero h2 {
      margin: 18px 0 12px;
      font: 500 clamp(40px, 4vw, 57px)/.99 var(--display);
      letter-spacing: -.045em;
    }
    .hero h2 em { font-style: italic; font-weight: 400; color: var(--gold); }
    .hero p { max-width: 430px; margin: 0; color: var(--muted); font-size: 13px; line-height: 1.7; }
    .hero-rule {
      width: 170px;
      height: 1px;
      margin: 20px 0 15px;
      background: linear-gradient(90deg, var(--gold), rgba(231, 197, 131, .12), transparent);
    }
    .hero-meta {
      display: flex;
      flex-wrap: wrap;
      gap: 6px 18px;
      font: 9px var(--mono);
      color: var(--muted);
    }
    .hero-meta b { color: var(--text); font-weight: 500; }
    .hero .actions { margin-top: 22px; }
    .astrolabe {
      position: relative;
      z-index: 2;
      width: min(320px, 100%);
      aspect-ratio: 1;
      justify-self: center;
      color: var(--gold);
    }
    .astrolabe svg { position: absolute; inset: 0; width: 100%; height: 100%; overflow: visible; }
    .astro-orbit { transform-origin: 170px 170px; animation: astro 160s linear infinite; }
    @keyframes astro { to { transform: rotate(360deg); } }
    .astro-outer { fill: none; stroke: rgba(231, 197, 131, .42); stroke-width: 1; }
    .astro-ticks {
      fill: none;
      stroke: rgba(231, 197, 131, .45);
      stroke-width: 9;
      stroke-dasharray: 1 8;
    }
    .astro-dash {
      fill: none;
      stroke: rgba(231, 197, 131, .24);
      stroke-width: 1;
      stroke-dasharray: 3 7;
    }
    .astro-cross { color: rgba(231, 197, 131, .45); fill: none; }
    .astro-mid { fill: none; stroke: rgba(214, 236, 228, .12); stroke-width: 1; }
    .astro-arc {
      fill: none;
      stroke: var(--accent);
      stroke-width: 3;
      stroke-linecap: round;
      stroke-dasharray: 754;
      stroke-dashoffset: 36;
      filter: drop-shadow(0 0 7px rgba(97, 220, 170, .35));
    }
    .astrolabe.degraded .astro-arc {
      stroke: var(--warn);
      filter: drop-shadow(0 0 7px rgba(240, 187, 114, .3));
    }
    .astrolabe.unhealthy .astro-arc {
      stroke: var(--danger);
      filter: drop-shadow(0 0 7px rgba(255, 139, 139, .3));
    }
    .astro-line { fill: none; stroke: rgba(214, 236, 228, .14); stroke-width: 1; }
    .astro-nodes circle {
      fill: var(--accent);
      filter: drop-shadow(0 0 5px rgba(97, 220, 170, .5));
    }
    .astro-core { fill: rgba(97, 220, 170, .06); stroke: rgba(97, 220, 170, .32); stroke-width: 1; }
    .astro-eye { fill: none; stroke: var(--gold); stroke-width: 1.1; opacity: .92; }
    .astro-center {
      position: absolute;
      inset: 0;
      display: grid;
      place-content: center;
      text-align: center;
    }
    .astro-center strong {
      font: 600 12px var(--ui, "Segoe UI", sans-serif);
      letter-spacing: .2em;
      color: var(--accent);
    }
    .astro-center span {
      font: 8px var(--mono);
      letter-spacing: .14em;
      color: var(--muted);
      margin-top: 4px;
    }
    .astro-center i {
      display: block;
      width: 22px;
      height: 1px;
      background: linear-gradient(90deg, transparent, var(--gold), transparent);
      margin: 7px auto 0;
    }
    .astro-label {
      position: absolute;
      font-size: 7px;
      letter-spacing: .16em;
      color: var(--muted);
      white-space: nowrap;
      transform: translate(-50%, -50%);
    }
    .astro-label b {
      display: block;
      color: var(--muted);
      font-weight: 600;
      font-size: 8px;
      letter-spacing: .1em;
    }
    .l-core { left: 50%; top: 7%; }
    .l-mind { left: 80%; top: 24%; }
    .l-memory { left: 80%; top: 77%; }
    .l-tools { left: 50%; top: 94%; }
    .l-agent { left: 20%; top: 77%; }
    .l-control { left: 20%; top: 24%; }
    [data-theme="light"] .astro-outer,
    [data-theme="light"] .astro-ticks,
    [data-theme="light"] .astro-dash { stroke: rgba(111, 80, 21, .42); }
    [data-theme="light"] .astro-cross { color: rgba(111, 80, 21, .45); }
    [data-theme="light"] .astro-mid { stroke: rgba(18, 48, 38, .16); }
    [data-theme="light"] .astro-line { stroke: rgba(18, 48, 38, .16); }
    /* ---- Observatory view system ---- */
    .nav-group { display: grid; gap: 2px; margin-bottom: 10px; }
    .nav-label {
      padding: 2px 13px 6px;
      font: 8px var(--mono);
      letter-spacing: .22em;
      text-transform: uppercase;
      color: var(--muted);
      opacity: .72;
    }
    .view-head {
      position: relative;
      padding-bottom: 18px;
      margin-bottom: 20px;
      border-bottom: 1px solid var(--line);
    }
    .view-head::after {
      content: "";
      position: absolute;
      left: 0;
      bottom: -1px;
      width: 120px;
      height: 1px;
      background: linear-gradient(90deg, var(--gold), transparent);
      opacity: .55;
    }
    .view-head .eyebrow { margin-bottom: 10px; }
    .hero h2:focus,
    .hero h2:focus-visible { outline: none; }
    .panel-lede {
      margin: -4px 0 14px;
      color: var(--muted);
      font-size: 11px;
      line-height: 1.6;
    }
    .panel > h2:not(.panel-subhead) {
      display: flex;
      align-items: center;
      gap: 10px;
      padding-bottom: 12px;
      border-bottom: 1px solid var(--line);
      margin-bottom: 14px;
    }
    .panel > h2:not(.panel-subhead)::before {
      content: "";
      width: 5px;
      height: 5px;
      border-radius: 50%;
      background: var(--gold);
      box-shadow: 0 0 10px rgba(231, 197, 131, .35);
      flex: none;
    }
    .item {
      padding: 11px 13px;
      margin: 5px 0;
      border: 1px solid transparent;
      border-radius: 12px;
      transition: background .16s, border-color .16s, transform .16s;
    }
    .item:last-child { border-bottom: 1px solid transparent; }
    .item:hover {
      background: rgba(255, 255, 255, .035);
      border-color: var(--line);
      transform: translateX(2px);
    }
    [data-theme="light"] .item:hover { background: rgba(18, 48, 38, .035); }
    .item-head { align-items: center; gap: 12px; }
    .item-head strong { font-weight: 600; letter-spacing: -.005em; }
    .item .muted { margin-top: 3px; }
    .detail {
      border: 1px solid var(--line);
      border-radius: 14px;
      padding: 16px;
      margin-top: 14px;
      background: rgba(0, 0, 0, .16);
    }
    [data-theme="light"] .detail { background: rgba(255, 255, 255, .42); }
    .detail-placeholder {
      padding: 26px 18px;
      text-align: center;
      border: 1px dashed var(--line);
      border-radius: 14px;
    }
    .detail-title {
      font: 500 18px/1.35 var(--display);
      letter-spacing: -.015em;
      margin-bottom: 4px;
    }
    .ledger-grid {
      display: grid;
      grid-template-columns: minmax(0, 1.05fr) minmax(340px, .95fr);
      gap: 16px;
      align-items: start;
      margin-top: 16px;
    }
    .ledger-detail { position: sticky; top: 86px; }
    .ledger-scroll {
      max-height: 560px;
      overflow-y: auto;
      padding-right: 4px;
      scrollbar-width: thin;
      scrollbar-color: var(--line) transparent;
    }
    .agent-grid {
      display: grid;
      grid-template-columns: minmax(0, 1.08fr) minmax(380px, .92fr);
      gap: 16px;
      align-items: start;
      margin-top: 16px;
    }
    .agent-state { min-height: 320px; }
    .run-state {
      display: flex;
      align-items: center;
      gap: 10px;
      padding: 13px 15px;
      border: 1px solid var(--line);
      border-radius: 12px;
      background: rgba(0, 0, 0, .16);
      font: 11px var(--mono);
      color: var(--muted);
    }
    .run-state::before {
      content: "";
      width: 7px;
      height: 7px;
      border-radius: 50%;
      background: var(--muted);
      opacity: .55;
      flex: none;
    }
    .run-state.running::before {
      background: var(--accent);
      opacity: 1;
      box-shadow: 0 0 0 4px rgba(97, 220, 170, .08);
    }
    .run-state.failed::before {
      background: var(--danger);
      opacity: 1;
    }
    [data-theme="light"] .run-state { background: rgba(255, 255, 255, .45); }
    .agent-history .ledger-scroll { max-height: 520px; margin-top: 6px; }
    .approvals-grid {
      display: grid;
      grid-template-columns: minmax(0, 1.25fr) minmax(320px, .75fr);
      gap: 16px;
      align-items: start;
    }
    .approval-guide { padding: 24px; }
    .approval-guide h2 { font-size: 22px; line-height: 1.2; }
    .approval-guide .eyebrow { margin-bottom: 14px; }
    .guide-rule {
      height: 1px;
      margin: 16px 0;
      background: linear-gradient(90deg, var(--gold), rgba(231, 197, 131, .08), transparent);
    }
    .guide-list {
      margin: 0;
      padding: 0;
      list-style: none;
      display: grid;
      gap: 10px;
      color: var(--muted);
      font-size: 11px;
      line-height: 1.6;
    }
    .guide-list li { padding-left: 15px; position: relative; }
    .guide-list li::before {
      content: "";
      position: absolute;
      left: 0;
      top: .55em;
      width: 5px;
      height: 5px;
      border-radius: 50%;
      background: var(--gold);
      opacity: .75;
    }
    .guide-list b { color: var(--text); font-weight: 600; }
    .services-grid { align-items: start; }
    .services-grid .panel { height: 100%; }
    .services-grid .panel > h2:not(.panel-subhead) { margin-bottom: 12px; }
    .approval { border-left: 2px solid rgba(240, 187, 114, .55); }
    .approval .head strong { letter-spacing: .01em; }
    .component { padding: 8px 2px; }
    #components {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 0 22px;
    }
    #plans.empty,
    #tasks.empty,
    #approvals.empty,
    #runs.empty,
    #workspaces.empty,
    #timeline.empty,
    #result.empty {
      padding: 26px 18px;
      border: 1px dashed var(--line);
      border-radius: 12px;
      text-align: center;
      background: rgba(0, 0, 0, .10);
    }
    [data-theme="light"] #plans.empty,
    [data-theme="light"] #tasks.empty,
    [data-theme="light"] #approvals.empty,
    [data-theme="light"] #runs.empty,
    [data-theme="light"] #workspaces.empty,
    [data-theme="light"] #timeline.empty,
    [data-theme="light"] #result.empty {
      background: rgba(255, 255, 255, .32);
    }
    @media (max-width: 980px) {
      .shell { grid-template-columns: 1fr; }
      .hero { grid-template-columns: minmax(0, 1fr) minmax(230px, .8fr); padding: 26px 26px; }
      .astrolabe { width: min(260px, 100%); }
      .nav-group { display: contents; }
      .nav-label { display: none; }
      .ledger-grid, .agent-grid, .approvals-grid { grid-template-columns: 1fr; }
      .ledger-detail { position: static; }
      .ledger-scroll { max-height: 420px; }
    }
    @media (max-width: 760px) {
      .hero { grid-template-columns: 1fr; min-height: 0; padding: 24px 20px; }
      .astrolabe { width: min(220px, 70%); order: -1; margin: 0 auto; }
      .hero h2 { font-size: clamp(36px, 10vw, 48px); }
    }
    @media (max-width: 640px) {
      .topbar { padding: 10px 15px; }
      .shell { grid-template-columns: 1fr; }
      .sidebar { padding: 12px 15px; }
      .content { padding: 18px 15px 44px; }
      .hero { padding: 22px 18px; }
      .hero h2 { font-size: 36px; }
      .hero p { font-size: 11px; }
      .hero-meta { font-size: 8px; gap: 4px 10px; }
      .astro-label { font-size: 6px; }
      .astro-label b { font-size: 7px; }
      .stat { min-height: 118px; }
      .stat-value { font-size: 27px; }
      .view-head { padding-bottom: 14px; }
      .view-head h2 { font-size: 28px; }
      .panel-lede { font-size: 10px; }
      .agent-state { min-height: 0; }
      #components { grid-template-columns: 1fr; }
    }
    @media (prefers-reduced-motion: reduce) {
      .astro-orbit { animation: none; }
    }
    /* ---- Chat ---- */
    .sr-only {
      position: absolute;
      width: 1px;
      height: 1px;
      padding: 0;
      margin: -1px;
      overflow: hidden;
      clip: rect(0, 0, 0, 0);
      white-space: nowrap;
      border: 0;
    }
    .chat-layout {
      display: grid;
      grid-template-columns: minmax(230px, 280px) minmax(0, 1fr);
      gap: 16px;
      align-items: stretch;
    }
    .chat-layout .panel { margin-bottom: 0; }
    .chat-sessions-panel {
      display: flex;
      flex-direction: column;
      min-height: 560px;
    }
    .chat-sessions-panel .actions {
      margin-top: auto;
      padding-top: 12px;
    }
    .chat-session-list {
      display: grid;
      gap: 4px;
      max-height: 440px;
      overflow-y: auto;
      padding-right: 4px;
      scrollbar-width: thin;
      scrollbar-color: var(--line) transparent;
    }
    .chat-session-row {
      display: flex;
      align-items: stretch;
      gap: 4px;
      border: 1px solid transparent;
      border-radius: 12px;
      transition: background .16s, border-color .16s;
    }
    .chat-session-row:hover {
      background: rgba(255, 255, 255, .035);
      border-color: var(--line);
    }
    .chat-session-row.active {
      background: linear-gradient(90deg, rgba(97, 220, 170, .12), rgba(97, 220, 170, .02));
      border-color: rgba(97, 220, 170, .2);
    }
    [data-theme="light"] .chat-session-row:hover { background: rgba(18, 48, 38, .035); }
    [data-theme="light"] .chat-session-row.active {
      background: linear-gradient(90deg, rgba(13, 123, 89, .10), rgba(13, 123, 89, .02));
      border-color: rgba(13, 123, 89, .18);
    }
    .chat-session-open {
      flex: 1 1 auto;
      min-width: 0;
      display: grid;
      gap: 3px;
      text-align: left;
      background: transparent;
      border: 0;
      padding: 10px 8px 10px 12px;
      border-radius: 12px;
    }
    .chat-session-open:hover {
      background: transparent;
      transform: none;
    }
    .chat-session-open strong {
      font-weight: 600;
      font-size: 12px;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .chat-session-open .muted { font-size: 10px; }
    .chat-session-delete {
      flex: none;
      width: 32px;
      min-height: 32px;
      padding: 0;
      align-self: center;
      background: transparent;
      border-color: transparent;
      color: var(--muted);
      font-size: 16px;
      line-height: 1;
    }
    .chat-session-delete:hover {
      color: var(--danger);
      border-color: rgba(255, 139, 139, .22);
      background: rgba(255, 139, 139, .08);
    }
    .chat-main {
      display: flex;
      flex-direction: column;
      min-height: 560px;
    }
    .chat-main-head {
      display: flex;
      align-items: flex-start;
      justify-content: space-between;
      gap: 12px;
      padding-bottom: 14px;
      margin-bottom: 14px;
      border-bottom: 1px solid var(--line);
    }
    .panel .chat-main-head h2 {
      margin: 0 0 4px;
      padding: 0;
      border: 0;
      font: 500 22px/1.25 var(--display);
      letter-spacing: -.015em;
      color: var(--text);
    }
    .panel .chat-main-head h2::before { content: none; }
    .chat-main-head .muted { font-size: 11px; }
    .chat-messages {
      flex: 1 1 auto;
      min-height: 280px;
      max-height: 54vh;
      overflow-y: auto;
      display: flex;
      flex-direction: column;
      gap: 14px;
      padding: 4px 6px 10px 2px;
      scrollbar-width: thin;
      scrollbar-color: var(--line) transparent;
    }
    .chat-empty {
      margin: auto;
      max-width: 420px;
      text-align: center;
      padding: 30px 16px;
      display: grid;
      justify-items: center;
      gap: 8px;
      color: var(--muted);
    }
    .chat-empty p {
      margin: 0;
      font: 500 21px/1.2 var(--display);
      color: var(--text);
    }
    .chat-empty span { font-size: 11px; line-height: 1.6; }
    .chat-empty-mark {
      width: 54px;
      height: 54px;
      border-radius: 50%;
      border: 1px solid rgba(231, 197, 131, .42);
      color: var(--gold);
      display: grid;
      place-items: center;
      font: 600 15px var(--display);
      letter-spacing: .06em;
      box-shadow: inset 0 0 0 5px rgba(231, 197, 131, .045), 0 0 26px rgba(231, 197, 131, .09);
    }
    .chat-bubble {
      max-width: min(82%, 680px);
      display: grid;
      gap: 5px;
      padding: 12px 14px;
      border: 1px solid var(--line);
      border-radius: 16px;
      background: rgba(0, 0, 0, .16);
    }
    [data-theme="light"] .chat-bubble { background: rgba(255, 255, 255, .46); }
    .chat-bubble.user {
      align-self: flex-end;
      border-color: rgba(97, 220, 170, .25);
      background: rgba(97, 220, 170, .09);
      border-bottom-right-radius: 5px;
    }
    [data-theme="light"] .chat-bubble.user {
      background: rgba(13, 123, 89, .08);
      border-color: rgba(13, 123, 89, .22);
    }
    .chat-bubble.assistant {
      align-self: flex-start;
      border-bottom-left-radius: 5px;
    }
    .chat-bubble-head {
      display: flex;
      align-items: baseline;
      justify-content: space-between;
      gap: 12px;
    }
    .chat-bubble-head strong {
      font: 600 10px var(--display);
      letter-spacing: .12em;
      text-transform: uppercase;
      color: var(--gold);
    }
    .chat-bubble.user .chat-bubble-head strong { color: var(--accent); }
    .chat-bubble-head .muted { font-size: 9px; font-family: var(--mono); }
    .chat-bubble-body {
      white-space: pre-wrap;
      overflow-wrap: anywhere;
      font-size: 13px;
      line-height: 1.65;
      color: var(--text);
    }
    .chat-form {
      margin-top: 12px;
      border-top: 1px solid var(--line);
      padding-top: 12px;
    }
    .chat-form textarea {
      min-height: 74px;
      max-height: 220px;
      resize: vertical;
      font-size: 13px;
    }
    .chat-compose-actions {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      margin-top: 10px;
    }
    .chat-history-note:empty { display: none; }
    .chat-history-note {
      font-size: 10px;
      line-height: 1.5;
      margin-bottom: 8px;
      color: var(--warn);
    }
    @media (max-width: 980px) {
      .chat-layout { grid-template-columns: 1fr; }
      .chat-sessions-panel { min-height: 0; }
      .chat-session-list { max-height: 220px; }
    }
    @media (max-width: 640px) {
      .chat-bubble { max-width: 92%; }
      .chat-compose-actions { flex-wrap: wrap; }
      .chat-compose-actions button { flex: 1 1 auto; }
    }
    """
