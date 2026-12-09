#!/usr/bin/env python
"""Browser performance / UX verification for the JAVES HUD (Playwright).

Run:
  LD_LIBRARY_PATH=/tmp/opencode/nss/extract/usr/lib/x86_64-linux-gnu \
    /tmp/opencode/perfvenv312/bin/python /tmp/opencode/hud_browser_perf.py

Checks: FCP/LCP/CLS, console errors, horizontal overflow at 375/768/1440,
backdrop-filter computed, hover glow / press scale / focus-visible on the
composer Send button, staggered reveals, reduced-motion, fonts, screenshots.
"""
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path("/mnt/c/Users/aho ami/Desktop/Javes")
PY = ROOT / ".venv" / "bin" / "python"
PORT = 8767
BASE = f"http://127.0.0.1:{PORT}"
SHOTS = Path("/tmp/opencode/shots")

PASS, FAIL = 0, 0


def check(name, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"PASS  {name}")
    else:
        FAIL += 1
        print(f"FAIL  {name}  {detail}")


def start_hud():
    log = open("/tmp/opencode/hud_8767.log", "ab")
    p = subprocess.Popen([PY, str(ROOT / "hud.py"), "--port", str(PORT)],
                         stdout=log, stderr=subprocess.STDOUT,
                         cwd=str(ROOT), start_new_session=True)
    import http.client
    for _ in range(120):
        try:
            c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=2)
            c.request("GET", "/")
            r = c.getresponse()
            r.read()
            c.close()
            if r.status == 200:
                return p
        except Exception:
            pass
        time.sleep(1)
    raise RuntimeError("HUD did not come up")


