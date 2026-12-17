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
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from core.approot import data_root

# Writable state: the project folder from source, the folder holding
# Javes.exe when frozen (config, logs and models must survive a restart).
ROOT = data_root()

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
<meta name="color-scheme" content="dark">
<meta name="theme-color" content="#060504">
<title>Javes</title>
<style>
  :root {{
    --bg:#060504;
    --glass:linear-gradient(160deg, rgba(255,255,255,.055), rgba(255,255,255,.018) 45%, rgba(255,157,60,.030));
    --line:rgba(255,255,255,.10); --line-2:rgba(255,255,255,.16);
    --txt:#f4ece1; --muted:#b39a7d; --dim:#8a7460;
    --amber:#ff9d3c; --amber-2:#ffbd6b; --glow:rgba(255,150,50,.45);
    --ok:#8fe0a0; --warn:#ffc46b; --bad:#ff6a52;
    --sans:Inter,"Plus Jakarta Sans",Geist,-apple-system,"Segoe UI",system-ui,Roboto,Helvetica,Arial,sans-serif;
    --mono:ui-monospace,"Cascadia Code","JetBrains Mono",Menlo,Consolas,monospace;
    --r:16px;
    --ease:cubic-bezier(.2,.8,.25,1);
    --spring:cubic-bezier(.34,1.32,.5,1);
    --shadow-1:inset 0 1px 0 rgba(255,255,255,.07), 0 1px 2px rgba(0,0,0,.45),
      0 12px 28px -12px rgba(0,0,0,.60), 0 36px 72px -36px rgba(0,0,0,.65);
    --shadow-2:inset 0 1px 0 rgba(255,255,255,.06), 0 1px 2px rgba(0,0,0,.40),
      0 6px 18px -8px rgba(0,0,0,.55);
  }}
  * {{ box-sizing:border-box; }}
  html,body {{ height:100%; }}
  body {{
    margin:0; color:var(--txt); font:15px/1.55 var(--sans);
    -webkit-font-smoothing:antialiased; text-rendering:optimizeLegibility;
    background:
      radial-gradient(900px 520px at 10% -6%, rgba(255,157,60,.13), transparent 60%),
      radial-gradient(1100px 620px at 50% -12%, rgba(255,130,30,.16), transparent 62%),
      radial-gradient(720px 520px at 88% 10%, rgba(255,90,0,.08), transparent 60%),
      radial-gradient(760px 640px at 82% 95%, rgba(255,190,90,.055), transparent 65%),
      radial-gradient(640px 520px at 6% 88%, rgba(255,120,40,.05), transparent 62%),
      var(--bg);
  }}
  body::after {{
    content:""; position:fixed; inset:0; pointer-events:none; z-index:9;
    background:repeating-linear-gradient(to bottom, rgba(255,255,255,.016) 0 1px, transparent 1px 3px);
  }}
  a {{ color:var(--amber); }}
  button {{ font-family:inherit; }}
  :focus-visible {{ outline:2px solid rgba(255,189,107,.75); outline-offset:2px; }}
  * {{ scrollbar-width:thin; scrollbar-color:rgba(255,255,255,.18) transparent; }}
  ::-webkit-scrollbar {{ width:8px; height:8px; }}
  ::-webkit-scrollbar-track {{ background:transparent; }}
  ::-webkit-scrollbar-thumb {{ background:rgba(255,255,255,.14); border-radius:99px; }}
  ::-webkit-scrollbar-thumb:hover {{ background:rgba(255,255,255,.26); }}
  /* ---- top bar (glass) ---- */
  header.top {{
    display:flex; align-items:center; justify-content:space-between; gap:16px;
    padding:13px 24px; position:sticky; top:0; z-index:5;
    background:linear-gradient(180deg, rgba(255,140,40,.07), rgba(255,255,255,.03));
    backdrop-filter:blur(16px) saturate(150%);
    -webkit-backdrop-filter:blur(16px) saturate(150%);
    border-bottom:1px solid var(--line);
    box-shadow:inset 0 1px 0 rgba(255,255,255,.07), 0 12px 32px -20px rgba(0,0,0,.85);
  }}
  .brand {{ display:flex; align-items:center; gap:12px; }}
  .sigil {{ width:11px; height:11px; border-radius:50%; background:var(--amber);
    box-shadow:0 0 14px 3px var(--glow); animation:blink 3.2s ease-in-out infinite; }}
  .brand h1 {{ margin:0; font:600 16px/1 var(--sans); letter-spacing:.3em; text-transform:uppercase; }}
  .top .meta {{ display:flex; align-items:center; gap:14px; flex-wrap:wrap;
    font:12px/1 var(--mono); color:var(--muted); }}
  .top .meta .sep {{ width:1px; height:14px; background:var(--line-2); }}
  .top .meta .live {{ color:var(--amber-2); }}
  .top .estop {{ position:relative; overflow:hidden; padding:8px 14px; border-radius:9px; cursor:pointer;
    border:1px solid rgba(255,106,82,.45);
    background:linear-gradient(180deg, rgba(255,106,82,.20), rgba(255,106,82,.07));
    color:#ff9c88; font:700 11px/1 var(--sans); letter-spacing:.1em;
    box-shadow:inset 0 1px 0 rgba(255,255,255,.10), 0 2px 10px -4px rgba(255,106,82,.4);
    transition:transform .18s var(--spring), box-shadow .25s var(--ease),
      background .25s var(--ease), border-color .25s var(--ease); }}
  .top .estop:hover {{ background:linear-gradient(180deg, rgba(255,106,82,.30), rgba(255,106,82,.12));
    box-shadow:inset 0 1px 0 rgba(255,255,255,.14), 0 0 22px -6px rgba(255,106,82,.7);
    transform:translateY(-1px); }}
  .top .estop:active {{ transform:scale(.98); }}
  #estop-state.active {{ color:var(--bad); font-weight:700; }}
  .reset {{ margin:14px 24px 0; padding:13px 16px; display:flex; gap:10px; align-items:center; flex-wrap:wrap;
    border:1px solid rgba(255,106,82,.40); border-radius:12px;
    background:linear-gradient(180deg, rgba(255,106,82,.12), rgba(255,106,82,.05));
    backdrop-filter:blur(16px) saturate(140%);
    -webkit-backdrop-filter:blur(16px) saturate(140%);
    box-shadow:var(--shadow-2); font:12px/1.5 var(--mono); color:#ffc4b5; }}
  .reset[hidden] {{ display:none; }}
  .reset input {{ flex:0 1 260px; padding:9px 11px; border-radius:8px; color:var(--txt); font:inherit;
    background:rgba(0,0,0,.38); border:1px solid rgba(255,255,255,.12);
    transition:border-color .2s var(--ease), box-shadow .25s var(--ease); }}
  .reset input:focus {{ outline:none; border-color:rgba(255,106,82,.7);
    box-shadow:0 0 0 3px rgba(255,106,82,.16), 0 0 18px -6px rgba(255,106,82,.6); }}
  .reset button {{ padding:9px 15px; border:none; border-radius:8px; cursor:pointer;
    position:relative; overflow:hidden;
    background:linear-gradient(180deg,#ff7a5e,#e04a2f); color:#fff;
    font:700 12px/1 var(--sans); letter-spacing:.04em;
    box-shadow:inset 0 1px 0 rgba(255,255,255,.28), 0 4px 14px -6px rgba(224,74,47,.7);
    transition:transform .18s var(--spring), box-shadow .25s var(--ease), filter .2s var(--ease); }}
  .reset button:hover {{ filter:brightness(1.07); transform:translateY(-1px);
    box-shadow:inset 0 1px 0 rgba(255,255,255,.30), 0 0 20px -6px rgba(255,122,94,.8); }}
  .reset button:active {{ transform:scale(.98); }}
  /* ---- layout ---- */
  .layout {{ max-width:1480px; margin:0 auto; padding:22px 24px 44px;
    display:grid; grid-template-columns:320px minmax(0,1fr); gap:18px; }}
  .rail {{ display:flex; flex-direction:column; gap:18px; }}
  .stage {{ display:flex; flex-direction:column; gap:18px; min-width:0; }}
  /* ---- reactor ---- */
  .reactor {{ display:flex; flex-direction:column; align-items:center; gap:16px;
    padding:26px 18px 22px; border-radius:var(--r);
    background:var(--glass);
    backdrop-filter:blur(16px) saturate(150%);
    -webkit-backdrop-filter:blur(16px) saturate(150%);
    border:1px solid var(--line); box-shadow:var(--shadow-1); }}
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
  /* ---- cards (glass) ---- */
  .card {{ padding:18px 20px; border-radius:var(--r);
    background:var(--glass);
    backdrop-filter:blur(16px) saturate(150%);
    -webkit-backdrop-filter:blur(16px) saturate(150%);
    border:1px solid var(--line); box-shadow:var(--shadow-1);
    transition:transform .35s var(--ease), box-shadow .35s var(--ease), border-color .35s var(--ease); }}
  .card:hover {{ transform:translateY(-2px); border-color:rgba(255,255,255,.16);
    box-shadow:var(--shadow-1), 0 0 0 1px rgba(255,157,60,.10), 0 0 34px -18px rgba(255,157,60,.55); }}
  .card h2 {{ margin:0 0 12px; font:600 11px/1 var(--mono); letter-spacing:.16em;
    text-transform:uppercase; color:var(--amber); }}
  .row {{ display:flex; justify-content:space-between; gap:10px; padding:7px 0;
    border-bottom:1px solid rgba(255,255,255,.06); font:12.5px/1.5 var(--mono); }}
  .row:last-child {{ border-bottom:none; }}
  .row span:first-child {{ color:var(--muted); }}
  .yes {{ color:var(--ok); }} .no {{ color:var(--bad); }}
  /* ---- console ---- */
  .console {{ display:flex; flex-direction:column; min-height:440px; border-radius:var(--r);
    overflow:hidden; background:var(--glass);
    backdrop-filter:blur(16px) saturate(150%);
    -webkit-backdrop-filter:blur(16px) saturate(150%);
    border:1px solid var(--line); box-shadow:var(--shadow-1); }}
  .console-head {{ display:flex; align-items:center; justify-content:space-between;
    padding:13px 17px; border-bottom:1px solid var(--line);
    background:linear-gradient(180deg, rgba(255,150,50,.06), rgba(255,255,255,.02));
    box-shadow:inset 0 1px 0 rgba(255,255,255,.05); }}
  .console-head h2 {{ margin:0; font:600 11px/1 var(--mono); letter-spacing:.16em;
    text-transform:uppercase; color:var(--amber); }}
  .console-head .hint {{ font:11px/1 var(--mono); color:var(--dim); }}
  .transcript {{ flex:1; overflow:auto; padding:20px; display:flex; flex-direction:column; gap:12px;
    background:linear-gradient(180deg, rgba(0,0,0,.22), rgba(0,0,0,.34)); }}
  .msg {{ max-width:80%; padding:11px 14px; border-radius:13px; font-size:14.5px; line-height:1.55;
    animation:msg-in .4s var(--ease) both; }}
  .msg.bot {{ align-self:flex-start; background:rgba(255,255,255,.05);
    border:1px solid rgba(255,255,255,.09); border-left:2px solid var(--amber);
    box-shadow:0 4px 14px -10px rgba(0,0,0,.7); }}
  .msg.user {{ align-self:flex-end; color:#ffeeda;
    background:linear-gradient(180deg, rgba(255,157,60,.22), rgba(255,157,60,.12));
    border:1px solid rgba(255,189,107,.30);
    box-shadow:0 4px 16px -10px rgba(255,140,40,.55); }}
  .msg.pending {{ opacity:.6; }}
  .composer {{ display:flex; gap:10px; padding:14px; border-top:1px solid var(--line);
    background:linear-gradient(180deg, rgba(255,255,255,.02), rgba(0,0,0,.22)); }}
  .composer input {{ flex:1; padding:13px 15px; border-radius:12px; color:var(--txt); font:inherit;
    background:rgba(0,0,0,.35); border:1px solid rgba(255,255,255,.12);
    box-shadow:inset 0 2px 8px -4px rgba(0,0,0,.6);
    transition:border-color .22s var(--ease), box-shadow .28s var(--ease), background .22s var(--ease); }}
  .composer input::placeholder {{ color:var(--dim); }}
  .composer input:hover {{ border-color:rgba(255,255,255,.20); }}
  .composer input:focus {{ outline:none; border-color:rgba(255,157,60,.65); background:rgba(0,0,0,.45);
    box-shadow:0 0 0 3px rgba(255,157,60,.15), 0 0 24px -8px rgba(255,157,60,.6),
      inset 0 2px 8px -4px rgba(0,0,0,.6); }}
  .composer button {{ position:relative; overflow:hidden; padding:0 24px; border:none; border-radius:12px;
    cursor:pointer; background:linear-gradient(180deg,#ffbe63,#ff8f2e); color:#231202;
    font:700 13px/1 var(--sans); letter-spacing:.05em;
    box-shadow:inset 0 1px 0 rgba(255,255,255,.45), 0 6px 18px -8px rgba(255,143,46,.75);
    transition:transform .18s var(--spring), box-shadow .28s var(--ease), filter .2s var(--ease); }}
  .composer button:hover {{ filter:brightness(1.06); transform:translateY(-1px);
    box-shadow:inset 0 1px 0 rgba(255,255,255,.50), 0 0 26px -6px rgba(255,170,60,.85),
      0 10px 24px -10px rgba(255,143,46,.70); }}
  .composer button:active {{ transform:scale(.98); }}
  .composer button::after, .approval .acts button.ok::after {{
    content:""; position:absolute; inset:0; pointer-events:none;
    background:linear-gradient(115deg, transparent 32%, rgba(255,255,255,.38) 50%, transparent 68%);
    transform:translateX(-130%); transition:transform .65s var(--ease); }}
  .composer button:hover::after, .approval .acts button.ok:hover::after {{ transform:translateX(130%); }}
  /* ---- permission prompts ---- */
  .approvals {{ display:flex; flex-direction:column; gap:10px; padding:0 12px 12px; }}
  .approvals:empty {{ display:none; }}
  .approval {{ border-radius:12px; padding:13px 15px;
    border:1px solid rgba(255,189,107,.30); border-left:3px solid var(--amber);
    background:linear-gradient(160deg, rgba(255,157,60,.14), rgba(255,255,255,.04) 55%, rgba(255,255,255,.02));
    backdrop-filter:blur(16px) saturate(150%);
    -webkit-backdrop-filter:blur(16px) saturate(150%);
    box-shadow:var(--shadow-2), 0 0 30px -18px rgba(255,157,60,.8);
    animation:rise .5s var(--ease) both; }}
  .approval .head {{ display:flex; align-items:center; gap:8px; font:600 12px/1.4 var(--mono);
    letter-spacing:.06em; color:#ffcf9a; text-transform:uppercase; }}
  .approval .risk {{ font:10px/1 var(--mono); padding:4px 7px; border-radius:999px;
    border:1px solid rgba(255,189,107,.40); color:#ffb066; background:rgba(255,157,60,.10); }}
  .approval .risk.dangerous {{ border-color:rgba(255,106,82,.55); color:#ff8b72; background:rgba(255,106,82,.12); }}
  .approval .why {{ margin:8px 0 0; font:12.5px/1.55 var(--mono); color:#d7c2a5; white-space:pre-wrap; }}
  .approval .args {{ margin:6px 0 0; font:11.5px/1.45 var(--mono); color:var(--dim);
    white-space:pre-wrap; overflow-wrap:anywhere; }}
  .approval .acts {{ display:flex; gap:8px; margin-top:11px; }}
  .approval .acts button {{ position:relative; overflow:hidden; padding:9px 17px; border-radius:9px;
    cursor:pointer; font:700 12px/1 var(--sans); letter-spacing:.03em;
    border:1px solid rgba(255,255,255,.16); background:rgba(255,255,255,.07); color:#efe3d3;
    box-shadow:inset 0 1px 0 rgba(255,255,255,.10);
    transition:transform .18s var(--spring), box-shadow .25s var(--ease),
      background .22s var(--ease), border-color .22s var(--ease); }}
  .approval .acts button:hover {{ background:rgba(255,255,255,.12); border-color:rgba(255,255,255,.28);
    box-shadow:inset 0 1px 0 rgba(255,255,255,.14), 0 6px 18px -8px rgba(0,0,0,.6);
    transform:translateY(-1px); }}
  .approval .acts button:active {{ transform:scale(.98); }}
  .approval .acts button.ok {{ background:linear-gradient(180deg,#ffbe63,#ff8f2e); color:#231202;
    border:none; box-shadow:inset 0 1px 0 rgba(255,255,255,.45), 0 6px 18px -8px rgba(255,143,46,.75); }}
  .approval .acts button.ok:hover {{ filter:brightness(1.06); transform:translateY(-1px);
    box-shadow:inset 0 1px 0 rgba(255,255,255,.50), 0 0 24px -6px rgba(255,170,60,.85); }}
  .approval .acts button.ok:active {{ transform:scale(.98); }}
  /* ---- tiles ---- */
  .tiles {{ display:grid; grid-template-columns:1fr 1fr; gap:18px; }}
  .tools {{ list-style:none; margin:0; padding:0; display:flex; flex-wrap:wrap; gap:6px;
    max-height:210px; overflow:auto; }}
  .tools li {{ font:11.5px/1 var(--mono); padding:6px 10px; border:1px solid rgba(255,255,255,.10);
    border-radius:999px; background:rgba(255,255,255,.05); color:#dcc7ab;
    transition:transform .2s var(--spring), border-color .2s var(--ease), background .2s var(--ease); }}
  .tools li:hover {{ transform:translateY(-1px); border-color:rgba(255,189,107,.45);
    background:rgba(255,157,60,.10); }}
  .tools li .rk {{ color:var(--dim); }}
  .tools li.risky {{ border-color:rgba(255,157,60,.35); color:#ffcfa0; }}
  .audit {{ list-style:none; margin:0; padding:0; max-height:210px; overflow:auto; font:12px/1.7 var(--mono); }}
  .audit li {{ padding:5px 6px; border-bottom:1px solid rgba(255,255,255,.05); color:#c3ae92;
    border-radius:6px; transition:background .18s var(--ease); }}
  .audit li:hover {{ background:rgba(255,255,255,.05); }}
  .audit li:last-child {{ border-bottom:none; }}
  .audit .t {{ color:var(--dim); }}
  .audit b {{ color:#ffd9a8; font-weight:600; }}
  .audit .denied {{ color:var(--bad); }}
  .empty {{ color:var(--dim); font:12px/1.6 var(--mono); }}
  /* ---- entrance motion ---- */
  .reveal {{ opacity:0; transform:translateY(16px); }}
  .reveal.in {{ animation:rise .7s var(--ease) forwards; }}
  @keyframes rise {{ from {{ opacity:0; transform:translateY(16px); }}
    to {{ opacity:1; transform:translateY(0); }} }}
  @keyframes msg-in {{ from {{ opacity:0; transform:translateY(8px) scale(.985); }}
    to {{ opacity:1; transform:none; }} }}
  @keyframes breathe {{ 0%,100% {{ transform:scale(1); filter:brightness(1); }}
    50% {{ transform:scale(1.035); filter:brightness(1.13); }} }}
  @keyframes spin {{ to {{ transform:rotate(360deg); }} }}
  @keyframes blink {{ 0%,100% {{ opacity:1; }} 50% {{ opacity:.45; }} }}
  @media (max-width:960px) {{
    .layout {{ grid-template-columns:1fr; }}
    .rail {{ order:2; }} .stage {{ order:1; }}
    .tiles {{ grid-template-columns:1fr; }}
  }}
  @media (max-width:640px) {{
    header.top {{ padding:12px 14px; gap:10px; }}
    .top .meta {{ gap:9px; font-size:11px; }}
    .brand h1 {{ letter-spacing:.22em; }}
    .layout {{ padding:16px 14px 32px; gap:14px; }}
    .card {{ padding:15px; }}
    .msg {{ max-width:92%; }}
    .reset {{ margin:12px 14px 0; }}
    .transcript {{ padding:14px; }}
  }}
  /* ---- extra animations ---- */
  body {{
    background-size: 140% 140%;
    animation: aurora 18s ease-in-out infinite alternate;
  }}
  @keyframes aurora {{
    0% {{ background-position: 0% 0%, 50% 0%, 100% 10%, 80% 100%, 0% 90%, 0 0; }}
    100% {{ background-position: 10% 20%, 45% 10%, 85% 0%, 70% 90%, 10% 80%, 0 0; }}
  }}
  .scanline {{
    position:absolute; left:0; right:0; top:-20%; height:120px; pointer-events:none;
    background:linear-gradient(180deg, transparent, rgba(255,157,60,.07), transparent);
    animation: scan 6s linear infinite;
  }}
  .console {{ position:relative; }}
  @keyframes scan {{ 0% {{ top:-20%; opacity:0; }} 10% {{ opacity:1; }} 90% {{ opacity:1; }} 100% {{ top:120%; opacity:0; }} }}
  .orb {{ transition: transform .4s var(--ease), box-shadow .4s var(--ease); }}
  .orb:hover {{ transform: scale(1.04); box-shadow:0 0 80px 18px rgba(255,140,40,.38), 0 0 160px 44px rgba(255,110,20,.18), inset 0 -14px 40px rgba(255,90,0,.45), inset 0 12px 30px rgba(255,225,170,.32); }}
  .orb .ring3 {{ position:absolute; inset:-46px; border-radius:50%; border:1px solid rgba(255,150,60,.10); animation: spin 50s linear infinite; }}
  .orb .core-dot {{ position:absolute; width:10px; height:10px; border-radius:50%; background:#fff2d8; top:50%; left:50%; transform:translate(-50%,-50%); box-shadow:0 0 18px 8px rgba(255,210,120,.8); animation: pulseDot 2.4s ease-in-out infinite; }}
  @keyframes pulseDot {{ 0%,100% {{ transform:translate(-50%,-50%) scale(1); opacity:.9; }} 50% {{ transform:translate(-50%,-50%) scale(1.6); opacity:1; }} }}
  .sigil {{ animation: blink 2.2s ease-in-out infinite, sigilGlow 3s ease-in-out infinite; }}
  @keyframes sigilGlow {{ 0%,100% {{ box-shadow:0 0 14px 3px var(--glow); }} 50% {{ box-shadow:0 0 24px 8px rgba(255,150,50,.65); }} }}
  .msg.bot {{ animation: msgInLeft .45s var(--ease) both; }}
  .msg.user {{ animation: msgInRight .45s var(--ease) both; }}
  @keyframes msgInLeft {{ from {{ opacity:0; transform:translateX(-10px) translateY(8px) scale(.98); }} to {{ opacity:1; transform:none; }} }}
  @keyframes msgInRight {{ from {{ opacity:0; transform:translateX(10px) translateY(8px) scale(.98); }} to {{ opacity:1; transform:none; }} }}
  .console-head {{ position:relative; overflow:hidden; }}
  .console-head::after {{
    content:""; position:absolute; top:0; bottom:0; width:120px; left:-120px;
    background:linear-gradient(90deg, transparent, rgba(255,157,60,.08), transparent);
    animation: headSweep 5s ease-in-out infinite;
  }}
  @keyframes headSweep {{ 0% {{ left:-120px; }} 100% {{ left:110%; }} }}
  .composer button {{ animation: sendGlow 3s ease-in-out infinite; }}
  @keyframes sendGlow {{ 0%,100% {{ box-shadow:inset 0 1px 0 rgba(255,255,255,.45), 0 6px 18px -8px rgba(255,143,46,.75); }} 50% {{ box-shadow:inset 0 1px 0 rgba(255,255,255,.50), 0 0 28px -4px rgba(255,170,60,.95), 0 10px 24px -10px rgba(255,143,46,.70); }} }}
  .card {{ position:relative; overflow:hidden; }}
  .card::before {{
    content:""; position:absolute; top:-50%; left:-30%; width:60%; height:200%;
    background:linear-gradient(90deg, transparent, rgba(255,255,255,.03), transparent);
    transform:rotate(12deg); animation: cardSheen 8s ease-in-out infinite;
    pointer-events:none;
  }}
  @keyframes cardSheen {{ 0% {{ left:-40%; }} 100% {{ left:140%; }} }}
  .approval {{ animation: rise .5s var(--ease) both, approvalPulse 2.8s ease-in-out infinite; }}
  @keyframes approvalPulse {{ 0%,100% {{ box-shadow:var(--shadow-2), 0 0 30px -18px rgba(255,157,60,.8); }} 50% {{ box-shadow:var(--shadow-2), 0 0 42px -12px rgba(255,157,60,1); }} }}
  .tools li:hover {{ transform:translateY(-2px) scale(1.03); }}
  .reactor {{ position:relative; overflow:hidden; }}
  .reactor::after {{
    content:""; position:absolute; inset:auto -20% -40% -20%; height:60%;
    background:radial-gradient(ellipse at center, rgba(255,140,40,.16), transparent 65%);
    animation: reactorGlow 4s ease-in-out infinite alternate; pointer-events:none;
  }}
  @keyframes reactorGlow {{ 0% {{ opacity:.5; transform:scale(.95); }} 100% {{ opacity:1; transform:scale(1.05); }} }}
  .top .meta .live {{ animation: livePulse 2s ease-in-out infinite; }}
  @keyframes livePulse {{ 0%,100% {{ opacity:.75; }} 50% {{ opacity:1; text-shadow:0 0 12px rgba(255,189,107,.5); }} }}
  .msg.pending {{ position:relative; }}
  .msg.pending::after {{
    content:""; display:inline-block; width:18px; height:10px; margin-left:6px; vertical-align:middle;
    background: radial-gradient(circle, rgba(255,189,107,.9) 2px, transparent 2px) 0 50%/6px 6px no-repeat,
                radial-gradient(circle, rgba(255,189,107,.7) 2px, transparent 2px) 6px 50%/6px 6px no-repeat,
                radial-gradient(circle, rgba(255,189,107,.5) 2px, transparent 2px) 12px 50%/6px 6px no-repeat;
    animation: dots 1s steps(3,end) infinite;
  }}
  @keyframes dots {{ 0% {{ opacity:.2; transform:translateY(0); }} 50% {{ opacity:1; transform:translateY(-1px); }} 100% {{ opacity:.2; transform:translateY(0); }} }}
  .orb .ring4 {{ position:absolute; inset:-62px; border-radius:50%; border:1px solid rgba(255,189,107,.14); border-right-color:rgba(255,189,107,.55); border-bottom-color:transparent; animation: spin 22s linear infinite reverse; }}
  .orbit {{ position:absolute; inset:-24px; border-radius:50%; animation: spin 8s linear infinite; }}
  .orbit2 {{ inset:-38px; animation: spin 12s linear infinite reverse; }}
  .orbit-dot {{ position:absolute; top:0; left:50%; width:7px; height:7px; margin-left:-3px; border-radius:50%; background:#ffd38a; box-shadow:0 0 12px 4px rgba(255,170,70,.9); }}
  .orbit2 .orbit-dot {{ width:5px; height:5px; margin-left:-2px; background:#ffb45a; box-shadow:0 0 10px 3px rgba(255,140,40,.9); }}
  .orb::before {{ animation: spin 16s linear infinite, ringPulse 4s ease-in-out infinite; }}
  @keyframes ringPulse {{ 0%,100% {{ opacity:.7; }} 50% {{ opacity:1; box-shadow:0 0 20px rgba(255,157,60,.18); }} }}
  .reactor .label b {{ animation: labelGlow 3s ease-in-out infinite; }}
  @keyframes labelGlow {{ 0%,100% {{ text-shadow:0 0 0 rgba(255,189,107,0); }} 50% {{ text-shadow:0 0 18px rgba(255,189,107,.35); }} }}
  @media (prefers-reduced-motion:reduce) {{
    .orb, .orb::before, .orb::after, .sigil {{ animation:none !important; }}
    .reveal {{ opacity:1 !important; transform:none !important; }}
    .reveal.in, .msg, .approval {{ animation:none !important; }}
    *, *::before, *::after {{ transition-duration:.01ms !important; animation:none !important; }}
  }}

</style><link rel="icon" href="data:,"></head><body data-csrf="{csrf}">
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
      <div class="orb">
        <span class="ring3"></span>
        <span class="ring4"></span>
        <span class="orbit"><span class="orbit-dot"></span></span>
        <span class="orbit orbit2"><span class="orbit-dot"></span></span>
        <span class="core-dot"></span>
      </div>
      <div class="label"><b>{model_state}</b><span>GGUF brain &middot; offline-first</span></div>
    </section>
    <section class="card"><h2>Telemetry</h2>{stats}</section>
    <section class="card"><h2>System</h2>{caps}</section>
  </aside>
  <section class="stage">
    <section class="console">
      <div class="scanline"></div>
      <div class="console-head"><h2>Console</h2><span class="hint">ask anything &middot; tools handled automatically</span></div>
      <div class="transcript" id="log">
        <div class="msg bot">Systems nominal. I'm Javes &mdash; ask me the time, the weather, to search the web, or to run a task.</div>
      </div>
      <div class="approvals" id="approvals"></div>
      <form class="composer" onsubmit="return send(event)">
        <input id="msg" placeholder="ask Javes... (/help for commands)" autocomplete="off" autofocus>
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
/* Staggered fade-in-up reveals (additive - content stays fully visible
   without JS, and reduced-motion users skip the hiding entirely). */
(function () {{
  if (window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  var els = Array.prototype.slice.call(document.querySelectorAll(
    '.reactor, .rail .card, .console, .tiles .card, .reset'));
  if (!els.length) return;
  els.forEach(function (el, i) {{
    el.classList.add('reveal');
    el.setAttribute('data-delay', String(Math.min(i * 80, 480)));
  }});
  if (!('IntersectionObserver' in window)) {{
    els.forEach(function (el) {{ el.classList.add('in'); }});
    return;
  }}
  var io = new IntersectionObserver(function (entries) {{
    entries.forEach(function (e) {{
      if (!e.isIntersecting) return;
      e.target.style.animationDelay = (e.target.getAttribute('data-delay') || 0) + 'ms';
      e.target.classList.add('in');
      io.unobserve(e.target);
    }});
  }}, {{ threshold: 0, rootMargin: '0px 0px -40px 0px' }});
  els.forEach(function (el) {{ io.observe(el); }});
}})();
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


def _slash_command(app, approvals, message: str) -> str:
    """Handle /commands from the HUD chat (no brain, no tool dispatch)."""
    parts = message.strip().split()
    cmd = parts[0].lower()
    arg = message.strip()[len(parts[0]):].strip()
    arg_lower = arg.lower()

    if cmd in ("/help", "/?"):
        return (
            "Commands:\n"
            "/status                 - show model/tools/memory/permissions status\n"
            "/permissions            - show permission settings\n"
            "/allow <tool>           - auto-approve a tool for this session\n"
            "/unallow <tool>         - remove a tool from auto-approve\n"
            "/deny <tool>            - block a tool for this session\n"
            "/undeny <tool>          - unblock a tool\n"
            "/confirm on|off         - require confirmation before tool actions\n"
            "/roots                  - show allowed file/folder roots\n"
            "/help                   - show this help\n\n"
            "Notes: changes apply to this running session. Destructive actions can still "
            "require confirmation by risk policy. File access outside allowed roots is refused."
        )

    if cmd == "/status":
        p = getattr(app, "permissions", None)
        policy = getattr(p, "policy", None)
        return "\n".join([
            f"Model: {'loaded' if app.brain.loaded else 'offline'}",
            f"Tools: {len(app.router.tools)}",
            f"Memories: {app.memory.long.count()}",
            f"Pending approvals: {len(approvals.pending()) if approvals else 0}",
            f"Emergency stop: {app.emergency.status()}",
            f"Confirm required: {getattr(policy, 'require_confirmation', '?')}",
        ])

    if cmd in ("/permissions", "/perms", "/permission"):
        p = getattr(app, "permissions", None)
        if p is None:
            return "Permission manager not available."
        policy = p.policy
        auto = sorted(getattr(p, "auto_approve", []) or [])
        deny = sorted(getattr(policy, "deny_tools", []) or [])
        pol_auto = sorted(getattr(policy, "auto_approve", []) or [])
        med_auto = sorted(getattr(policy, "medium_auto_approve", []) or [])
        return "\n".join([
            "Permission settings (this session):",
            f"- require_confirmation: {policy.require_confirmation}",
            f"- unattended_mode: {getattr(policy, 'unattended_mode', False)}",
            f"- allow_dangerous_auto_approve: {getattr(policy, 'allow_dangerous_auto_approve', False)}",
            f"- auto-approve tools (manager): {', '.join(auto) if auto else '(none)'}",
            f"- auto-approve tools (policy): {', '.join(pol_auto) if pol_auto else '(none)'}",
            f"- medium auto-approve (policy): {', '.join(med_auto) if med_auto else '(none)'}",
            f"- denied tools: {', '.join(deny) if deny else '(none)'}",
            "",
            "Use /allow <tool>, /unallow <tool>, /deny <tool>, /undeny <tool>, /confirm on|off.",
        ])

    if cmd == "/allow":
        if not arg:
            return "Usage: /allow <tool_name>  (example: /allow run_shell)"
        p = app.permissions
        name = arg.strip().lower()
        current = set(getattr(p, "auto_approve", set()) or set())
        if name in current:
            return f"'{name}' is already auto-approved for this session."
        current.add(name)
        p.auto_approve = frozenset(current)
        return f"Allowed/auto-approved tool '{name}' for this session. (High-risk actions may still be gated by policy.)"

    if cmd in ("/unallow", "/disallow", "/remove-allow"):
        if not arg:
            return "Usage: /unallow <tool_name>"
        p = app.permissions
        name = arg.strip().lower()
        current = set(getattr(p, "auto_approve", set()) or set())
        if name not in current:
            return f"'{name}' was not in the session auto-approve list."
        current.discard(name)
        p.auto_approve = frozenset(current)
        return f"Removed '{name}' from session auto-approve."

    if cmd == "/deny":
        if not arg:
            return "Usage: /deny <tool_name>  (blocks the tool)"
        from security.permissions import PermissionPolicy
        p = app.permissions
        name = arg.strip().lower()
        policy = p.policy
        deny = set(policy.deny_tools)
        if name in deny:
            return f"'{name}' is already denied."
        deny.add(name)
        p.policy = PermissionPolicy(
            require_confirmation=policy.require_confirmation,
            auto_approve=policy.auto_approve,
            deny_tools=frozenset(deny),
            medium_auto_approve=policy.medium_auto_approve,
            allow_dangerous_auto_approve=policy.allow_dangerous_auto_approve,
            unattended_mode=policy.unattended_mode,
        )
        return f"Denied tool '{name}' for this session."

    if cmd in ("/undeny", "/allowdeny-remove", "/remove-deny"):
        if not arg:
            return "Usage: /undeny <tool_name>"
        from security.permissions import PermissionPolicy
        p = app.permissions
        name = arg.strip().lower()
        policy = p.policy
        deny = set(policy.deny_tools)
        if name not in deny:
            return f"'{name}' is not in the denied list."
        deny.discard(name)
        p.policy = PermissionPolicy(
            require_confirmation=policy.require_confirmation,
            auto_approve=policy.auto_approve,
            deny_tools=frozenset(deny),
            medium_auto_approve=policy.medium_auto_approve,
            allow_dangerous_auto_approve=policy.allow_dangerous_auto_approve,
            unattended_mode=policy.unattended_mode,
        )
        return f"Removed '{name}' from the denied list."

    if cmd == "/confirm":
        if arg_lower not in ("on", "off", "true", "false", "yes", "no"):
            return "Usage: /confirm on|off"
        from security.permissions import PermissionPolicy
        p = app.permissions
        policy = p.policy
        value = arg_lower in ("on", "true", "yes")
        p.policy = PermissionPolicy(
            require_confirmation=value,
            auto_approve=policy.auto_approve,
            deny_tools=policy.deny_tools,
            medium_auto_approve=policy.medium_auto_approve,
            allow_dangerous_auto_approve=policy.allow_dangerous_auto_approve,
            unattended_mode=policy.unattended_mode,
        )
        return f"require_confirmation set to {value} for this session."

    if cmd in ("/roots", "/folders"):
        try:
            from tools import workspace
            roots = workspace.roots()
            primary = workspace.primary()
            lines = ["Allowed file/folder roots:", f"- primary: {primary}"]
            for r in roots:
                if r != primary:
                    lines.append(f"- {r}")
            lines.append("")
            lines.append("To add more, edit config.json fs.roots or ask Javes to use allow_root (confirmation required).")
            return "\n".join(lines)
        except Exception as exc:
            return f"Could not read roots: {exc}"

    return f"Unknown command '{cmd}'. Type /help for available commands."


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
                    elif message.startswith("/"):
                        reply = _slash_command(app, approvals, message)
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


def _open_browser(host: str, port: int) -> None:
    """Open the HUD in the default browser (skipped for automated runs)."""
    if os.environ.get("JAVES_NO_BROWSER"):
        return
    import webbrowser

    webbrowser.open(f"http://{host}:{port}")


def serve(app, host: str = HOST, port: int = PORT,
          approvals: ApprovalBroker | None = None, csrf: str = "",
          open_browser: bool = False):
    handler = build_handler(app, approvals, csrf)
    httpd = ThreadingHTTPServer((host, port), handler)
    print(f"Javes HUD running at http://{host}:{port}  (Ctrl+C to stop)")
    # The socket is bound at this point, so the page is really reachable.
    if open_browser:
        _open_browser(host, port)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nHUD stopped.")
    finally:
        httpd.server_close()


def main(argv: list[str] | None = None, *, open_browser: bool = False) -> int:
    """Start the HUD server. Used by ``python hud.py`` and by Javes.exe."""
    from main import build_app

    parser = argparse.ArgumentParser(description="Javes web HUD")
    parser.add_argument("--host", default=HOST)
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--approval-timeout", type=float, default=120.0,
                        help="seconds to wait for a web approval before denying")
    args = parser.parse_args(argv)

    cfg = load_config(ROOT / "config.json")
    broker = ApprovalBroker(timeout=args.approval_timeout)
    # Share one strict ApprovalManager between the permission engine and HUD.
    app = build_app(cfg, approver=broker.request, approvals=broker.manager)
    serve(app, args.host, args.port, broker, app.hud_csrf,
          open_browser=open_browser)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
