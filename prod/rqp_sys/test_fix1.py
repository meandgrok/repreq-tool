"""bugBAY fix regressions. Scratch data only."""
from __future__ import annotations

import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import urlencode

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import lan_gate
import server
from rqpstore import Actor, Store

try:
    from playwright.sync_api import sync_playwright
    HAVE_PW = True
except ImportError:
    HAVE_PW = False


class GuardAndOwnership(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=2)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="bugbay-fix-")
        self.root = Path(self.tmp.name) / "store"
        self.st = Store(self.root)
        self.st.ensure()
        self.st.add_bay(Actor(name="owner", owner=True), "CHI", "Sample Game")
        self.st.file_ticket(Actor(name="grok"), "CHI", "Agent words", "BUG")
        self.patches = [mock.patch.object(server, "STORE", self.st), mock.patch.object(server, "SECRET", ""),
                        mock.patch.object(server, "HOST", "127.0.0.1")]
        for p in self.patches:
            p.start()
        self.host = f"127.0.0.1:{self.port}"

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def req(self, method, path, body=None, headers=None):
        h = {"Content-Type": "application/json"}
        h.update(headers or {})
        h = {k: v for k, v in h.items() if v is not None}
        data = None
        if method != "GET" and method != "HEAD":
            data = body if isinstance(body, bytes) else json.dumps(body or {}).encode()
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            c.request(method, path, body=data, headers=h)
            r = c.getresponse()
            raw = r.read()
            try:
                out = json.loads(raw)
            except ValueError:
                out = raw
            return r.status, out, dict((k.lower(), v) for k, v in r.getheaders())
        finally:
            c.close()

    def snapshot(self):
        return {str(p.relative_to(self.root)): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

    def ticket(self, code="A"):
        return Store.public_ticket(self.st.find_ticket("CHI", code)[1])

    def test_every_write_route_rejects_foreign_requests(self):
        paths = ["/api/view", "/api/bays", "/api/bays/CHI", "/api/bays/CHI/tickets", "/__lan/login"]
        paths += [f"/api/tickets/CHI/A/{a}" for a in
                  ("reply", "edit", "lane", "priority", "seal", "reopen", "trash", "turn")]
        cases = [
            ({"Origin": "https://foreign.example"}, 403),
            ({"Origin": "null"}, 403),
            ({"Origin": f"http://127.0.0.1:{self.port + 1}"}, 403),
            ({"Host": f"foreign.example:{self.port}"}, 403),
            ({"Content-Type": "text/plain"}, 415),
            ({"Content-Type": None}, 415),
            ({"Sec-Fetch-Site": "cross-site"}, 403),
        ]
        before = self.snapshot()
        body = {"as": "owner", "body": "changed", "text": "changed", "to": "run", "code": "NEW", "name": "New"}
        for path in paths:
            for headers, expected in cases:
                with self.subTest(path=path, headers=headers):
                    self.assertEqual(self.req("POST", path, body, headers)[0], expected)
        for method in ("PUT", "PATCH", "DELETE", "OPTIONS"):
            self.assertEqual(self.req(method, "/api/bays", body, {"Origin": "null"})[0], 403)
        self.assertEqual(before, self.snapshot())

    def test_reads_reject_foreign_host(self):
        for method in ("GET", "HEAD"):
            for path in ("/", "/pocket/", "/api/desk"):
                with self.subTest(method=method, path=path):
                    self.assertEqual(self.req(method, path, headers={"Host": f"foreign.example:{self.port}"})[0], 403)
                    self.assertEqual(self.req(method, path)[0], 200)

    def test_same_origin_and_cli_still_work(self):
        for host in (self.host, f"localhost:{self.port}"):
            code, out, _ = self.req("POST", "/api/tickets/CHI/A/reply",
                                    {"as": "owner", "text": "same origin"},
                                    {"Host": host, "Origin": "http://" + host,
                                     "Content-Type": "application/json; charset=utf-8"})
            self.assertEqual(code, 200, out)
        env = self.env()
        r = self.cli("reply", "CHI·A", "--text", "from cli", "--by", "grok", env=env, live=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.ticket()["thread"][-1]["by"], "grok")

    def test_lan_phone_login_and_write(self):
        with mock.patch.object(server, "HOST", "0.0.0.0"), mock.patch.object(server, "SECRET", "FAKE-pass"), \
                mock.patch.object(lan_gate, "is_local", lambda h: False):
            # Use this machine's name to represent a LAN address in the scratch server.
            import socket
            host = f"{socket.gethostname()}:{self.port}"
            origin = "http://" + host
            form = urlencode({"name": "owner", "pass": "FAKE-pass", "next": "/pocket/"}).encode()
            headers = {"Host": host, "Origin": origin, "Content-Type": "application/x-www-form-urlencoded"}
            code, _, h = self.req("POST", "/__lan/login", form, headers)
            self.assertEqual(code, 303)
            cookie = h["set-cookie"].split(";", 1)[0]
            self.assertEqual(self.req("GET", "/pocket/", headers={"Host": host, "Cookie": cookie})[0], 200)
            code, out, _ = self.req("POST", "/api/tickets/CHI/A/reply", {"as": "owner", "text": "phone"},
                                    {"Host": host, "Origin": origin, "Cookie": cookie})
            self.assertEqual(code, 200, out)
            self.assertEqual(self.req("POST", "/__lan/login", form, {**headers, "Origin": "null"})[0], 403)
            self.assertEqual(self.req("GET", "/pocket/", headers={"Host": f"foreign.example:{self.port}",
                                                                  "Cookie": cookie})[0], 403)

    def test_owner_edits_any_ticket_agents_need_owner_asked(self):
        code, out, _ = self.req("POST", "/api/tickets/CHI/A/edit",
                                {"as": "owner", "source": "ui", "body": "Owner revision"})
        self.assertEqual(code, 200, out)
        self.assertEqual(self.ticket()["body"], "Owner revision")
        self.assertEqual(self.ticket()["added_by"], "grok")

        owned = self.st.file_ticket(Actor(name="owner", owner=True), "CHI", "Owner words", "BUG")
        path = f"/api/tickets/CHI/{owned['code']}/edit"
        self.assertEqual(self.req("POST", path, {"by": "grok", "body": "no"})[0], 403)
        self.assertEqual(self.ticket(owned["code"])["body"], "Owner words")
        self.assertEqual(self.req("POST", path, {"by": "grok", "body": "asked", "owner_asked": True})[0], 200)
        self.assertEqual(self.req("POST", path, {"as": "owner", "body": "Owner again"})[0], 200)

    def env(self):
        env = os.environ.copy()
        for k in ("REPREQ_STORE", "MYPI_ROOT", "REPREQ_BY", "ROSEWOOD_APP_DATA_DIR"):
            env.pop(k, None)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return env

    def cli(self, *args, env=None, live=False):
        where = ["--port", str(self.port), "--host", "127.0.0.1"] if live else ["--store", str(self.root)]
        return subprocess.run([sys.executable, str(HERE / "rqp.py"), *where, "--no-focus", *args],
                              env=env or self.env(), capture_output=True, text=True, timeout=15)

    def test_filing_as_owner_is_attributed_to_owner(self):
        for live in (True, False):
            for by, expected in (("owner", "owner"), ("grok", "grok")):
                with self.subTest(live=live, by=by):
                    r = self.cli("file", "--bay", "CHI", "--body", f"Filed as {by}", "--by", by,
                                 "--json", live=live)
                    self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                    last = self.st.find_bay("CHI")["tickets"][-1]
                    t = self.ticket(last["code"])
                    self.assertEqual(t["added_by"], expected)
        r = self.cli("seal", "CHI·A", "--by", "owner", live=True)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)

    def test_stale_edit_is_refused_without_changing_saved_text(self):
        old = self.ticket()["etag"]
        self.assertEqual(self.req("POST", "/api/tickets/CHI/A/edit",
                                  {"as": "owner", "body": "First window", "expect": old})[0], 200)
        self.assertEqual(self.req("POST", "/api/tickets/CHI/A/edit",
                                  {"as": "owner", "body": "Second window", "expect": old})[0], 409)
        self.assertEqual(self.ticket()["body"], "First window")