def main():
    global PASS, FAIL
    SHOTS.mkdir(parents=True, exist_ok=True)
    print(f"=== JAVES HUD browser perf suite @ {BASE} ===")
    hud = start_hud()
    try:
        from playwright.sync_api import sync_playwright
        CHROME = ("/home/ab/.cache/ms-playwright/chromium-1148/"
                  "chrome-linux/chrome")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=CHROME,
                                         chromium_sandbox=False)
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            console_errors = []

            def on_console(m):
                if m.type != "error":
                    return
                url = (m.location or {}).get("url", "") or ""
                if "favicon" in url or "favicon" in m.text:
                    return
                console_errors.append(f"{m.text} @ {url}")

            page.on("console", on_console)
            page.on("pageerror", lambda e: console_errors.append(str(e)))
            page.add_init_script("""
                window.__lcp = null;
                new PerformanceObserver(list => {
                    const es = list.getEntries();
                    if (es.length) window.__lcp = es[es.length - 1].startTime;
                }).observe({type: 'largest-contentful-paint', buffered: true});
            """)

            # --- load + metrics (page polls every 1.2-2s, so use "load") ---
            page.goto(BASE, wait_until="load", timeout=60000)
            page.wait_for_timeout(1800)
            metrics = page.evaluate("""() => {
                const nav = performance.getEntriesByType('navigation')[0] || {};
                const fp = performance.getEntriesByType('paint')
                    .find(e => e.name === 'first-contentful-paint');
                let cls = 0;
                for (const e of performance.getEntriesByType('layout-shift') || [])
                    if (!e.hadRecentInput) cls += e.value;
                return {
                    load: nav.loadEventEnd || 0,
                    fcp: fp ? fp.startTime : null,
                    lcp: window.__lcp,
                    cls: cls,
                };
            }""")
            print("metrics:", json.dumps(metrics))
            check("FCP measured", metrics["fcp"] is not None)
            check("FCP < 3000ms",
                  metrics["fcp"] is not None and metrics["fcp"] < 3000,
                  str(metrics["fcp"]))
            check("LCP < 5000ms",
                  metrics["lcp"] is not None and metrics["lcp"] < 5000,
                  str(metrics["lcp"]))
            check("CLS < 0.1", metrics["cls"] < 0.1, str(metrics["cls"]))

            # --- glass backdrop actually computed on an element ---
            blur = page.evaluate("""() => {
                const all = [...document.querySelectorAll('*')];
                const glass = all.find(e =>
                    getComputedStyle(e).backdropFilter &&
                    getComputedStyle(e).backdropFilter !== 'none');
                return glass ? getComputedStyle(glass).backdropFilter : null;
            }""")
            check("backdrop-filter computed (blur)", bool(blur) and "blur" in blur,
                  str(blur))

            # --- screenshots + overflow at 3 viewports ---
            for w, h in [(375, 812), (768, 1024), (1440, 900)]:
                page.set_viewport_size({"width": w, "height": h})
                page.wait_for_timeout(700)
                overflow = page.evaluate(
                    "() => document.documentElement.scrollWidth - "
                    "document.documentElement.clientWidth")
                check(f"no horizontal overflow @{w}px", overflow <= 1,
                      f"overflow={overflow}")
                page.screenshot(path=str(SHOTS / f"hud_{w}.png"), full_page=True)

            # --- Send button: hover glow + press scale(.98) ---
            page.set_viewport_size({"width": 1440, "height": 900})
            page.wait_for_timeout(500)
            btn = page.query_selector(".composer button")
            check("composer Send button found", btn is not None)
            if btn:
                before = page.evaluate("(el) => getComputedStyle(el).boxShadow", btn)
                btn.hover()
                page.wait_for_timeout(400)
                after = page.evaluate("(el) => getComputedStyle(el).boxShadow", btn)
                check("hover changes box-shadow (glow)", before != after,
                      f"before={before[:70]} after={after[:70]}")

                box = btn.bounding_box()
                if box:
                    btn.scroll_into_view_if_needed()
                    box = btn.bounding_box()
                    cx = box["x"] + box["width"] / 2
                    cy = box["y"] + box["height"] / 2
                    page.mouse.move(cx, cy)
                    page.wait_for_timeout(250)
                    hover_tf = page.evaluate(
                        "(el) => getComputedStyle(el).transform", btn)
                    page.mouse.down()
                    # headless only advances transitions as frames are
                    # produced; poll (bounded) until scale(.98) applies
                    diag, m = {"active": False, "tf": None}, None
                    for _ in range(16):
                        page.wait_for_timeout(150)
                        diag = page.evaluate("""(el) => ({
                            active: el.matches(':active'),
                            tf: getComputedStyle(el).transform})""", btn)
                        tf = diag.get("tf") or ""
                        if tf.startswith("matrix("):
                            try:
                                m = float(tf[7:].split(",")[0])
                            except ValueError:
                                m = None
                        if m is not None and m < 0.99:
                            break
                    page.mouse.up()
                    check("press: :active matches while held",
                          diag["active"] is True,
                          f"hover_tf={hover_tf} diag={diag}")
                    check("press scale(.98) active",
                          m is not None and m < 0.99,
                          f"transform={diag['tf']} (hover was {hover_tf})")
                # keyboard focus-visible ring
                page.keyboard.press("Tab")
                page.wait_for_timeout(250)
                focus = page.evaluate("""() => {
                    const el = document.activeElement;
                    if (!el || el === document.body) return null;
                    const cs = getComputedStyle(el);
                    return {tag: el.tagName, outline: cs.outlineStyle,
                            shadow: cs.boxShadow};
                }""")
                check("keyboard focus lands on element", focus is not None,
                      str(focus))
                if focus:
                    check("focus visible (outline or glow)",
                          focus["outline"] not in ("none", "") or
                          (focus["shadow"] and focus["shadow"] != "none"),
                          str(focus))

            # --- staggered reveals (JS adds .reveal + data-delay) ---
            reveal = page.evaluate("""() => {
                const els = [...document.querySelectorAll('.reveal')];
                const delays = els.map(e => e.getAttribute('data-delay'));
                return {count: els.length,
                        distinct: new Set(delays).size,
                        sample: delays.slice(0, 6)};
            }""")
            check("reveal JS ran (.reveal present)", reveal["count"] >= 3,
                  str(reveal))
            check("staggered data-delay (>=3 steps)", reveal["distinct"] >= 3,
                  str(reveal))

            # --- reduced motion: no hidden content ---
            rm = browser.new_context(viewport={"width": 1440, "height": 900},
                                     reduced_motion="reduce")
            rp = rm.new_page()
            rp.goto(BASE, wait_until="load", timeout=60000)
            rp.wait_for_timeout(1000)
            rm_state = rp.evaluate("""() => ({
                reveals: document.querySelectorAll('.reveal').length,
                hidden: [...document.querySelectorAll(
                    'section, .reactor, .console')]
                    .filter(e => {
                        const cs = getComputedStyle(e);
                        return cs.opacity === '0' || cs.visibility === 'hidden';
                    }).length,
            })""")
            check("reduced-motion: reveals skipped", rm_state["reveals"] == 0,
                  str(rm_state))
            check("reduced-motion: content visible", rm_state["hidden"] == 0,
                  str(rm_state))
            rp.screenshot(path=str(SHOTS / "hud_reduced_motion.png"),
                          full_page=True)
            rm.close()

            # --- final desktop screenshot + font stack ---
            page.set_viewport_size({"width": 1440, "height": 900})
            page.wait_for_timeout(600)
            page.screenshot(path=str(SHOTS / "hud_desktop_final.png"),
                            full_page=True)
            fonts = page.evaluate("""() => {
                const h = document.querySelector('h1, h2, header, .brand');
                return h ? getComputedStyle(h).fontFamily : '';
            }""")
            check("font stack Inter/Jakarta/Geist",
                  bool(fonts) and ("Inter" in fonts or "Jakarta" in fonts or
                                   "Geist" in fonts), str(fonts))

            # pollers keep firing -> filter transient resource noise
            real_errors = [e for e in console_errors if "favicon" not in e]
            check("no console/page errors", not real_errors,
                  str(real_errors[:4]))
            browser.close()

        print(f"\n=== RESULT: {PASS} passed, {FAIL} failed ===")
        print(f"screenshots: {SHOTS}")
        return 1 if FAIL else 0
    finally:
        hud.terminate()
        try:
            hud.wait(timeout=10)
        except Exception:
            hud.kill()
        print("HUD stopped")


if __name__ == "__main__":
    sys.exit(main())
