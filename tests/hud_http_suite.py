#!/usr/bin/env python
"""Live HTTP verification suite for the JAVES HUD — real API, no mocks.

Endpoints (from hud.py):
  GET  /                       page; CSRF at <body data-csrf="32-hex">
  GET  /api/status             JSON (model_loaded, tools, memories,
                               pending_approvals, emergency, audit_integrity)
  GET  /api/pending            {"pending":[{id, tool, risk, ...}]}
  POST /api/ask                {"message"} -> {"reply"}            (no CSRF)
  POST /api/approve            {"id","approved","csrf"}            (403/404)
  POST /api/emergency/stop     {"csrf"}
  POST /api/emergency/reset    {"csrf","confirmation":"RESET EMERGENCY STOP"}

Approval round-trip: a reflex "delete the file called X" triggers the
DANGEROUS gate -> ApprovalBroker blocks -> item shows in /api/pending ->
POST /api/approve resolves it (file deleted on approve, intact on deny).

Run:  <venv-python> /tmp/opencode/hud_http_test.py
"""
import http.client
import json
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path("/mnt/c/Users/aho ami/Desktop/Javes")
PY = ROOT / ".venv" / "bin" / "python"
PORT = 8766

PASS, FAIL = 0, 0
PROBE_OK = ROOT / "javes_http_probe_ok.txt"
PROBE_DENY = ROOT / "javes_http_probe_deny.txt"


def check(name, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"PASS  {name}")
    else:
        FAIL += 1
        print(f"FAIL  {name}  {detail}")


def req(method, path, obj=None, csrf=None, timeout=30):
    conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=timeout)
    headers = {}
    body = None
    if obj is not None:
        body = json.dumps(obj)
        headers["Content-Type"] = "application/json"
    if csrf:
        headers["X-CSRF-Token"] = csrf  # unused by API; real CSRF is in payload
    conn.request(method, path, body=body, headers=headers)
    resp = conn.getresponse()
    data = resp.read()
    conn.close()
    return resp.status, data


def start_hud():
    log = open("/tmp/opencode/hud_8766.log", "ab")
    p = subprocess.Popen([PY, str(ROOT / "hud.py"), "--port", str(PORT)],
                         stdout=log, stderr=subprocess.STDOUT,
                         cwd=str(ROOT), start_new_session=True)
    for _ in range(120):
        try:
            st, _body = req("GET", "/", timeout=3)
            if st == 200:
                return p
        except Exception:
            pass
        time.sleep(1)
    raise RuntimeError("HUD did not come up")


