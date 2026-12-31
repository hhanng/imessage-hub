"""Zero-CDN local Web Approval Inbox HTML/CSS/JS rendered strictly on 127.0.0.1."""

from __future__ import annotations

import html


def render_dashboard_html(*, port: int) -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>iMessage Hub — Local Approval Inbox</title>
<style>
  :root {{
    --bg: #0f1117;
    --panel: #171a23;
    --panel-2: #1e2230;
    --border: #2a3042;
    --text: #e8ecf5;
    --muted: #94a0b8;
    --accent: #3b82f6;
    --accent-hover: #2563eb;
    --ok: #22c55e;
    --warn: #f59e0b;
    --danger: #ef4444;
    --radius: 12px;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", Roboto, sans-serif;
    background: var(--bg);
    color: var(--text);
    line-height: 1.45;
  }}
  header {{
    position: sticky;
    top: 0;
    z-index: 10;
    background: rgba(15, 17, 23, 0.92);
    backdrop-filter: blur(10px);
    border-bottom: 1px solid var(--border);
    padding: 14px 24px;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
  }}
  .brand {{
    display: flex;
    align-items: center;
    gap: 10px;
    font-weight: 700;
    font-size: 16px;
  }}
  .pill {{
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 3px 10px;
    border-radius: 999px;
    font-size: 12px;
    font-weight: 600;
    border: 1px solid var(--border);
    background: var(--panel-2);
    color: var(--muted);
  }}
  .pill.ok {{ color: #86efac; border-color: rgba(34,197,94,0.35); background: rgba(34,197,94,0.12); }}
  .pill.warn {{ color: #fcd34d; border-color: rgba(245,158,11,0.35); background: rgba(245,158,11,0.12); }}
  .pill.danger {{ color: #fca5a5; border-color: rgba(239,68,68,0.4); background: rgba(239,68,68,0.14); }}
  .toolbar {{ display: flex; gap: 8px; flex-wrap: wrap; }}
  button {{
    cursor: pointer;
    border: 1px solid var(--border);
    background: var(--panel-2);
    color: var(--text);
    padding: 7px 13px;
    border-radius: 8px;
    font-size: 13px;
    font-weight: 600;
    transition: background 0.15s, border-color 0.15s;
  }}
  button:hover {{ background: #272c3d; }}
  button.primary {{ background: var(--accent); border-color: var(--accent); color: #fff; }}
  button.primary:hover {{ background: var(--accent-hover); }}
  button.approve {{ background: #15803d; border-color: #16a34a; color: #fff; }}
  button.approve:hover {{ background: #166534; }}
  button.danger {{ background: rgba(239,68,68,0.15); border-color: rgba(239,68,68,0.4); color: #fca5a5; }}
  button.danger:hover {{ background: rgba(239,68,68,0.28); }}
  main {{ max-width: 1120px; margin: 0 auto; padding: 20px 24px 60px; }}
  .status-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(175px, 1fr));
    gap: 12px;
    margin-bottom: 18px;
  }}
  .flow-hero {{
    background: linear-gradient(135deg, #131826 0%, #192033 100%);
    border: 1px solid var(--border);
    border-radius: 16px;
    padding: 20px 24px;
    margin-bottom: 16px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    overflow-x: auto;
  }}
  .flow-node {{
    display: flex;
    flex-direction: column;
    align-items: center;
    min-width: 108px;
    flex-shrink: 0;
    text-align: center;
    gap: 8px;
  }}
  @media (max-width: 680px) {{
    .flow-hero {{ padding: 14px 12px; gap: 6px; }}
    .flow-node {{ min-width: 86px; }}
    .flow-icon {{ width: 50px; height: 50px; border-radius: 13px; }}
    .flow-title {{ font-size: 12px; }}
    .flow-node .pill {{ font-size: 10px; padding: 2px 7px; }}
    .flow-beam {{ min-width: 28px; }}
  }}
  .flow-icon {{
    position: relative;
    width: 62px;
    height: 62px;
    border-radius: 16px;
    display: flex;
    align-items: center;
    justify-content: center;
    border: 1px solid #334155;
    background: #1b2234;
    box-shadow: 0 8px 22px rgba(0, 0, 0, 0.28);
  }}
  .flow-icon.ai-grid {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 5px;
    padding: 8px;
  }}
  .ai-tile {{
    border-radius: 6px;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 11px;
    font-weight: 800;
    color: #fff;
  }}
  .flow-icon.hub {{
    background: linear-gradient(145deg, #1e293b, #0f172a);
    border-color: rgba(59, 130, 246, 0.55);
  }}
  .flow-icon.imsg {{
    background: linear-gradient(145deg, #4ade80, #22c55e);
    border-color: rgba(74, 222, 128, 0.6);
  }}
  .badge-247 {{
    position: absolute;
    right: -10px;
    bottom: -6px;
    background: #22c55e;
    color: #fff;
    font-size: 10px;
    font-weight: 800;
    padding: 2px 7px;
    border-radius: 999px;
    border: 2px solid #141927;
  }}
  .flow-title {{ font-weight: 700; font-size: 14px; color: var(--text); }}
  .flow-beam {{
    flex: 1;
    min-width: 72px;
    height: 24px;
    position: relative;
    display: flex;
    align-items: center;
  }}
  .flow-track {{
    width: 100%;
    height: 3px;
    border-radius: 999px;
    position: relative;
    overflow: hidden;
  }}
  .flow-track.blue {{ background: rgba(59, 130, 246, 0.25); }}
  .flow-track.green {{ background: rgba(34, 197, 94, 0.25); }}
  .flow-pulse {{
    position: absolute;
    top: -1px;
    left: -35%;
    width: 42%;
    height: 5px;
    border-radius: 999px;
    animation: beamMove 1.8s cubic-bezier(0.4, 0, 0.2, 1) infinite;
  }}
  .flow-track.blue .flow-pulse {{
    background: linear-gradient(90deg, transparent, #60a5fa, #93c5fd, transparent);
    box-shadow: 0 0 12px #3b82f6;
  }}
  .flow-track.green .flow-pulse {{
    background: linear-gradient(90deg, transparent, #4ade80, #bbf7d0, transparent);
    box-shadow: 0 0 12px #22c55e;
    animation-delay: 0.9s;
  }}
  .flow-arrow {{
    width: 0;
    height: 0;
    border-top: 5px solid transparent;
    border-bottom: 5px solid transparent;
    margin-left: -1px;
  }}
  .flow-arrow.blue {{ border-left: 8px solid #3b82f6; }}
  .flow-arrow.green {{ border-left: 8px solid #22c55e; }}
  .voice-bars {{ display: flex; align-items: center; gap: 3px; height: 28px; }}
  .voice-bars span {{
    width: 4px;
    border-radius: 999px;
    background: #60a5fa;
    animation: eqPulse 1.4s ease-in-out infinite;
  }}
  .voice-bars span:nth-child(1) {{ height: 10px; animation-delay: 0s; }}
  .voice-bars span:nth-child(2) {{ height: 22px; animation-delay: 0.15s; background: #93c5fd; }}
  .voice-bars span:nth-child(3) {{ height: 28px; animation-delay: 0.3s; background: #3b82f6; }}
  .voice-bars span:nth-child(4) {{ height: 18px; animation-delay: 0.45s; background: #93c5fd; }}
  .voice-bars span:nth-child(5) {{ height: 12px; animation-delay: 0.6s; }}
  @keyframes beamMove {{
    0% {{ left: -40%; opacity: 0; }}
    15% {{ opacity: 1; }}
    85% {{ opacity: 1; }}
    100% {{ left: 105%; opacity: 0; }}
  }}
  @keyframes eqPulse {{
    0%, 100% {{ transform: scaleY(0.65); opacity: 0.8; }}
    50% {{ transform: scaleY(1.1); opacity: 1; }}
  }}
  .stat-card {{
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 14px 16px;
  }}
  .stat-label {{ font-size: 12px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; }}
  .stat-val {{ font-size: 24px; font-weight: 700; margin-top: 4px; }}
  .banner {{
    background: rgba(245, 158, 11, 0.12);
    border: 1px solid rgba(245, 158, 11, 0.4);
    color: #fde68a;
    border-radius: var(--radius);
    padding: 12px 16px;
    margin-bottom: 16px;
    font-size: 13px;
    display: none;
  }}
  .tabs {{
    display: flex;
    gap: 6px;
    border-bottom: 1px solid var(--border);
    margin-bottom: 18px;
    flex-wrap: wrap;
  }}
  .tab {{
    background: transparent;
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 0;
    padding: 10px 14px;
    color: var(--muted);
  }}
  .tab.active {{
    color: var(--text);
    border-bottom-color: var(--accent);
  }}
  .card {{
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 16px;
    margin-bottom: 12px;
  }}
  .card-head {{
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 10px;
    margin-bottom: 8px;
    flex-wrap: wrap;
  }}
  .meta {{ font-size: 12px; color: var(--muted); }}
  textarea, input[type="text"], select {{
    width: 100%;
    background: var(--bg);
    color: var(--text);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 9px 11px;
    font-family: inherit;
    font-size: 14px;
    margin: 8px 0;
  }}
  .actions {{ display: flex; gap: 8px; flex-wrap: wrap; margin-top: 10px; align-items: center; }}
  .empty {{
    text-align: center;
    padding: 36px 20px;
    color: var(--muted);
    background: var(--panel);
    border: 1px dashed var(--border);
    border-radius: var(--radius);
  }}
  .toast {{
    position: fixed;
    right: 20px;
    bottom: 20px;
    background: var(--panel-2);
    border: 1px solid var(--accent);
    color: var(--text);
    padding: 11px 16px;
    border-radius: 10px;
    font-size: 13px;
    box-shadow: 0 8px 30px rgba(0,0,0,0.4);
    display: none;
    z-index: 99;
    max-width: 420px;
  }}
  a.link-btn {{
    text-decoration: none;
    color: #93c5fd;
    font-size: 13px;
    font-weight: 600;
    padding: 7px 10px;
    border: 1px solid rgba(147,197,253,0.3);
    border-radius: 8px;
  }}
  .att-box {{
    margin: 8px 0;
    padding: 10px 12px;
    border-radius: 8px;
    border: 1px solid var(--border);
    background: var(--panel-2);
    font-size: 13px;
  }}
  .att-row {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    flex-wrap: wrap;
  }}
  .att-preview {{
    margin-top: 8px;
  }}
  .att-preview img, .att-preview video {{
    max-width: 100%;
    max-height: 260px;
    border-radius: 8px;
    border: 1px solid var(--border);
    display: block;
  }}
  code {{
    background: var(--panel-2);
    padding: 2px 6px;
    border-radius: 5px;
    font-size: 12px;
  }}
</style>
</head>
<body>
<header>
  <div class="brand">
    <span>iMessage Hub</span>
    <span class="pill" id="fda-pill">Checking permissions...</span>
    <span class="pill" id="watcher-pill">Watcher: ...</span>
    <span class="pill" id="mode-pill">Gate: ...</span>
  </div>
  <div class="toolbar">
    <button onclick="runTriageNow()">Run Catch-Up Triage</button>
    <button onclick="syncVault()">Sync Markdown Vault</button>
    <button class="primary" onclick="refreshAll()">Refresh</button>
  </div>
</header>

<main>
  <div id="fda-banner" class="banner"></div>

  <div class="flow-hero" aria-label="Animated AI to Voice Twin Hub to iMessage pipeline">
    <div class="flow-node">
      <div class="flow-icon ai-grid">
        <div class="ai-tile" style="background:#d97757">✳</div>
        <div class="ai-tile" style="background:linear-gradient(135deg,#6366f1,#3b82f6)">✦</div>
        <div class="ai-tile" style="background:#10a37f">◎</div>
        <div class="ai-tile" style="background:#0f172a;border:1px solid #475569">HH</div>
      </div>
      <div class="flow-title">Han Han + AI</div>
      <span class="pill" id="flow-ai-pill">Antigravity · Claude</span>
    </div>

    <div class="flow-beam">
      <div class="flow-track blue"><div class="flow-pulse"></div></div>
      <div class="flow-arrow blue"></div>
    </div>

    <div class="flow-node">
      <div class="flow-icon hub">
        <div class="voice-bars"><span></span><span></span><span></span><span></span><span></span></div>
        <span class="badge-247">24/7</span>
      </div>
      <div class="flow-title">Voice Twin Hub</div>
      <span class="pill" id="flow-voice-pill" style="background:rgba(59,130,246,0.2);border-color:rgba(59,130,246,0.45);color:#93c5fd">MCP · 22 Tools</span>
    </div>

    <div class="flow-beam">
      <div class="flow-track green"><div class="flow-pulse"></div></div>
      <div class="flow-arrow green"></div>
    </div>

    <div class="flow-node">
      <div class="flow-icon imsg">
        <svg width="32" height="32" viewBox="0 0 36 36" fill="none"><path d="M18 5C10.3 5 4 10.1 4 16.4c0 3.5 2 6.7 5.1 8.8-.3 1.8-1.2 3.5-2.4 4.7 2.5-.2 5.1-1.1 7.1-2.4 1.3.3 2.7.5 4.2.5 7.7 0 14-5.1 14-11.4S25.7 5 18 5z" fill="#fff"/></svg>
      </div>
      <div class="flow-title">iMessage</div>
      <span class="pill ok" id="flow-sent-pill">Sent as You ✓</span>
    </div>
  </div>

  <div class="card" style="display:flex;flex-wrap:wrap;gap:10px;align-items:center;justify-content:space-between;padding:12px 16px;margin-bottom:16px;">
    <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
      <strong style="font-size:13px;">Background Extractor</strong>
      <select id="ext-backend" onchange="onBackendSelectChange()" style="width:auto;margin:0;padding:6px 10px;font-size:13px;">
        <option value="gemini">Gemini API (Cloud / Paid Private)</option>
        <option value="ollama">Ollama (100% Local)</option>
        <option value="claude">Claude API / CLI</option>
        <option value="heuristic">Heuristic (Offline / Zero-RAM)</option>
      </select>
      <input id="ext-model" type="text" placeholder="Model ID" style="width:220px;margin:0;padding:6px 10px;font-size:13px;" />
      <button class="primary" onclick="applyExtractor()">Apply</button>
    </div>
    <span class="pill" id="key-pill">API Key: ...</span>
  </div>

  <div class="status-grid">
    <div class="stat-card"><div class="stat-label">Pending Drafts</div><div class="stat-val" id="cnt-drafts">0</div></div>
    <div class="stat-card"><div class="stat-label">Staged Events / Tasks</div><div class="stat-val" id="cnt-staged">0</div></div>
    <div class="stat-card"><div class="stat-label">Proposed Memories</div><div class="stat-val" id="cnt-prop-mem">0</div></div>
    <div class="stat-card"><div class="stat-label">Verified Memories</div><div class="stat-val" id="cnt-active-mem">0</div></div>
    <div class="stat-card"><div class="stat-label">Injection Alerts</div><div class="stat-val" id="cnt-alerts">0</div></div>
  </div>

  <div class="tabs">
    <button class="tab active" data-tab="drafts" onclick="switchTab('drafts')">Outbound Drafts</button>
    <button class="tab" data-tab="staged" onclick="switchTab('staged')">Events, Reminders & Notes</button>
    <button class="tab" data-tab="memories" onclick="switchTab('memories')">Memories & Context</button>
    <button class="tab" data-tab="triage" onclick="switchTab('triage')">24/7 Triage & Alerts</button>
    <button class="tab" data-tab="voice" onclick="switchTab('voice')">Voice Twin</button>
    <button class="tab" data-tab="audit" onclick="switchTab('audit')">Security Audit Log</button>
  </div>

  <section id="tab-drafts"></section>
  <section id="tab-staged" style="display:none"></section>
  <section id="tab-memories" style="display:none"></section>
  <section id="tab-triage" style="display:none"></section>
  <section id="tab-voice" style="display:none"></section>
  <section id="tab-audit" style="display:none"></section>
</main>

<div id="toast" class="toast"></div>

<script>
let CSRF = sessionStorage.getItem('imessage-hub-csrf') || '';
async function unlockInbox() {{
  if (CSRF) return;
  const secret = window.prompt('Paste the local approval secret from ~/.imessage-hub/approval_secret');
  if (!secret) throw new Error('Inbox locked');
  const res = await fetch('/ui/unlock', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json' }},
    body: JSON.stringify({{ secret }}),
  }});
  const data = await res.json().catch(() => ({{}}));
  if (!res.ok) throw new Error(data.error || 'Unlock failed');
  CSRF = data.csrf_token;
  sessionStorage.setItem('imessage-hub-csrf', CSRF);
}}
let activeTab = 'drafts';
let _extractorInitialized = false;
const DEFAULT_MODELS = {{
  gemini: 'gemini-3.1-flash-lite',
  ollama: 'gemma3:4b',
  claude: 'claude-sonnet-4-20250514',
  heuristic: 'heuristic',
}};

function onBackendSelectChange() {{
  const b = document.getElementById('ext-backend').value;
  document.getElementById('ext-model').value = DEFAULT_MODELS[b] || '';
}}

async function applyExtractor() {{
  const backend = document.getElementById('ext-backend').value;
  const model = document.getElementById('ext-model').value.trim();
  try {{
    const res = await api('/ui/api/extractor', {{ method: 'POST', body: {{ backend, model }} }});
    _extractorInitialized = false;
    toast(`Switched extractor to ${{res.backend}} (${{res.model}}).`);
    refreshAll();
  }} catch (e) {{ toast('Switch failed: ' + e.message, true); }}
}}

function esc(str) {{
  return String(str ?? '').replace(/[&<>"']/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
}}

function formatBytes(n) {{
  const num = Number(n || 0);
  if (num < 1024) return num + ' B';
  if (num < 1024 * 1024) return (num / 1024).toFixed(1) + ' KB';
  return (num / (1024 * 1024)).toFixed(1) + ' MB';
}}

function baseName(p) {{
  return String(p || '').split('/').pop() || p;
}}

async function previewAttachment(draftId, mime) {{
  const box = document.getElementById('att-preview-' + draftId);
  if (!box) return;
  box.innerHTML = '<span class="meta">Loading preview...</span>';
  try {{
    await unlockInbox();
    const res = await fetch('/ui/api/drafts/' + draftId + '/attachment', {{
      headers: {{ 'X-CSRF-Token': CSRF }},
    }});
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    if ((mime || '').startsWith('video/')) {{
      box.innerHTML = `<video controls src="${{url}}"></video>`;
    }} else if ((mime || '').startsWith('image/')) {{
      box.innerHTML = `<img src="${{url}}" alt="Attachment preview" />`;
    }} else {{
      box.innerHTML = `<span class="meta">Preview unavailable for ${{esc(mime || 'file')}}.</span>`;
    }}
  }} catch (e) {{
    box.innerHTML = `<span class="meta" style="color:#fca5a5">Preview failed: ${{esc(e.message)}}</span>`;
  }}
}}

function toast(msg, isErr = false) {{
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.style.borderColor = isErr ? '#ef4444' : '#3b82f6';
  el.style.display = 'block';
  clearTimeout(window._toastTimer);
  window._toastTimer = setTimeout(() => el.style.display = 'none', 4500);
}}

async function api(path, opts = {{}}) {{
  await unlockInbox();
  const method = opts.method || 'GET';
  const headers = {{ 'X-CSRF-Token': CSRF, ...(opts.headers || {{}}) }};
  if (opts.body) headers['Content-Type'] = 'application/json';
  const res = await fetch(path, {{ method, headers, body: opts.body ? JSON.stringify(opts.body) : undefined }});
  const data = await res.json().catch(() => ({{}}));
  if (!res.ok) throw new Error(data.detail || data.error || `HTTP ${{res.status}}`);
  return data;
}}

function switchTab(name) {{
  activeTab = name;
  document.querySelectorAll('.tab').forEach(b => b.classList.toggle('active', b.dataset.tab === name));
  ['drafts', 'staged', 'memories', 'triage', 'voice', 'audit'].forEach(t => {{
    document.getElementById('tab-' + t).style.display = t === name ? 'block' : 'none';
  }});
}}

async function refreshAll() {{
  try {{
    const [status, drafts, staged, memories, triage, voice, audit] = await Promise.all([
      api('/ui/api/status'),
      api('/ui/api/drafts'),
      api('/ui/api/staged'),
      api('/ui/api/memories'),
      api('/ui/api/triage'),
      api('/ui/api/voice'),
      api('/ui/api/audit'),
    ]);
    renderStatus(status);
    renderDrafts(drafts.drafts || []);
    renderStaged(staged.items || []);
    renderMemories(memories.memories || []);
    renderTriage(triage.events || []);
    renderVoice(voice || {{}});
    renderAudit(audit.logs || []);
  }} catch (err) {{
    toast('Refresh failed: ' + err.message, true);
  }}
}}

function renderStatus(s) {{
  const transport = (s.transport && s.transport.backend) || (s.permissions && s.permissions.transport) || 'imessage';
  const ready = !!(s.permissions && (s.permissions.transport_ready ?? s.permissions.chat_db_readable));
  const fdaPill = document.getElementById('fda-pill');
  const labels = {{
    imessage: ready ? 'iMessage (chat.db): Connected' : 'iMessage: Needs Full Disk Access',
    android_web: ready ? 'Android (Google Messages Web): Connected' : 'Android (Google Messages Web): Not Paired',
    android_adb: ready ? 'Android (ADB): Connected' : 'Android (ADB): Disconnected',
    android_http: ready ? 'Android (Bridge): Connected' : 'Android (Bridge): Disconnected',
  }};
  fdaPill.textContent = labels[transport] || (ready ? `${{transport}}: Connected` : `${{transport}}: Disconnected`);
  fdaPill.className = 'pill ' + (ready ? 'ok' : 'warn');

  const banner = document.getElementById('fda-banner');
  if (!ready) {{
    banner.style.display = 'block';
    const msg = esc((s.permissions && (s.permissions.transport_message || s.permissions.chat_db_message)) || '');
    if (transport === 'imessage') {{
      banner.innerHTML = '<strong>Full Disk Access needed:</strong> ' + msg +
        ' — Grant Full Disk Access to the daemon binary or terminal running <code>imessage-hub serve</code>, then restart.';
    }} else if (transport === 'android_web') {{
      banner.innerHTML = '<strong>Google Messages for Web not paired:</strong> ' + msg +
        ' — Run <code>imessage-hub android-pair</code> and scan the QR code in Google Messages on your Android phone.';
    }} else if (transport === 'android_adb') {{
      banner.innerHTML = '<strong>Android ADB device not connected:</strong> ' + msg +
        ' — Enable USB/Wireless Debugging and run <code>imessage-hub android-devices</code>.';
    }} else {{
      banner.innerHTML = '<strong>Android HTTP bridge offline:</strong> ' + msg +
        ' — Start <code>android_bridge/termux_bridge.py</code> on your Android phone (and <code>imessage-hub android-devices --forward</code> over USB).';
    }}
  }} else {{
    banner.style.display = 'none';
  }}

  const wPill = document.getElementById('watcher-pill');
  wPill.textContent = 'Watcher: ' + (s.watcher?.stream_state || 'unknown') + ' (' + (s.extractor?.backend || 'heuristic') + ')';
  wPill.className = 'pill ' + (s.watcher?.stream_state?.includes('active') || s.watcher?.stream_state?.includes('live') ? 'ok' : 'warn');

  const mPill = document.getElementById('mode-pill');
  mPill.textContent = 'Send Gate: ' + (s.security?.send_approval_mode || 'web_only') + ' (' + (s.security?.sends_last_hour ?? 0) + '/' + (s.security?.max_sends_per_hour ?? 20) + '/hr)';

  if (!_extractorInitialized && s.extractor) {{
    document.getElementById('ext-backend').value = s.extractor.backend || 'gemini';
    document.getElementById('ext-model').value = s.extractor.model || '';
    _extractorInitialized = true;
  }}
  const kPill = document.getElementById('key-pill');
  const curBackend = s.extractor?.backend || 'heuristic';
  if (curBackend === 'gemini') {{
    const hasKey = !!s.permissions?.gemini_api_key_set;
    kPill.textContent = hasKey ? 'GEMINI_API_KEY: Configured' : 'GEMINI_API_KEY: Not Set (run `imessage-hub set-key gemini`)';
    kPill.className = 'pill ' + (hasKey ? 'ok' : 'warn');
  }} else if (curBackend === 'claude') {{
    const hasKey = !!s.permissions?.anthropic_api_key_set;
    kPill.textContent = hasKey ? 'ANTHROPIC_API_KEY: Configured' : 'ANTHROPIC_API_KEY: Using claude CLI fallback';
    kPill.className = 'pill ' + (hasKey ? 'ok' : 'warn');
  }} else if (curBackend === 'ollama') {{
    kPill.textContent = 'Local Ollama (Zero Cloud Calls)';
    kPill.className = 'pill ok';
  }} else {{
    kPill.textContent = 'Offline Heuristic (Zero RAM / Zero API Cost)';
    kPill.className = 'pill ok';
  }}

  const c = s.counts || {{}};
  document.getElementById('cnt-drafts').textContent = c.pending_drafts ?? 0;
  document.getElementById('cnt-staged').textContent = c.proposed_staged_items ?? 0;
  document.getElementById('cnt-prop-mem').textContent = c.proposed_memories ?? 0;
  document.getElementById('cnt-active-mem').textContent = c.active_memories ?? 0;
  document.getElementById('cnt-alerts').textContent = c.injection_alerts ?? 0;
}}

function renderAttachmentBlock(d, allowPreview) {{
  if (!d.attachment_path) return '';
  const mime = d.attachment_mime || 'application/octet-stream';
  const canPreview = allowPreview && (mime.startsWith('image/') || mime.startsWith('video/'));
  return `
    <div class="att-box">
      <div class="att-row">
        <div>
          <strong>Attachment: ${{esc(baseName(d.attachment_path))}}</strong>
          <span class="meta">(${{esc(mime)}} &middot; ${{esc(formatBytes(d.attachment_bytes))}})</span>
          <div class="meta"><code>${{esc(d.attachment_path)}}</code></div>
        </div>
        ${{canPreview ? `<button type="button" onclick="previewAttachment(${{d.id}}, '${{esc(mime)}}')">Preview</button>` : ''}}
      </div>
      ${{canPreview ? `<div class="att-preview" id="att-preview-${{d.id}}"></div>` : ''}}
    </div>
  `;
}}

function renderDrafts(drafts) {{
  const el = document.getElementById('tab-drafts');
  const pending = drafts.filter(d => d.status === 'pending');
  const history = drafts.filter(d => d.status !== 'pending').slice(0, 15);
  let html = '';
  if (!pending.length) {{
    html += '<div class="empty">No pending outbound drafts. Drafts created by Antigravity, Claude, Gemini, or the 24/7 watcher will appear here for your approval.</div>';
  }} else {{
    html += pending.map(d => `
      <div class="card" id="draft-${{d.id}}" data-attachment="${{esc(d.attachment_path || '')}}">
        <div class="card-head">
          <div>
            <strong>Draft #${{d.id}} &rarr; ${{esc(d.recipient_name || d.recipient_handle)}}</strong>
            <span class="meta">(${{esc(d.recipient_handle)}} &middot; ${{esc(d.service)}})</span>
          </div>
          <span class="pill warn">source: ${{esc(d.source)}}</span>
        </div>
        ${{d.reason ? `<div class="meta">Reason: ${{esc(d.reason)}}</div>` : ''}}
        ${{renderAttachmentBlock(d, true)}}
        <textarea id="draft-body-${{d.id}}" rows="3" placeholder="${{d.attachment_path ? 'Optional caption...' : 'Message text...'}}">${{esc(d.body)}}</textarea>
        <div class="actions">
          <button class="approve" onclick="approveDraft(${{d.id}})">Approve &amp; Send Now</button>
          <button onclick="saveDraftEdit(${{d.id}})">Save Edit</button>
          <button class="danger" onclick="rejectDraft(${{d.id}})">Discard</button>
          <span class="meta">Created: ${{esc(d.created_at)}}</span>
        </div>
      </div>
    `).join('');
  }}
  if (history.length) {{
    html += '<h3 style="margin-top:26px;color:var(--muted);font-size:13px;text-transform:uppercase;">Recent Sent / Discarded</h3>';
    html += history.map(d => `
      <div class="card">
        <div class="card-head">
          <div><strong>Draft #${{d.id}} &rarr; ${{esc(d.recipient_name || d.recipient_handle)}}</strong></div>
          <span class="pill ${{d.status === 'approved_sent' ? 'ok' : d.status === 'failed' ? 'danger' : ''}}">${{esc(d.status)}} ${{d.approval_method ? '(' + esc(d.approval_method) + ')' : ''}}</span>
        </div>
        ${{renderAttachmentBlock(d, false)}}
        <div>${{d.body ? esc(d.body) : '<span class="meta">(no text &mdash; attachment only)</span>'}}</div>
        ${{d.error ? `<div class="meta" style="color:#fca5a5">Error: ${{esc(d.error)}}</div>` : ''}}
      </div>
    `).join('');
  }}
  el.innerHTML = html;
}}

function renderStaged(items) {{
  const el = document.getElementById('tab-staged');
  if (!items.length) {{
    el.innerHTML = '<div class="empty">No staged calendar events, reminders, or notes yet.</div>';
    return;
  }}
  el.innerHTML = items.map(s => `
    <div class="card" id="staged-${{s.id}}">
      <div class="card-head">
        <div>
          <strong>#${{s.id}} [${{esc(s.kind)}}] ${{esc(s.title)}}</strong>
          <div class="meta">From: ${{esc(s.contact_name || s.contact_handle || 'Direct')}} &middot; When: ${{esc(s.start_iso || s.due_iso || 'TBD')}} &middot; Trust: <code>${{esc(s.trust_level)}}</code></div>
        </div>
        <span class="pill ${{s.status === 'synced' ? 'ok' : s.status === 'proposed' ? 'warn' : ''}}">${{esc(s.status)}}</span>
      </div>
      ${{s.description ? `<p style="margin:6px 0">${{esc(s.description)}}</p>` : ''}}
      ${{s.status === 'proposed' ? `
      <div class="actions">
        <button class="approve" onclick="syncStaged(${{s.id}}, 'apple_calendar')">Push to Apple Calendar</button>
        <button class="approve" onclick="syncStaged(${{s.id}}, 'apple_reminders')">Push to Apple Reminders</button>
        <button onclick="syncStaged(${{s.id}}, 'apple_notes')">Save to Apple Notes</button>
        ${{s.google_calendar_url ? `<a class="link-btn" target="_blank" rel="noopener" href="${{esc(s.google_calendar_url)}}">Open in Google Calendar &nearr;</a>` : ''}}
        <button class="danger" onclick="dismissStaged(${{s.id}})">Dismiss</button>
      </div>` : ''}}
    </div>
  `).join('');
}}

function renderMemories(memories) {{
  const el = document.getElementById('tab-memories');
  let html = `
    <div class="card">
      <strong>Add Verified Owner Memory (Direct from You)</strong>
      <div style="display:grid;grid-template-columns:1fr 1fr 140px;gap:8px;margin-top:6px;">
        <input id="mem-contact" type="text" placeholder="Contact name or handle (optional)" />
        <input id="mem-title" type="text" placeholder="Short title (optional)" />
        <select id="mem-cat">
          <option value="fact">fact</option>
          <option value="preference">preference</option>
          <option value="commitment">commitment</option>
          <option value="logistics">logistics</option>
          <option value="relationship">relationship</option>
          <option value="project">project</option>
        </select>
      </div>
      <textarea id="mem-content" rows="2" placeholder="Information you want Antigravity, Claude, and Gemini to retain..."></textarea>
      <button class="primary" onclick="addDirectMemory()">Save Verified Memory</button>
    </div>
  `;
  if (!memories.length) {{
    html += '<div class="empty">No memories stored yet.</div>';
  }} else {{
    html += memories.map(m => `
      <div class="card">
        <div class="card-head">
          <div>
            <strong>#${{m.id}} [${{esc(m.category)}}] ${{esc(m.title || m.contact_name || 'Context')}}</strong>
            <div class="meta">Contact: ${{esc(m.contact_name || m.contact_handle || 'General')}} &middot; Trust: <code>${{esc(m.trust_level)}}</code> &middot; Provenance: <code>${{esc(m.provenance)}}</code></div>
          </div>
          <span class="pill ${{m.status === 'active' ? 'ok' : m.status === 'proposed' ? 'warn' : ''}}">${{esc(m.status)}}</span>
        </div>
        <div>${{esc(m.content)}}</div>
        <div class="actions">
          ${{m.status === 'proposed' ? `<button class="approve" onclick="reviewMemory(${{m.id}}, 'approve')">Approve &amp; Promote</button>` : ''}}
          ${{m.status !== 'archived' ? `<button class="danger" onclick="reviewMemory(${{m.id}}, 'archive')">Archive</button>` : ''}}
        </div>
      </div>
    `).join('');
  }}
  el.innerHTML = html;
}}

function renderTriage(events) {{
  const el = document.getElementById('tab-triage');
  if (!events.length) {{
    el.innerHTML = '<div class="empty">No messages triaged yet by the 24/7 watcher.</div>';
    return;
  }}
  el.innerHTML = events.map(ev => `
    <div class="card">
      <div class="card-head">
        <div>
          <strong>${{esc(ev.sender_name || ev.sender_handle)}}</strong>
          <span class="meta">&middot; ${{esc(ev.received_at)}} &middot; backend: <code>${{esc(ev.llm_backend)}}</code></span>
        </div>
        <div style="display:flex;gap:6px;flex-wrap:wrap">
          ${{ev.injection_score >= 35 ? `<span class="pill danger">INJECTION ALERT (${{ev.injection_score}})</span>` : ''}}
          ${{ev.redacted_otp ? `<span class="pill ok">OTP REDACTED</span>` : ''}}
          ${{ev.needs_reply ? `<span class="pill warn">Needs Reply</span>` : ''}}
          <span class="pill">${{esc(ev.urgency)}}</span>
        </div>
      </div>
      <div>${{esc(ev.summary)}}</div>
      ${{ev.injection_flags?.length ? `<div class="meta" style="color:#fca5a5;margin-top:4px">Flags: ${{esc(ev.injection_flags.join(', '))}}</div>` : ''}}
    </div>
  `).join('');
}}

function renderAudit(logs) {{
  const el = document.getElementById('tab-audit');
  if (!logs.length) {{
    el.innerHTML = '<div class="empty">Audit log is empty.</div>';
    return;
  }}
  el.innerHTML = logs.map(l => `
    <div class="card">
      <div class="card-head">
        <div><strong>${{esc(l.event_type)}}</strong> <span class="meta">by ${{esc(l.actor)}} &middot; ${{esc(l.created_at)}}</span></div>
        <span class="pill ${{l.severity === 'warning' ? 'warn' : l.severity === 'error' || l.severity === 'critical' ? 'danger' : ''}}">${{esc(l.severity)}}</span>
      </div>
      <div>${{esc(l.summary)}}</div>
    </div>
  `).join('');
}}

async function saveDraftEdit(id) {{
  const body = document.getElementById('draft-body-' + id).value;
  try {{
    await api('/ui/api/drafts/' + id + '/edit', {{ method: 'POST', body: {{ body }} }});
    toast('Draft #' + id + ' updated.');
    refreshAll();
  }} catch (e) {{ toast(e.message, true); }}
}}

async function approveDraft(id) {{
  const body = document.getElementById('draft-body-' + id).value;
  const card = document.getElementById('draft-' + id);
  const att = card ? (card.getAttribute('data-attachment') || '') : '';
  const summaryParts = [];
  if (att) summaryParts.push('Attachment: ' + baseName(att));
  summaryParts.push(body ? body : '(no text — attachment only)');
  if (!confirm('Send this iMessage right now?\\n\\n' + summaryParts.join('\\n\\n'))) return;
  try {{
    await api('/ui/api/drafts/' + id + '/edit', {{ method: 'POST', body: {{ body }} }});
    await api('/ui/api/drafts/' + id + '/approve', {{ method: 'POST' }});
    toast('Draft #' + id + ' approved and sent!');
    refreshAll();
  }} catch (e) {{ toast('Send failed: ' + e.message, true); }}
}}

async function rejectDraft(id) {{
  try {{
    await api('/ui/api/drafts/' + id + '/reject', {{ method: 'POST' }});
    toast('Draft #' + id + ' discarded.');
    refreshAll();
  }} catch (e) {{ toast(e.message, true); }}
}}

async function syncStaged(id, destination) {{
  try {{
    const res = await api('/ui/api/staged/' + id + '/sync', {{ method: 'POST', body: {{ destination }} }});
    toast('Synced item #' + id + ' -> ' + destination);
    refreshAll();
  }} catch (e) {{ toast('Sync failed: ' + e.message, true); }}
}}

async function dismissStaged(id) {{
  try {{
    await api('/ui/api/staged/' + id + '/dismiss', {{ method: 'POST' }});
    toast('Dismissed item #' + id);
    refreshAll();
  }} catch (e) {{ toast(e.message, true); }}
}}

async function reviewMemory(id, action) {{
  try {{
    await api('/ui/api/memories/' + id + '/review', {{ method: 'POST', body: {{ action }} }});
    toast('Memory #' + id + ' -> ' + action);
    refreshAll();
  }} catch (e) {{ toast(e.message, true); }}
}}

async function addDirectMemory() {{
  const content = document.getElementById('mem-content').value.trim();
  if (!content) return toast('Enter memory text first.', true);
  try {{
    await api('/ui/api/memories/add', {{
      method: 'POST',
      body: {{
        contact_handle: document.getElementById('mem-contact').value.trim(),
        title: document.getElementById('mem-title').value.trim(),
        category: document.getElementById('mem-cat').value,
        content,
      }},
    }});
    document.getElementById('mem-content').value = '';
    toast('Saved verified memory and synced Markdown vault.');
    refreshAll();
  }} catch (e) {{ toast(e.message, true); }}
}}

async function runTriageNow() {{
  try {{
    const res = await api('/ui/api/triage-now', {{ method: 'POST' }});
    toast(res.ok ? `Triage complete: processed ${{res.processed}} new message(s).` : (res.error || 'Unable to triage'), !res.ok);
    refreshAll();
  }} catch (e) {{ toast(e.message, true); }}
}}

async function syncVault() {{
  try {{
    const res = await api('/ui/api/vault-sync', {{ method: 'POST' }});
    toast(`Synced ${{res.files_written}} Markdown file(s) to vault/.`);
  }} catch (e) {{ toast(e.message, true); }}
}}

function renderVoice(v) {{
  const el = document.getElementById('tab-voice');
  const p = v && v.profile;
  const headerCard = `
    <div class="card">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:10px;">
        <div>
          <strong>Personal Voice Twin</strong>
          <div class="meta">Learns your exact texting tone from sent iMessages + social media (${{esc(v.social_dir || '~/.imessage-hub/social')}})</div>
        </div>
        <button class="primary" onclick="rebuildVoice()">Scan iMessages & Rebuild Voice</button>
      </div>
      <div style="margin-top:10px;">
        <div class="meta" style="margin-bottom:6px;">Paste social media posts / captions / tweets (one per line) to blend into your voice:</div>
        <div style="display:flex;gap:8px;margin-bottom:8px;">
          <input id="voice-source" type="text" value="social" placeholder="Source (instagram, x, threads)" style="width:180px;margin:0;" />
        </div>
        <textarea id="voice-text" rows="3" placeholder="Paste your posts or messages here..."></textarea>
        <div style="margin-top:8px;"><button onclick="ingestVoiceSocial()">Add Social Samples & Rebuild</button></div>
      </div>
    </div>`;
  if (!p) {{
    const vp = document.getElementById('flow-voice-pill');
    if (vp) vp.textContent = 'MCP · Voice Pending';
    el.innerHTML = headerCard + `<div class="card"><div class="meta">${{esc(v.message || 'Voice profile not built yet. Click "Scan iMessages & Rebuild Voice" after granting Full Disk Access, or paste social media posts above.')}}</div></div>`;
    return;
  }}
  const vp = document.getElementById('flow-voice-pill');
  if (vp) vp.textContent = `Voice Twin · ${{p.total_samples}} msgs`;
  const guideHtml = `<pre style="white-space:pre-wrap;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;background:var(--panel-2);padding:14px;border-radius:8px;border:1px solid var(--border);overflow-x:auto;">${{esc(v.voice_guide || '')}}</pre>`;
  el.innerHTML = headerCard + `<div class="card">${{guideHtml}}</div>`;
}}

async function rebuildVoice() {{
  try {{
    const res = await api('/ui/api/voice/rebuild', {{ method: 'POST' }});
    if (res.ok) {{
      toast(`Voice profile rebuilt from ${{res.total_samples}} samples!`);
    }} else {{
      toast(res.error || 'Could not rebuild voice profile', true);
    }}
    refreshAll();
  }} catch (e) {{ toast(e.message, true); }}
}}

async function ingestVoiceSocial() {{
  const text = (document.getElementById('voice-text')?.value || '').trim();
  const source_name = (document.getElementById('voice-source')?.value || 'social').trim();
  if (!text) return toast('Paste some posts/messages first.', true);
  try {{
    const res = await api('/ui/api/voice/ingest', {{ method: 'POST', body: {{ text, source_name }} }});
    if (res.ok) {{
      document.getElementById('voice-text').value = '';
      toast(`Added social samples! Total: ${{res.total_samples}} samples.`);
    }} else {{
      toast(res.error || 'Failed to ingest social text', true);
    }}
    refreshAll();
  }} catch (e) {{ toast(e.message, true); }}
}}

refreshAll();
setInterval(refreshAll, 15000);
</script>
</body>
</html>
"""