@unittest.skipUnless(HAVE_PW, "Playwright is not installed")
class BrowserDraftsAndConflicts(GuardAndOwnership):
    def setUp(self):
        super().setUp()
        self.pw = sync_playwright().start()
        self.addCleanup(self.pw.stop)
        self.browser = self.pw.chromium.launch()
        self.addCleanup(self.browser.close)
        self.ctx = self.browser.new_context(viewport={"width": 1200, "height": 800},
                                            permissions=["clipboard-read", "clipboard-write"])
        self.ctx.route("http://127.0.0.1:43170/**", lambda route: route.fulfill(
            status=200, body="", content_type="text/css" if route.request.url.endswith(".css") else "application/javascript"))
        self.origin = "http://" + self.host

    def open(self, code="A"):
        p = self.ctx.new_page()
        p.goto(f"{self.origin}/#/bay/CHI/{code}")
        p.wait_for_selector(".bb-paper")
        return p

    @staticmethod
    def warns(p):
        return p.evaluate("""() => {
            const e = new Event('beforeunload', {cancelable: true});
            window.dispatchEvent(e);
            return e.defaultPrevented;
        }""")

    def conflict(self):
        a, b = self.open(), self.open()
        for p in (a, b):
            p.locator(".bb-paper-acts [data-act='toggle-edit']").click()
            p.wait_for_selector("#editForm")
        a.fill("#editForm textarea", "Saved by first window")
        a.click("#editForm [type='submit']")
        a.wait_for_selector("#editForm", state="detached")
        b.fill("#editForm textarea", "My unsaved <b>text</b>")
        b.click("#editForm [type='submit']")
        b.wait_for_selector(".bb-conflict")
        return a, b

    def test_browser_conflict_keeps_mine(self):
        _, b = self.conflict()
        self.assertEqual(b.input_value("#editForm .bb-field textarea"), "My unsaved <b>text</b>")
        self.assertEqual(b.text_content(".bb-conflict-text"), "Saved by first window")
        self.assertTrue(self.warns(b))
        b.click("[data-conflict='copy-mine']")
        self.assertEqual(b.evaluate("navigator.clipboard.readText()"), "My unsaved <b>text</b>")
        b.click("[data-conflict='copy-saved']")
        b.wait_for_function("navigator.clipboard.readText().then(t => t === 'Saved by first window')")

        # A third change while choosing must produce another conflict, not lose either text.
        self.st.edit(Actor(name="owner", owner=True), "CHI", "A", "Third version")
        b.click(".bb-paper-acts [data-act='toggle-reply']")
        b.wait_for_selector("#replyForm")
        self.assertEqual(b.input_value("#editForm .bb-field textarea"), "My unsaved <b>text</b>")
        b.click("[data-conflict='mine']")
        b.wait_for_function("document.querySelector('.bb-conflict-text')?.textContent === 'Third version'")
        b.click("[data-conflict='mine']")
        b.wait_for_selector("#editForm", state="detached")
        self.assertEqual(self.ticket()["body"], "My unsaved <b>text</b>")

    def test_browser_conflict_uses_saved(self):
        _, b = self.conflict()
        b.click("[data-conflict='saved']")
        b.wait_for_selector("#editForm", state="detached")
        self.assertEqual(self.ticket()["body"], "Saved by first window")
        self.assertFalse(self.warns(b))

    def test_browser_owner_edit_and_draft_warnings(self):
        p = self.open()
        forms = [
            (".bb-paper-acts [data-act='toggle-reply']", "#replyForm textarea"),
            (".bb-paper-acts [data-act='toggle-edit']", "#editForm textarea"),
            ("#btnNewTicket", "#inlineFileForm [name='body']"),
            ("#btnNewBay", "#inlineBayForm [name='name']"),
        ]
        self.assertFalse(self.warns(p))
        for opener, field in forms:
            with self.subTest(field=field):
                p.click(opener)
                p.wait_for_selector(field)
                self.assertFalse(self.warns(p))
                p.fill(field, "Owner draft")
                self.assertTrue(self.warns(p))
                self.assertTrue(p.evaluate("window.__rosewoodDirty"))
                if field == "#editForm textarea":
                    p.click("#editForm [type='submit']")
                else:
                    form = field.split(" ")[0]
                    p.locator(f"{form} .bb-form-btns [type='button']").click()
                p.wait_for_selector(field, state="detached")
                self.assertFalse(self.warns(p))
        self.assertEqual(self.ticket()["body"], "Owner draft")


    def test_browser_paused_tile_matches_description(self):
        p = self.ctx.new_page()
        own = Actor(name="owner", owner=True)

        def check(count):
            p.goto(f"{self.origin}/?check={count}#/")
            p.reload()
            p.wait_for_selector(".bb-tiles")
            tile = p.locator(".bb-tile").filter(has=p.locator(".is-hold"))
            self.assertEqual(tile.locator(".bb-tile-count").inner_text(), str(count))
            expected = ("Nothing paused." if count == 0 else
                        f"{count} paused {'ticket' if count == 1 else 'tickets'} across bays.")
            self.assertEqual(tile.locator(".bb-tile-empty").inner_text(), expected)

        check(0)
        self.st.move_lane(own, "CHI", "A", "paused")
        check(1)
        self.st.add_bay(own, "TEA", "Sample Tea")
        self.st.file_ticket(own, "TEA", "Second paused ticket", "IDA")
        self.st.move_lane(own, "TEA", "A", "paused")
        check(2)

# Don't rerun the HTTP tests inside the browser class.
for _name in dir(GuardAndOwnership):
    if _name.startswith("test_"):
        setattr(BrowserDraftsAndConflicts, _name, None)


if __name__ == "__main__":
    unittest.main()
