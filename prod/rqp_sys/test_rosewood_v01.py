"""Rosewood OS v0.1 tests for bugBAY (bb.rqp):
- ROSEWOOD_APP_DATA_DIR resolution
- Root rqp.py CLI (every documented verb in DRIVE.md)
- rom.manifest, DRIVE.md 11-section structure, and /assets/icons/ serving
- Playwright live UI, HIG checks, collapsed-rail anchor, query-dirty, host toast bus, contrast, and screenshots
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))

import rqpstore as rs

try:
    from playwright.sync_api import sync_playwright
    HAVE_PW = True
except Exception:
    HAVE_PW = False


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class ManifestAndDocsTests(unittest.TestCase):
    def test_manifest_fields(self):
        m = json.loads((REPO / "rom.manifest").read_text(encoding="utf-8"))
        self.assertEqual(m["title"], "bugBAY")
        self.assertEqual(m["sku"], "bb.rqp")
        self.assertEqual(m["id"], "bb.rqp")
        self.assertEqual(m["version"], "0.2.0")
        self.assertEqual(m["category"], "Planning & Vaults")
        self.assertEqual(m["drive"]["manual"], "DRIVE.md")
        self.assertEqual(m["cli"]["name"], "rqp")
        self.assertEqual(m["cli"]["script"], "rqp.py")
        self.assertIn("desk", m["cli"]["reads"])
        self.assertNotIn("bay", m["cli"]["reads"])

    def test_drive_md_has_all_11_sections(self):
        text = (REPO / "DRIVE.md").read_text(encoding="utf-8")
        for n in range(1, 12):
            self.assertRegex(text, rf"(?m)^## {n}\.\s+", f"Missing section {n} in DRIVE.md")

    def test_icons_exist(self):
        for scheme in ("dark", "light"):
            for sz in (20, 26, 48, 64, 512):
                p = REPO / "assets" / "icons" / scheme / f"bugBAY_{sz}.png"
                self.assertTrue(p.is_file(), f"Missing icon {p}")

    def test_rosewood_app_data_dir_resolution(self):
        with tempfile.TemporaryDirectory() as d:
            old = {k: os.environ.pop(k, None) for k in ("REPREQ_STORE", "MYPI_ROOT", "ROSEWOOD_APP_DATA_DIR")}
            try:
                os.environ["ROSEWOOD_APP_DATA_DIR"] = d
                got = rs.data_root(start=Path(d) / "x.py")
                self.assertEqual(got, (Path(d) / "bugBAY").resolve())
            finally:
                os.environ.pop("ROSEWOOD_APP_DATA_DIR", None)
                for k, v in old.items():
                    if v is not None:
                        os.environ[k] = v


class RootCliAllVerbsTests(unittest.TestCase):
    def run_cli(self, store: Path, *args: str, check: bool = True):
        cmd = [sys.executable, str(REPO / "rqp.py"), "--store", str(store), "--by", "tester", "--source", "test", *args]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if check and proc.returncode != 0:
            self.fail(f"CLI failed ({proc.returncode}): {' '.join(args)}\nstdout: {proc.stdout}\nstderr: {proc.stderr}")
        return proc

    def test_every_documented_verb(self):
        with tempfile.TemporaryDirectory() as d:
            st = Path(d)
            # bay add
            r = self.run_cli(st, "bay", "add", "--code", "TST", "--name", "Test Bay", "--owner-asked", "--json")
            self.assertEqual(json.loads(r.stdout)["bay"]["code"], "TST")
            # bays & bay show
            self.assertEqual(len(json.loads(self.run_cli(st, "bays", "--json").stdout)), 1)
            self.assertEqual(json.loads(self.run_cli(st, "bay", "show", "TST", "--json").stdout)["bay"]["name"], "Test Bay")
            # file
            f = json.loads(self.run_cli(st, "file", "--bay", "TST", "--kind", "BUG", "--body", "Broken hinge\n\nDetails.", "--priority", "High", "--json").stdout)
            self.assertEqual(f["ticket"]["ref"], "TST·A")
            # desk, inbox, find, ticket show
            self.assertIn("tiles", json.loads(self.run_cli(st, "desk", "--json").stdout))
            self.assertIn("lanes", json.loads(self.run_cli(st, "inbox", "--lane", "discussion", "--json").stdout))
            self.assertEqual(len(json.loads(self.run_cli(st, "find", "hinge", "--json").stdout)["hits"]), 1)
            self.assertEqual(json.loads(self.run_cli(st, "ticket", "show", "TST·A", "--json").stdout)["ticket"]["kind"], "BUG")
            # reply, edit, turn
            self.run_cli(st, "reply", "TST·A", "--text", "Looking into it.")
            self.run_cli(st, "edit", "TST·A", "--body", "Broken hinge (updated)", "--kind", "CHG")
            self.run_cli(st, "turn", "TST·A", "dev")
            # refusal without --owner-asked
            bad = self.run_cli(st, "lane", "TST·A", "--to", "run", check=False)
            self.assertEqual(bad.returncode, 3)
            # lane moves: discussion -> run (owner-asked), run -> test (agent allowed)
            self.run_cli(st, "lane", "TST·A", "--to", "run", "--owner-asked")
            self.run_cli(st, "lane", "TST·A", "--to", "test")
            # priority, seal, reopen, trash
            self.run_cli(st, "priority", "TST·A", "--level", "Urgent", "--owner-asked")
            self.run_cli(st, "seal", "TST·A", "--note", "AGREED", "--owner-asked")
            self.run_cli(st, "reopen", "TST·A", "--owner-asked")
            # view goto & view show
            self.run_cli(st, "view", "goto", "TST·A")
            v = json.loads(self.run_cli(st, "view", "show", "--json").stdout)
            self.assertEqual((v["bay"], v["ticket"]), ("TST", "A"))
            # bay status & trash
            self.run_cli(st, "bay", "status", "TST", "--to", "on_hold", "--owner-asked")
            self.run_cli(st, "trash", "TST·A", "--owner-asked")


@unittest.skipUnless(HAVE_PW, "Playwright is not installed")
class RosewoodUiAndDirtyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="bugbay-ui-"))
        cls.store = cls.tmp / "store"
        shutil.copytree(REPO / "examples" / "demo-store", cls.store)
        cls.port = free_port()
        cls.origin = f"http://127.0.0.1:{cls.port}"
        env = os.environ.copy()
        env["REPREQ_STORE"] = str(cls.store)
        env["REPREQ_PORT"] = str(cls.port)
        env["REPREQ_HOST"] = "127.0.0.1"
        cls.proc = subprocess.Popen(
            [sys.executable, str(HERE / "server.py")],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        for _ in range(50):
            try:
                with urllib.request.urlopen(cls.origin + "/api/health", timeout=1) as r:
                    if r.status == 200:
                        break
            except Exception:
                time.sleep(0.1)
        else:
            cls.proc.kill()
            raise RuntimeError("bugBAY server did not start")
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()
        cls.addClassCleanup(cls.cleanup)

    @classmethod
    def cleanup(cls):
        try:
            cls.browser.close()
        finally:
            cls.pw.stop()
        if cls.proc.poll() is None:
            cls.proc.terminate()
            try:
                cls.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                cls.proc.kill()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_icons_served_over_http(self):
        for p in ("/assets/icons/dark/bugBAY_64.png", "/assets/icons/light/bugBAY_64.png"):
            with urllib.request.urlopen(self.origin + p, timeout=2) as r:
                self.assertEqual(r.status, 200)
                self.assertEqual(r.headers.get("Content-Type"), "image/png")

    def test_hig_ui_both_skins_and_screenshots(self):
        shot_dir = Path(os.environ.get("BUGBAY_SHOT_DIR", "")) if os.environ.get("BUGBAY_SHOT_DIR") else None
        if shot_dir:
            shot_dir.mkdir(parents=True, exist_ok=True)

        for skin, theme in (("obsidian", "DEX_DARK"), ("alabaster", "DEX_LIGHT")):
            ctx = self.browser.new_context(viewport={"width": 1240, "height": 800})
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" and "43170" not in m.text else None)
            # Block offline 43170 deck-host font/skin requests cleanly so no net::ERR console noise
            page.route("http://127.0.0.1:43170/**", lambda route: route.fulfill(status=200, body="", content_type="text/css" if route.request.url.endswith(".css") else "application/javascript"))
            page.goto(self.origin + "/")
            page.evaluate(f"document.documentElement.setAttribute('data-theme', '{theme}')")
            page.wait_for_selector(".bb-tile")

            # Title bar rule
            self.assertEqual(page.locator("#winTitle").text_content(), "bugBAY")

            # Collapsed rail rule: exact same toggle rect before and after collapse
            before = page.locator("#railToggle").bounding_box()
            page.locator("#railToggle").click()
            page.wait_for_timeout(180)
            after = page.locator("#railToggle").bounding_box()
            self.assertAlmostEqual(before["x"], after["x"], delta=0.5)
            self.assertAlmostEqual(before["y"], after["y"], delta=0.5)
            self.assertAlmostEqual(before["width"], after["width"], delta=0.5)
            self.assertAlmostEqual(before["height"], after["height"], delta=0.5)
            if shot_dir and skin == "obsidian":
                page.screenshot(path=str(shot_dir / f"bugbay-collapsed-{skin}.png"))
            page.locator("#railToggle").click()
            page.wait_for_timeout(180)

            # Desk shows real demo tickets
            self.assertGreaterEqual(page.locator(".bb-trow").count(), 2)
            if shot_dir:
                page.screenshot(path=str(shot_dir / f"bugbay-desk-{skin}.png"))

            # Inline form toggle symmetry
            page.locator("#btnNewTicket").click()
            page.wait_for_selector("#inlineFileForm")
            if shot_dir and skin == "alabaster":
                page.screenshot(path=str(shot_dir / f"bugbay-inline-file-{skin}.png"))
            page.locator("#btnNewTicket").click()
            self.assertEqual(page.locator("#inlineFileForm").count(), 0)

            # Navigate to bay/ticket DEMO·A
            page.goto(self.origin + "/#/bay/DEMO/A")
            page.wait_for_selector(".bb-paper")
            self.assertEqual(page.locator("#winTitle").text_content(), "bugBAY · DEMO·A")
            if shot_dir:
                page.screenshot(path=str(shot_dir / f"bugbay-ticket-{skin}.png"))

            # Right-click menu check (27px rows, 12px type)
            page.locator(".bb-titem").first.click(button="right")
            page.wait_for_selector(".rw-menu:not([hidden])")
            row_style = page.locator(".rw-menu-item").first.evaluate("el => ({ h: el.getBoundingClientRect().height, fs: parseFloat(getComputedStyle(el).fontSize) })")
            self.assertAlmostEqual(row_style["h"], 27, delta=1.5)
            self.assertAlmostEqual(row_style["fs"], 12, delta=0.5)
            if shot_dir and skin == "obsidian":
                page.screenshot(path=str(shot_dir / f"bugbay-menu-{skin}.png"))
            page.keyboard.press("Escape")

            # WCAG AA contrast check (>= 4.5:1) on key text elements
            ratios = page.evaluate(r"""() => {
              function parseRGBA(s) {
                const m = s.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)(?:,\s*([\d.]+))?\)/);
                return m ? [+m[1], +m[2], +m[3], m[4] === undefined ? 1 : parseFloat(m[4])] : [0,0,0,0];
              }
              function composite(fg, bg) {
                const a = fg[3];
                return [fg[0]*a + bg[0]*(1-a), fg[1]*a + bg[1]*(1-a), fg[2]*a + bg[2]*(1-a)];
              }
              function lum([r,g,b]) {
                const c = [r,g,b].map(v => { v /= 255; return v <= 0.03928 ? v/12.92 : Math.pow((v+0.055)/1.055, 2.4); });
                return 0.2126*c[0] + 0.7152*c[1] + 0.0722*c[2];
              }
              function bgOf(el) {
                const layers = [];
                let cur = el;
                while (cur) {
                  const c = parseRGBA(getComputedStyle(cur).backgroundColor);
                  if (c[3] > 0) layers.push(c);
                  if (c[3] >= 0.999) break;
                  cur = cur.parentElement;
                }
                let base = [0, 0, 0];
                for (let i = layers.length - 1; i >= 0; i--) base = composite(layers[i], base);
                return base;
              }
              function cr(el) {
                const l1 = lum(parseRGBA(getComputedStyle(el).color));
                const l2 = lum(bgOf(el));
                return (Math.max(l1,l2)+0.05)/(Math.min(l1,l2)+0.05);
              }
              const sels = ['.rw-win-title', '.bb-headline', '.bb-body', '.bb-byline', '.bb-kind', '.bb-turn', '.rw-cta-btn'];
              const out = {};
              for (const s of sels) {
                const el = document.querySelector(s);
                if (el) out[s] = Number(cr(el).toFixed(2));
              }
              return out;
            }""")
            for sel, ratio in ratios.items():
                self.assertGreaterEqual(ratio, 4.5, f"{skin} contrast fail for {sel}: {ratio}")

            self.assertEqual(errors, [], f"{skin} console/page errors: {errors}")
            ctx.close()

    def test_hosted_query_dirty_and_toast_forwarding(self):
        ctx = self.browser.new_context(viewport={"width": 1240, "height": 800})
        ctx.add_init_script("""
          if (window.parent === window) {
            window.messages = [];
            window.addEventListener('message', e => {
              if (e.data) window.messages.push(e.data);
            });
          } else {
            window.__DESK_EMBED = {
              desk: location.origin, id: 'bb.rqp',
              post(t, o) { o = o || {}; o.desk = 'cc.srf'; o.t = t; window.parent.postMessage(o, location.origin); }
            };
          }
        """)
        ctx.route("http://127.0.0.1:43170/**", lambda route: route.fulfill(status=200, body="", content_type="text/css" if route.request.url.endswith(".css") else "application/javascript"))
        ctx.route(self.origin + "/__parent", lambda route: route.fulfill(
            content_type="text/html",
            body="<!doctype html><html><body><iframe src='/#/bay/DEMO/A' style='width:1200px;height:780px'></iframe></body></html>",
        ))
        page = ctx.new_page()
        page.goto(self.origin + "/__parent")
        frame = None
        for _ in range(50):
            fs = [f for f in page.frames if f != page.main_frame]
            if fs and fs[0].locator(".bb-paper").count() > 0:
                frame = fs[0]
                break
            page.wait_for_timeout(100)
        self.assertIsNotNone(frame)

        # Standalone header must be hidden when framed
        self.assertFalse(frame.locator("[data-rw-standalone-header]").is_visible())

        def query_dirty():
            return page.evaluate("""() => new Promise((resolve, reject) => {
              const id = 'q-' + Math.random(), fr = document.querySelector('iframe');
              const tm = setTimeout(() => { removeEventListener('message', got); reject(new Error('timeout')); }, 1000);
              function got(e) {
                const d = e.data || {};
                if (e.source === fr.contentWindow && d.desk === 'cc.srf' && d.t === 'dirty-state' && d.query_id === id) {
                  clearTimeout(tm); removeEventListener('message', got); resolve(d);
                }
              }
              addEventListener('message', got);
              fr.contentWindow.postMessage({ desk: 'cc.srf', t: 'query-dirty', query_id: id }, location.origin);
            })""")

        # Clean initially
        r0 = query_dirty()
        self.assertFalse(r0["dirty"])
        self.assertEqual(r0["title"], "DEMO·A")

        # Open reply form (empty -> still clean), type -> dirty, clear -> clean
        frame.locator("[data-act='toggle-reply']").first.click()
        frame.wait_for_selector("#replyForm textarea")
        self.assertFalse(query_dirty()["dirty"])
        frame.locator("#replyForm textarea").fill("Unsaved reply draft")
        r1 = query_dirty()
        self.assertTrue(r1["dirty"])
        self.assertIn("DEMO·A", r1["title"])
        frame.locator("#replyForm textarea").fill("")
        self.assertFalse(query_dirty()["dirty"])

        # Hosted toast forwarding: toggling Follow forwards to parent and does NOT show local #toast
        frame.locator("#btnFollow").click()
        page.wait_for_timeout(100)
        toasts = page.evaluate("() => window.messages.filter(m => m && m.type === 'rosewood:toast')")
        self.assertTrue(len(toasts) >= 1, "Expected forwarded rosewood:toast message")
        self.assertEqual(toasts[-1]["rom"], "bb.rqp")
        self.assertEqual(toasts[-1]["source"], "bugBAY")
        self.assertTrue(frame.locator("#toast").is_hidden())
        ctx.close()