def ask_blocking(message, out: dict, timeout=90):
    """POST /api/ask from a side thread (blocks while approval is pending)."""
    try:
        conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=timeout)
        conn.request("POST", "/api/ask", body=json.dumps({"message": message}),
                     headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        out["status"] = resp.status
        out["body"] = resp.read().decode("utf-8", "replace")
        conn.close()
    except Exception as exc:
        out["status"] = -1
        out["body"] = repr(exc)


def wait_pending(max_wait=30.0):
    deadline = time.time() + max_wait
    while time.time() < deadline:
        try:
            st, body = req("GET", "/api/pending")
            if st == 200:
                items = json.loads(body).get("pending", [])
                if items:
                    return items
        except Exception:
            pass
        time.sleep(0.5)
    return []


def main():
    global PASS, FAIL
    print("=== JAVES HUD live HTTP suite (real endpoints) ===")
    hud = start_hud()
    ask_threads = []
    try:
        # ---------------- page ----------------
        st, page = req("GET", "/")
        text = page.decode("utf-8", "replace")
        check("GET / -> 200", st == 200, str(st))
        m = re.search(r'data-csrf="([a-f0-9]{32})"', text)
        csrf = m.group(1) if m else None
        check("csrf: 32-hex on <body data-csrf>", csrf is not None)

        for spec in ("backdrop-filter:blur(16px)", "rgba(255,255,255,.10)",
                     "scale(.98)", "cubic-bezier", "IntersectionObserver",
                     "radial-gradient", 'Inter,"Plus Jakarta Sans",Geist',
                     "prefers-reduced-motion", ".reset[hidden]"):
            check(f"design: {spec}", spec in text)

        for content in ("Javes", 'id="clock"', 'id="estop-state"',
                        "EMERGENCY STOP", "reset-panel", "RESET EMERGENCY STOP",
                        "Authenticate &amp; Reset", "GGUF brain", "Telemetry",
                        "System", "Console", "ask anything", 'id="approvals"',
                        'id="msg"', 'placeholder="what time is it?"', "Send",
                        "Activity"):
            check(f"content: {content[:34]}", content in text)

        for fn in ("function tick", "function bubble", "async function send",
                   "function renderApproval", "async function decideApproval",
                   "async function pollApprovals", "async function emergencyStop",
                   "async function emergencyReset", "async function pollStatus"):
            check(f"handler: {fn}", fn in text)

        for ep in ("/api/ask", "/api/approve", "/api/pending", "/api/status",
                   "/api/emergency/stop", "/api/emergency/reset"):
            check(f"page wires {ep}", ep in text)

        check("no external resources",
              not re.search(r'(src|href)\s*=\s*["\']https?://', text))
        check("no unformatted template braces",
              "{{" not in text and "}}" not in text)
        st, _ = req("GET", "/favicon.ico")
        check("favicon < 500", st < 500, str(st))

        # ---------------- read APIs ----------------
        st, body = req("GET", "/api/status")
        check("GET /api/status -> 200", st == 200, str(st))
        status = json.loads(body) if st == 200 else {}
        for key in ("model_loaded", "tools", "memories", "pending_approvals",
                    "emergency", "audit_integrity"):
            check(f"status key {key}", key in status, str(list(status)))
        check("audit chain intact", status.get("audit_integrity") is True,
              str(status.get("audit_integrity")))
        check("status.tools > 0", int(status.get("tools", 0)) > 0,
              str(status.get("tools")))

        st, body = req("GET", "/api/pending")
        check("GET /api/pending -> 200 empty", st == 200 and
              json.loads(body).get("pending") == [], f"{st} {body[:80]!r}")

        st, _ = req("GET", "/api/definitely-not-real")
        check("unknown GET -> 404", st == 404, str(st))

        # ---------------- asks (reflex: no model needed) ----------------
        st, body = req("POST", "/api/ask", {"message": ""})
        reply = json.loads(body).get("reply", "") if st == 200 else ""
        check("empty message handled", st == 200 and
              "say something" in reply.lower(), f"{st} {reply[:80]!r}")

        t0 = time.time()
        st, body = req("POST", "/api/ask", {"message": "500-9"})
        dt = time.time() - t0
        reply = json.loads(body).get("reply", "") if st == 200 else ""
        check("calc reflex answers 491", st == 200 and "491" in reply,
              f"{st} {reply[:80]!r}")
        check(f"calc reflex fast ({dt:.2f}s, no model)", dt < 5, f"{dt:.2f}s")

        # ---------------- CSRF gates ----------------
        st, body = req("POST", "/api/approve", {"id": "x", "approved": True})
        check("approve w/o csrf -> 403", st == 403, str(st))
        st, body = req("POST", "/api/approve",
                       {"id": "x", "approved": True, "csrf": "0" * 32})
        check("approve w/ wrong csrf -> 403", st == 403, str(st))
        st, body = req("POST", "/api/emergency/stop", {})
        check("stop w/o csrf -> 403", st == 403, str(st))
        st, body = req("POST", "/api/emergency/reset",
                       {"confirmation": "RESET EMERGENCY STOP"})
        check("reset w/o csrf -> 403", st == 403, str(st))

        # ---------------- approval round-trip: APPROVE ----------------
        PROBE_OK.write_text("probe for approval round-trip\n")
        out_ok: dict = {}
        th = threading.Thread(target=ask_blocking, daemon=True,
                              args=("delete the file called "
                                    "javes_http_probe_ok.txt", out_ok))
        th.start()
        ask_threads.append(th)
        items = wait_pending()
        check("risky ask -> pending approval", len(items) >= 1,
              f"pending={items}")
        if items:
            token = items[0].get("id")
            check("pending item has id/tool", bool(token) and
                  "tool" in items[0], str(items[0])[:120])
            st, body = req("POST", "/api/approve",
                           {"id": token, "approved": True, "csrf": csrf})
            check("approve -> 200 resolved", st == 200 and
                  json.loads(body).get("resolved") is True,
                  f"{st} {body[:80]!r}")
            th.join(timeout=60)
            check("ask returned after approval",
                  th.is_alive() is False, str(out_ok))
            check("approved delete ran (file gone)",
                  not PROBE_OK.exists(), str(PROBE_OK.exists()))
            check("approve reply non-empty",
                  bool(out_ok.get("body")), str(out_ok)[:160])

        # ---------------- approval round-trip: DENY ----------------
        PROBE_DENY.write_text("probe that must survive a deny\n")
        out_den: dict = {}
        th2 = threading.Thread(target=ask_blocking, daemon=True,
                               args=("delete the file called "
                                     "javes_http_probe_deny.txt", out_den))
        th2.start()
        ask_threads.append(th2)
        items = wait_pending()
        check("second risky ask -> pending", len(items) >= 1, f"pending={items}")
        if items:
            token = items[0].get("id")
            st, body = req("POST", "/api/approve",
                           {"id": token, "approved": False, "csrf": csrf})
            check("deny -> 200 resolved", st == 200 and
                  json.loads(body).get("resolved") is True,
                  f"{st} {body[:80]!r}")
            th2.join(timeout=60)
            check("ask returned after deny", th2.is_alive() is False,
                  str(out_den))
            check("denied delete did NOT run (file intact)",
                  PROBE_DENY.exists(), str(PROBE_DENY.exists()))

        st, body = req("GET", "/api/pending")
        check("pending empty after both resolutions", st == 200 and
              json.loads(body).get("pending") == [], f"{st} {body[:80]!r}")

        st, body = req("POST", "/api/approve",
                       {"id": "no-such-token", "approved": True, "csrf": csrf})
        check("unknown approval id -> 404", st == 404, str(st))

        # ---------------- emergency stop / reset ----------------
        st, body = req("POST", "/api/emergency/stop", {"csrf": csrf})
        check("stop with csrf -> 200 stopped", st == 200 and
              json.loads(body).get("stopped") is True, f"{st} {body[:80]!r}")

        st, body = req("GET", "/api/status")
        emergency = json.loads(body).get("emergency", {})
        check("status shows stopped", emergency.get("stopped") is True,
              str(emergency))

        st, body = req("POST", "/api/emergency/reset",
                       {"csrf": csrf, "confirmation": "wrong phrase"})
        check("wrong reset phrase -> 403", st == 403, str(st))

        st, body = req("POST", "/api/emergency/reset",
                       {"csrf": csrf,
                        "confirmation": "RESET EMERGENCY STOP"})
        check("exact reset phrase -> 200 reset", st == 200 and
              json.loads(body).get("reset") is True, f"{st} {body[:80]!r}")

        st, body = req("GET", "/api/status")
        emergency = json.loads(body).get("emergency", {})
        check("status shows cleared", emergency.get("stopped") is False,
              str(emergency))

        # ---------------- methods / malformed ----------------
        st, _ = req("POST", "/api/definitely-not-real", {})
        check("unknown POST -> 404", st == 404, str(st))
        st, _ = req("DELETE", "/api/status")
        check("unsupported method -> 501", st == 501, str(st))
        conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
        conn.request("POST", "/api/ask", body=b"{not json",
                     headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        resp.read()
        conn.close()
        check("malicious JSON body does not crash (2xx/4xx)",
              resp.status < 500, str(resp.status))

        print(f"\n=== RESULT: {PASS} passed, {FAIL} failed ===")
        return 1 if FAIL else 0
    finally:
        for th in ask_threads:
            th.join(timeout=5)
        for probe in (PROBE_OK, PROBE_DENY):
            try:
                probe.unlink(missing_ok=True)
            except OSError:
                pass
        hud.terminate()
        try:
            hud.wait(timeout=10)
        except Exception:
            hud.kill()
        print("HUD stopped; probes cleaned")


if __name__ == "__main__":
    sys.exit(main())
