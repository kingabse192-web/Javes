"""Optional HUD / web UI (Stage 13).

A dependency-free web dashboard served on localhost with the standard library.
Dark "reactor" theme: near-black base with an amber glow, live status core,
a console to talk to Javes, and telemetry panels for tools and activity.

Usage:
    python hud.py            -> http://127.0.0.1:8765
"""

from __future__ import annotations

import argparse
import html
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from core.config import load_config
from core.platform_detect import detect
from security.approval import (
    ApprovalDecision,
    ApprovalManager,
    ApprovalRequest,
    coerce_decision,
)
from security.redaction import safe_json

HOST = "127.0.0.1"
PORT = 8765

_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Javes</title>
<style>
  :root {{
    --bg:#050403; --panel:#0d0a07; --panel-2:#110d08; --line:#241910; --line-2:#332415;
    --txt:#f2e9db; --muted:#a68d6f; --dim:#6f5c46;
    --amber:#ff9d3c; --amber-2:#ffbd6b; --glow:rgba(255,150,50,.45);
    --ok:#8fe0a0; --warn:#ffc46b; --bad:#ff6a52;
    --sans:"Segoe UI",system-ui,-apple-system,Roboto,Helvetica,Arial,sans-serif;
    --mono:ui-monospace,"Cascadia Code","JetBrains Mono",Menlo,Consolas,monospace;
    --r:14px;
  }}
  * {{ box-sizing:border-box; }}
  html,body {{ height:100%; }}
  body {{
    margin:0; color:var(--txt); font:15px/1.55 var(--sans);
    background:
      radial-gradient(1100px 620px at 50% -12%, rgba(255,130,30,.16), transparent 62%),
      radial-gradient(700px 500px at 82% 8%, rgba(255,90,0,.06), transparent 60%),
      var(--bg);
  }}
  body::after {{
    content:""; position:fixed; inset:0; pointer-events:none; z-index:9;
    background:repeating-linear-gradient(to bottom, rgba(255,255,255,.016) 0 1px, transparent 1px 3px);
  }}
  a {{ color:var(--amber); }}
  /* ---- top bar ---- */
  header.top {{
    display:flex; align-items:center; justify-content:space-between; gap:16px;
    padding:14px 24px; border-bottom:1px solid var(--line);
    background:linear-gradient(180deg, rgba(255,140,40,.05), transparent);
    position:sticky; top:0; z-index:5; backdrop-filter:blur(6px);
  }}
  .brand {{ display:flex; align-items:center; gap:12px; }}
  .sigil {{ width:11px; height:11px; border-radius:50%; background:var(--amber);
    box-shadow:0 0 14px 3px var(--glow); animation:blink 3.2s ease-in-out infinite; }}
  .brand h1 {{ margin:0; font:600 16px/1 var(--sans); letter-spacing:.42em; text-transform:uppercase; }}
  .top .meta {{ display:flex; align-items:center; gap:14px; font:12px/1 var(--mono); color:var(--muted); }}
  .top .meta .sep {{ width:1px; height:14px; background:var(--line-2); }}
  .top .meta .live {{ color:var(--amber-2); }}
  .top .estop {{ padding:7px 12px; border:1px solid #7a2418; border-radius:8px;
    cursor:pointer; background:#2a0d08; color:#ff8b72; font:700 11px/1 var(--sans);
    letter-spacing:.1em; }}
  .top .estop:hover {{ background:#48150c; }}
  #estop-state.active {{ color:var(--bad); font-weight:700; }}
  .reset {{ margin:0 24px 8px; padding:12px 16px; border:1px solid #7a2418;
    border-radius:10px; background:#1c0a07; display:flex; gap:10px; align-items:center;
    font:12px/1.5 var(--mono); color:#ffc4b5; }}
  .reset input {{ flex:0 0 240px; padding:8px 10px; background:#0a0504;
    border:1px solid #7a2418; border-radius:6px; color:var(--txt); }}
  .reset button {{ padding:8px 14px; border:none; border-radius:6px; cursor:pointer;
    background:#7a2418; color:#fff; font:700 12px/1 var(--sans); }}
  /* ---- layout ---- */
  .layout {{ max-width:1480px; margin:0 auto; padding:20px 24px 40px;
    display:grid; grid-template-columns:320px minmax(0,1fr); gap:18px; }}
  .rail {{ display:flex; flex-direction:column; gap:18px; }}
  .stage {{ display:flex; flex-direction:column; gap:18px; min-width:0; }}
  /* ---- reactor ---- */
  .reactor {{ display:flex; flex-direction:column; align-items:center; gap:16px;
    padding:26px 18px 20px; background:var(--panel); border:1px solid var(--line); border-radius:var(--r); }}
  .orb {{ position:relative; width:172px; height:172px; border-radius:50%;
    background:radial-gradient(circle at 50% 42%,
      #fff4de 0%, #ffd79a 13%, #ff9d3c 30%, #c26a22 52%, #5a2f10 72%, #130b05 100%);
    box-shadow:0 0 60px 12px rgba(255,140,40,.30), 0 0 130px 34px rgba(255,110,20,.12),
      inset 0 -14px 40px rgba(255,90,0,.45), inset 0 12px 30px rgba(255,225,170,.32);
    animation:breathe 5.2s ease-in-out infinite; }}
  .orb::before, .orb::after {{ content:""; position:absolute; border-radius:50%; }}
  .orb::before {{ inset:-16px; border:1px solid rgba(255,165,80,.30);
    border-top-color:rgba(255,190,110,.85); border-left-color:rgba(255,190,110,.12);
    animation:spin 16s linear infinite; }}
  .orb::after {{ inset:-30px; border:1px dashed rgba(255,150,60,.20); animation:spin 34s linear infinite reverse; }}
  .reactor .label {{ text-align:center; }}
  .reactor .label b {{ display:block; font:600 13px/1.4 var(--mono); letter-spacing:.14em;
    text-transform:uppercase; color:var(--amber-2); }}
  .reactor .label span {{ font:12px/1.4 var(--mono); color:var(--dim); }}
  /* ---- cards ---- */
  .card {{ background:var(--panel); border:1px solid var(--line); border-radius:var(--r); padding:14px 16px; }}
  .card h2 {{ margin:0 0 12px; font:600 11px/1 var(--mono); letter-spacing:.24em;
    text-transform:uppercase; color:var(--amber); opacity:.9; }}
  .row {{ display:flex; justify-content:space-between; gap:10px; padding:6px 0;
    border-bottom:1px solid #170f08; font:12.5px/1.5 var(--mono); }}
  .row:last-child {{ border-bottom:none; }}
  .row span:first-child {{ color:var(--muted); }}
  .yes {{ color:var(--ok); }} .no {{ color:var(--bad); }}
  /* ---- console ---- */
  .console {{ display:flex; flex-direction:column; min-height:440px; border:1px solid var(--line);
    border-radius:var(--r); overflow:hidden; background:linear-gradient(180deg,#0e0a06,#090705); }}
  .console-head {{ display:flex; align-items:center; justify-content:space-between;
    padding:12px 16px; border-bottom:1px solid var(--line); background:rgba(255,150,50,.035); }}
  .console-head h2 {{ margin:0; font:600 11px/1 var(--mono); letter-spacing:.24em;
    text-transform:uppercase; color:var(--amber); }}
  .console-head .hint {{ font:11px/1 var(--mono); color:var(--dim); }}
  .transcript {{ flex:1; overflow:auto; padding:18px; display:flex; flex-direction:column; gap:12px; }}
  .msg {{ max-width:80%; padding:11px 14px; border-radius:13px; font-size:14.5px; line-height:1.55; }}
  .msg.bot {{ align-self:flex-start; background:#100c07; border:1px solid #2a1e12; border-left:2px solid var(--amber); }}
  .msg.user {{ align-self:flex-end; background:#1d1509; border:1px solid #3d2c17; color:#ffe9cf; }}
  .msg.pending {{ opacity:.6; }}
  .composer {{ display:flex; gap:10px; padding:12px; border-top:1px solid var(--line); background:#0a0705; }}
  .composer input {{ flex:1; padding:12px 14px; background:#080604; border:1px solid var(--line);
    border-radius:10px; color:var(--txt); font:inherit; }}
  .composer input::placeholder {{ color:var(--dim); }}
  .composer input:focus {{ outline:none; border-color:var(--amber); box-shadow:0 0 0 3px rgba(255,150,50,.16); }}
  .composer button {{ padding:0 22px; border:none; border-radius:10px; cursor:pointer;
    background:linear-gradient(180deg,#ffbe63,#ff8f2e); color:#231202; font:700 13px/1 var(--sans);
    letter-spacing:.06em; transition:filter .15s, transform .06s; }}
  .composer button:hover {{ filter:brightness(1.08); }}
  .composer button:active {{ transform:translateY(1px); }}
  /* ---- permission prompts ---- */
  .approvals {{ display:flex; flex-direction:column; gap:10px; padding:0 12px 12px; }}
  .approvals:empty {{ display:none; }}
  .approval {{ border:1px solid #5a3a12; border-left:3px solid var(--amber);
    background:linear-gradient(180deg,#1a1006,#120c06); border-radius:12px; padding:12px 14px; }}
  .approval .head {{ display:flex; align-items:center; gap:8px; font:600 12px/1.4 var(--mono);
    letter-spacing:.06em; color:#ffcf9a; text-transform:uppercase; }}
  .approval .risk {{ font:10px/1 var(--mono); padding:4px 7px; border-radius:999px;
    border:1px solid #6b4218; color:#ffb066; }}
  .approval .risk.dangerous {{ border-color:#8a2f1c; color:#ff8b72; }}
  .approval .why {{ margin:8px 0 0; font:12.5px/1.55 var(--mono); color:#d7c2a5; white-space:pre-wrap; }}
  .approval .args {{ margin:6px 0 0; font:11.5px/1.45 var(--mono); color:var(--dim);
    white-space:pre-wrap; overflow-wrap:anywhere; }}
  .approval .acts {{ display:flex; gap:8px; margin-top:11px; }}
  .approval .acts button {{ padding:8px 16px; border-radius:8px; border:1px solid #5a3a12;
    cursor:pointer; font:700 12px/1 var(--sans); background:#2a1a0b; color:#ffd9a8; }}
  .approval .acts button.ok {{ background:linear-gradient(180deg,#ffbe63,#ff8f2e); color:#231202; border:none; }}
  .approval .acts button:hover {{ filter:brightness(1.1); }}
  /* ---- tiles ---- */
  .tiles {{ display:grid; grid-template-columns:1fr 1fr; gap:18px; }}
  .tools {{ list-style:none; margin:0; padding:0; display:flex; flex-wrap:wrap; gap:6px;
    max-height:210px; overflow:auto; }}
  .tools li {{ font:11.5px/1 var(--mono); padding:6px 10px; border:1px solid #2a1e12;
    border-radius:999px; background:#100c07; color:#dcc7ab; }}
  .tools li .rk {{ color:var(--dim); }}
  .tools li.risky {{ border-color:#4a2a14; color:#ffcfa0; }}
  .audit {{ list-style:none; margin:0; padding:0; max-height:210px; overflow:auto; font:12px/1.7 var(--mono); }}
  .audit li {{ padding:5px 0; border-bottom:1px solid #170f08; color:#c3ae92; }}
  .audit li:last-child {{ border-bottom:none; }}
  .audit .t {{ color:var(--dim); }}
  .audit b {{ color:#ffd9a8; font-weight:600; }}
  .audit .denied {{ color:var(--bad); }}
  .empty {{ color:var(--dim); font:12px/1.6 var(--mono); }}
  @keyframes breathe {{ 0%,100% {{ transform:scale(1); filter:brightness(1); }}
    50% {{ transform:scale(1.035); filter:brightness(1.13); }} }}
  @keyframes spin {{ to {{ transform:rotate(360deg); }} }}
  @keyframes blink {{ 0%,100% {{ opacity:1; }} 50% {{ opacity:.45; }} }}
  @media (max-width:960px) {{
    .layout {{ grid-template-columns:1fr; }}
    .rail {{ order:2; }} .stage {{ order:1; }}
    .tiles {{ grid-template-columns:1fr; }}
  }}
  @media (prefers-reduced-motion:reduce) {{
    .orb, .orb::before, .orb::after, .sigil {{ animation:none !important; }}
  }}
</style></head><body data-csrf="{csrf}">
<header class="top">
  <div class="brand"><span class="sigil"></span><h1>Javes</h1></div>
  <div class="meta"><span id="clock">--:--:--</span><span class="sep"></span>
    <span class="live">local</span><span class="sep"></span><span>{model_state}</span>
    <span class="sep"></span><span id="estop-state">inactive</span>
    <button class="estop" onclick="emergencyStop()">EMERGENCY STOP</button></div>
</header>
<div class="reset" id="reset-panel" hidden>
  <span>Emergency Stop active. Authorised reset:</span>
  <input id="reset-phrase" placeholder='type "RESET EMERGENCY STOP"' autocomplete="off">
  <button onclick="emergencyReset()">Authenticate &amp; Reset</button>
</div>
<div class="layout">
  <aside class="rail">
    <section class="reactor">
      <div class="orb"></div>
      <div class="label"><b>{model_state}</b><span>GGUF brain &middot; offline-first</span></div>
    </section>
    <section class="card"><h2>Telemetry</h2>{stats}</section>
    <section class="card"><h2>System</h2>{caps}</section>
  </aside>
  <section class="stage">
    <section class="console">
      <div class="console-head"><h2>Console</h2><span class="hint">ask anything &middot; tools handled automatically</span></div>
      <div class="transcript" id="log">
        <div class="msg bot">Systems nominal. I'm Javes &mdash; ask me the time, the weather, to search the web, or to run a task.</div>
      </div>
      <div class="approvals" id="approvals"></div>
      <form class="composer" onsubmit="return send(event)">
        <input id="msg" placeholder="what time is it?" autocomplete="off" autofocus>
        <button type="submit">Send</button>
      </form>
    </section>
    <div class="tiles">
      <section class="card"><h2>Tools &middot; {tool_count}</h2><ul class="tools">{tools}</ul></section>
      <section class="card"><h2>Activity</h2><ul class="audit">{audit}</ul></section>
    </div>
  </section>
</div>
<script>
function tick() {{
  document.getElementById('clock').textContent = new Date().toLocaleTimeString();
}}
tick(); setInterval(tick, 1000);
function bubble(cls, text) {{
  const log = document.getElementById('log');
  const d = document.createElement('div');
  d.className = 'msg ' + cls;
  d.textContent = text;
  log.appendChild(d); log.scrollTop = log.scrollHeight;
  return d;
}}
async function send(e) {{
  if (e) e.preventDefault();
  const input = document.getElementById('msg');
  const m = input.value.trim();
  if (!m) return false;
  input.value = '';
  bubble('user', m);
  const pending = bubble('bot pending', 'thinking\\u2026');
  try {{
    const r = await fetch('/api/ask', {{method:'POST', headers:{{'Content-Type':'application/json'}},
      body: JSON.stringify({{message:m}})}});
    const j = await r.json();
    pending.classList.remove('pending');
    pending.textContent = j.reply;
  }} catch (err) {{
    pending.classList.remove('pending');
    pending.textContent = 'Connection error. Is the HUD still running?';
  }}
  return false;
}}
function renderApproval(a) {{
  if (document.getElementById('ap-' + a.id)) return;
  const box = document.getElementById('approvals');
  const card = document.createElement('div');
  card.className = 'approval'; card.id = 'ap-' + a.id;
  const head = document.createElement('div'); head.className = 'head';
  const label = document.createElement('span'); label.textContent = 'Permission required';
  const risk = document.createElement('span');
  risk.className = 'risk ' + (a.risk === 'dangerous' ? 'dangerous' : '');
  risk.textContent = a.risk;
  head.appendChild(label); head.appendChild(risk);
  const why = document.createElement('div'); why.className = 'why';
  why.textContent = a.tool + ' \\u2014 ' + a.reason;
  card.appendChild(head); card.appendChild(why);
  if (a.args) {{
    const args = document.createElement('div'); args.className = 'args';
    args.textContent = 'args: ' + a.args;
    card.appendChild(args);
  }}
  const acts = document.createElement('div'); acts.className = 'acts';
  const yes = document.createElement('button'); yes.className = 'ok'; yes.textContent = 'Approve';
  yes.onclick = function () {{ decideApproval(a.id, true); }};
  const no = document.createElement('button'); no.textContent = 'Deny';
  no.onclick = function () {{ decideApproval(a.id, false); }};
  acts.appendChild(yes); acts.appendChild(no); card.appendChild(acts);
  box.appendChild(card);
}}
async function decideApproval(id, ok) {{
  try {{
    await fetch('/api/approve', {{method:'POST', headers:{{'Content-Type':'application/json'}},
      body: JSON.stringify({{id:id, approved:ok, csrf: document.body.dataset.csrf}})}});
  }} catch (err) {{}}
  const el = document.getElementById('ap-' + id);
  if (el) el.remove();
}}
async function pollApprovals() {{
  try {{
    const r = await fetch('/api/pending');
    const j = await r.json();
    (j.pending || []).forEach(renderApproval);
  }} catch (err) {{}}
}}
setInterval(pollApprovals, 1200); pollApprovals();
async function emergencyStop() {{
  if (!confirm("Activate Emergency Stop? All tool execution will be blocked.")) return;
  try {{
    await fetch('/api/emergency/stop', {{method:'POST', headers:{{'Content-Type':'application/json'}},
      body: JSON.stringify({{csrf: document.body.dataset.csrf}})}});
  }} catch (err) {{}}
  document.getElementById('estop-state').textContent = 'ACTIVE';
  document.getElementById('estop-state').classList.add('active');
  document.getElementById('reset-panel').hidden = false;
}}
async function emergencyReset() {{
  const phrase = document.getElementById('reset-phrase').value;
  try {{
    const r = await fetch('/api/emergency/reset', {{method:'POST',
      headers:{{'Content-Type':'application/json'}},
      body: JSON.stringify({{csrf: document.body.dataset.csrf, confirmation: phrase}})}});
    const j = await r.json();
    if (j.reset) {{
      document.getElementById('reset-panel').hidden = true;
      document.getElementById('estop-state').textContent = 'inactive';
      document.getElementById('estop-state').classList.remove('active');
      document.getElementById('reset-phrase').value = '';
    }} else {{ alert(j.error || 'Reset denied: invalid credential or phrase'); }}
  }} catch (err) {{ alert('Connection error during reset'); }}
}}
async function pollStatus() {{
  try {{
    const r = await fetch('/api/status'); const j = await r.json();
    const active = !!(j.emergency && j.emergency.stopped);
    document.getElementById('estop-state').textContent = active ? 'ACTIVE' : 'inactive';
    document.getElementById('estop-state').classList.toggle('active', active);
    document.getElementById('reset-panel').hidden = !active;
  }} catch (err) {{}}
}}
setInterval(pollStatus, 2000); pollStatus();
</script>
</body></html>"""


def _state_label(loaded: bool) -> str:
    return "core online" if loaded else "offline brain"


def _caps_html() -> str:
    caps = detect()
    rows = [
        ("OS", caps.os_name),
        ("WSL", caps.is_wsl),
        ("Audio", caps.audio),
        ("Display", caps.display),
        ("OCR", caps.tesseract),
        ("FFmpeg", caps.ffmpeg),
        ("GPU", caps.gpu),
    ]
    out = []
    for name, val in rows:
        if isinstance(val, bool):
            cls = "yes" if val else "no"
            shown = "yes" if val else "no"
        else:
            cls, shown = "", val
        out.append(f'<div class="row"><span>{html.escape(name)}</span>'
                   f'<span class="{cls}">{html.escape(str(shown))}</span></div>')
    return "".join(out)


class ApprovalBroker:
    """Bridge permission prompts to the web HUD via the strict ApprovalManager.

    ``PermissionManager`` calls this from its approval worker thread. When the
    request already belongs to the shared manager, we register it for display
    and return ``None``; the manager performs the bounded wait and the browser
    resolves the exact request through :meth:`resolve` with the process-bound
    credential. Standalone construction (unit tests) still supports the simple
    blocking ``request() -> bool`` API.
    """

    def __init__(self, timeout: float = 120.0, manager: ApprovalManager | None = None):
        self.timeout = timeout
        self.manager = manager or ApprovalManager(timeout=timeout)
        self._creds = self.manager.register_approver("hud")

    def request(self, request) -> Any:
        if isinstance(request, ApprovalRequest):
            # A manager-owned item is always deferred, even if it was resolved
            # between dispatch and display; the manager owns the wait.
            return None
        item = self.manager.create(
            tool=getattr(request, "tool", "unknown"),
            risk=getattr(getattr(request, "risk", None), "value", "unknown"),
            reason=getattr(request, "reason", ""),
            args=getattr(request, "args", {}) or {},
        )
        decision = self.manager.request(item, None)
        return decision is ApprovalDecision.APPROVE

    def pending(self) -> list[dict]:
        return self.manager.pending()

    def resolve(self, token: str, decision: Any) -> bool:
        resolved = coerce_decision(decision)
        if resolved is None:
            return False
        return self.manager.resolve(str(token), resolved, self._creds.secret,
                                    reason="HUD approval")


def build_handler(app, approvals: ApprovalBroker | None = None, csrf: str = ""):
    ask_lock = threading.Lock()  # one Javes turn at a time (brain is not re-entrant)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return

        def _send(self, code, body, ctype="text/html; charset=utf-8"):
            data = body.encode() if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            path = urlparse(self.path).path
            if path == "/":
                audit = app.audit.recent(20)
                audit_html = "".join(
                    f'<li><span class="t">{html.escape(a["ts"][11:19])}</span> '
                    f'<b>{html.escape(a["tool"])}</b> '
                    f'<span class="{"denied" if not a["ok"] else ""}">'
                    f'{html.escape(a["decision"])}</span></li>'
                    for a in audit
                ) or '<li class="empty">no actions yet</li>'
                specs = app.router.specs()
                tools_html = "".join(
                    f'<li class="{"risky" if t["risk"] in ("medium", "dangerous") else ""}">'
                    f'{html.escape(t["name"])} <span class="rk">{html.escape(t["risk"])}</span></li>'
                    for t in specs
                ) or '<li class="empty">none</li>'
                stats = (
                    f'<div class="row"><span>Model</span><span class="{"yes" if app.brain.loaded else "no"}">'
                    f'{"loaded" if app.brain.loaded else "offline"}</span></div>'
                    f'<div class="row"><span>Tools</span><span>{len(app.router.tools)}</span></div>'
                    f'<div class="row"><span>Memories</span><span>{app.memory.long.count()}</span></div>'
                )
                page = _PAGE.format(
                    caps=_caps_html(), stats=stats, tools=tools_html, audit=audit_html,
                    model_state=_state_label(app.brain.loaded), tool_count=len(specs),
                    csrf=csrf,
                )
                self._send(200, page)
            elif path == "/api/status":
                self._send(200, json.dumps({
                    "model_loaded": app.brain.loaded,
                    "tools": len(app.router.tools),
                    "memories": app.memory.long.count(),
                    "pending_approvals": len(approvals.pending()) if approvals else 0,
                    "emergency": app.emergency.status(),
                    "audit_integrity": app.audit.verify_chain()["ok"],
                }), "application/json")
            elif path == "/api/pending":
                pending = approvals.pending() if approvals else []
                self._send(200, json.dumps({"pending": pending}), "application/json")
            else:
                self._send(404, "not found")

        def do_POST(self):
            path = urlparse(self.path).path
            length = int(self.headers.get("Content-Length", 0))
            try:
                payload = json.loads(self.rfile.read(length) or b"{}")
            except (json.JSONDecodeError, UnicodeDecodeError):
                payload = {}

            if path == "/api/ask":
                message = str(payload.get("message", "")).strip()
                try:
                    if not message:
                        reply = "Say something and I'll help."
                    else:
                        with ask_lock:
                            reply = app.handle(message)
                except Exception as exc:  # keep the HUD alive on tool/brain errors
                    reply = f"Something went wrong: {type(exc).__name__}: {exc}"
                self._send(200, json.dumps({"reply": reply}), "application/json")
                return

            if path == "/api/approve":
                if approvals is None:
                    self._send(404, json.dumps({"error": "approvals disabled"}),
                               "application/json")
                    return
                if str(payload.get("csrf", "")) != csrf or not csrf:
                    self._send(403, json.dumps({"error": "invalid CSRF token"}),
                               "application/json")
                    return
                token = str(payload.get("id", ""))
                # Pass the raw decision: the ApprovalManager rejects anything
                # that is not an explicit approve/deny (no bool() coercion).
                ok = approvals.resolve(token, payload.get("approved"))
                self._send(200 if ok else 404,
                           json.dumps({"resolved": ok}), "application/json")
                return

            if path in ("/api/emergency/stop", "/api/emergency/reset"):
                if str(payload.get("csrf", "")) != csrf or not csrf:
                    self._send(403, json.dumps({"error": "invalid CSRF token"}),
                               "application/json")
                    return
                if path.endswith("/stop"):
                    record = app.emergency.activate("HUD operator", actor="local operator")
                    self._send(200, json.dumps({"stopped": True, "id": record.id}),
                               "application/json")
                else:
                    ok = app.emergency.reset(
                        app.emergency.reset_token(),
                        confirmation=str(payload.get("confirmation", "")),
                        reason="HUD operator",
                        actor="local operator",
                    )
                    self._send(200 if ok else 403,
                               json.dumps({"reset": ok,
                                           "error": None if ok else "invalid credential or phrase"}),
                               "application/json")
                return

            self._send(404, "not found")

    return Handler


def serve(app, host: str = HOST, port: int = PORT,
          approvals: ApprovalBroker | None = None, csrf: str = ""):
    handler = build_handler(app, approvals, csrf)
    httpd = ThreadingHTTPServer((host, port), handler)
    print(f"Javes HUD running at http://{host}:{port}  (Ctrl+C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nHUD stopped.")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    from main import build_app

    parser = argparse.ArgumentParser(description="Javes web HUD")
    parser.add_argument("--host", default=HOST)
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--approval-timeout", type=float, default=120.0,
                        help="seconds to wait for a web approval before denying")
    args = parser.parse_args()

    cfg = load_config(ROOT / "config.json")
    broker = ApprovalBroker(timeout=args.approval_timeout)
    # Share one strict ApprovalManager between the permission engine and HUD.
    app = build_app(cfg, approver=broker.request, approvals=broker.manager)
    serve(app, args.host, args.port, broker, app.hud_csrf)
