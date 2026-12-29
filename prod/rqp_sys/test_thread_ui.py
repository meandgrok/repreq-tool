"""Browser checks for replies to individual posts and matching thread labels."""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import unittest
import urllib.request

from test_threads_v02 import AUBEL, HERE, OWNER, Base
from rqpstore import Actor

try:
    from playwright.sync_api import sync_playwright
    HAVE_PW = True
except ImportError:
    HAVE_PW = False


@unittest.skipUnless(HAVE_PW, "Playwright is not installed")
class ThreadUI(Base):
    def setUp(self):
        super().setUp()
        lane_ticket = self.st.file_ticket(OWNER, "DEMO", "Only lane moves here", "IDA")
        self.lane_code = lane_ticket["code"]
        self.st.move_lane(OWNER, "DEMO", self.lane_code, "run")
        self.st.move_lane(OWNER, "DEMO", self.lane_code, "test")
        self.st.reply(AUBEL, "DEMO", "A", "Which side should Export use?", kind="question")
        self.st.move_lane(OWNER, "DEMO", "A", "run")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.origin = f"http://127.0.0.1:{port}"
        env = dict(os.environ, REPREQ_STORE=str(self.store), REPREQ_PORT=str(port), REPREQ_HOST="127.0.0.1")
        self.proc = subprocess.Popen([sys.executable, str(HERE / "server.py")], env=env,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(self.stop)
        for _ in range(100):
            try:
                urllib.request.urlopen(self.origin + "/api/health", timeout=1).close()
                break
            except OSError:
                time.sleep(.05)
        self.pw = sync_playwright().start()
        self.addCleanup(self.pw.stop)
        self.browser = self.pw.chromium.launch()
        self.addCleanup(self.browser.close)
        self.errors = []

    def stop(self):
        self.proc.terminate()
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()

    def page(self, phone=False):
        ctx = self.browser.new_context(viewport={"width": 390, "height": 844} if phone else {"width": 1180, "height": 718},
                                       is_mobile=phone, has_touch=phone,
                                       permissions=["clipboard-read", "clipboard-write"])
        self.addCleanup(ctx.close)
        page = ctx.new_page()
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        page.route("http://127.0.0.1:43170/**", lambda route: route.fulfill(status=200, body="", content_type="text/css"))
        return page

    def open_phone(self, page, code="A"):
        page.goto(self.origin + f"/pocket/#/t/DEMO/{code}")
        page.wait_for_selector(".pk-h1")

    def assert_visible_form(self, page, height, top=0):
        rect = page.locator("form.pk-inline-reply").evaluate("""e => {
          const f=e.getBoundingClientRect(), t=e.querySelector('textarea').getBoundingClientRect(),
                s=e.querySelector('[type=submit]').getBoundingClientRect();
          return {top:f.top,bottom:f.bottom,tTop:t.top,tBottom:t.bottom,sTop:s.top,sBottom:s.bottom,
                  left:f.left,right:f.right};
        }""")
        self.assertGreaterEqual(rect["top"], top - 1, rect)
        self.assertLessEqual(rect["bottom"], top + height + 1, rect)
        self.assertGreaterEqual(rect["left"], 0)
        self.assertLessEqual(rect["right"], 390)

    def test_phone_replies_to_specific_posts(self):
        p = self.page(phone=True)
        self.open_phone(p)
        b = p.locator('.pk-slip[data-post="b"] [data-reply-to="b"]')
        b.click()
        self.assertEqual(p.locator('form.pk-inline-reply').get_attribute("data-inline-to"), "b")
        self.assertIn("In reply to /b", p.locator("form.pk-inline-reply label").inner_text())
        p.locator("#pk-inline-text").fill("Keep this draft")
        p.locator('[data-reply-to="a"]').click()
        self.assertEqual(p.locator("#pk-inline-text").input_value(), "")
        p.locator("#pk-inline-text").fill("Answer to the first post")
        p.locator('[data-reply-to="b"]').click()
        self.assertEqual(p.locator("#pk-inline-text").input_value(), "Keep this draft")
        p.locator('[data-reply-to="b"]').click()
        self.assertEqual(p.locator("form.pk-inline-reply").count(), 0)
        p.locator('[data-reply-to="b"]').click()
        self.assertEqual(p.locator("#pk-inline-text").input_value(), "Keep this draft")

        # A failed save keeps the draft; refresh also keeps it.
        p.route("**/api/tickets/DEMO/A/reply", lambda route: route.fulfill(
            status=400, content_type="application/json", body='{"ok":false,"error":"Try again"}'), times=1)
        before = len(self.ticket()["thread"])
        p.locator("form.pk-inline-reply [type=submit]").click()
        p.wait_for_function("document.querySelector('#toast-msg').textContent === 'Try again'")
        self.assertEqual(len(self.ticket()["thread"]), before)
        p.locator("#b-refresh").click()
        p.wait_for_function("document.querySelector('#toast-msg').textContent === 'Up to date'")
        self.assertEqual(p.locator("#pk-inline-text").input_value(), "Keep this draft")

        p.locator("#reply-text").fill("A separate general draft")
        p.locator("form.pk-inline-reply [type=submit]").click()
        p.wait_for_selector(".pk-quote")
        last = self.ticket()["thread"][-1]
        self.assertEqual((last["text"], last["to"]), ("Keep this draft", "b"))
        self.assertIn("In reply to /b", p.locator(".pk-quote").last.inner_text())
        self.assertEqual(p.locator("#reply-text").input_value(), "A separate general draft")

        p.locator('[data-reply-to="a"]').click()
        self.assertEqual(p.locator("#pk-inline-text").input_value(), "Answer to the first post")
        p.locator("form.pk-inline-reply [type=submit]").click()
        p.wait_for_function("document.querySelectorAll('.pk-quote').length === 2")
        self.assertEqual(self.ticket()["thread"][-1]["to"], "a")

        p.locator('[data-reply-to="c"]').click()
        p.locator("#pk-inline-text").fill("Discard me")
        p.locator("[data-reply-cancel]").click()
        p.locator('[data-reply-to="c"]').click()
        self.assertEqual(p.locator("#pk-inline-text").input_value(), "")
        p.locator("[data-reply-cancel]").click()

        p.locator("#reply [type=submit]").click()
        p.wait_for_function("document.querySelector('#toast-msg').textContent === 'Reply sent'")
        last = self.ticket()["thread"][-1]
        self.assertEqual(last["text"], "A separate general draft")
        self.assertFalse(last.get("to"))
        p.wait_for_function("document.querySelector('#reply-text').value === ''")

        self.st.seal(OWNER, "DEMO", "A")
        p.reload()
        p.wait_for_selector(".pk-h1")
        self.assertEqual(p.locator("[data-reply-to]").count(), 0)
        self.assertEqual(self.errors, [])

    def test_phone_inline_reply_above_keyboard(self):
        p = self.page(phone=True)
        self.open_phone(p)
        p.locator('[data-reply-to="c"]').click()
        p.locator('#pk-inline-text').fill(chr(10).join(['One line', 'Two lines', 'Three lines']))
        for height in (506, 422):
            p.set_viewport_size({"width": 390, "height": height})
            p.wait_for_timeout(250)
            self.assert_visible_form(p, height)
        p.set_viewport_size({"width": 390, "height": 844})
        for height in (506, 422):
            p.evaluate("""h => {
              Object.defineProperty(window.visualViewport, 'height', {configurable:true, get:()=>h});
              window.visualViewport.dispatchEvent(new Event('resize'));
            }""", height)
            p.locator("#pk-inline-text").focus()
            p.wait_for_timeout(250)
            self.assert_visible_form(p, height)
        self.assertEqual(self.errors, [])


    def test_matching_post_counts(self):
        d, p = self.page(), self.page(phone=True)
        self.st.file_ticket(OWNER, "DEMO", "No replies at all", "IDA")
        codes = [self.lane_code, "A"]
        rows = self.st.find_bay("DEMO")["tickets"]
        codes.append(next(t["code"] for t in rows if t["body"] == "No replies at all"))
        for code in codes:
            d.goto(self.origin + f"/#/bay/DEMO/{code}")
            p.goto(self.origin + f"/pocket/#/t/DEMO/{code}")
            n = 1 + sum(1 for r in self.ticket(code=code)["thread"] if r.get("kind") != "lane")
            want = f"Thread · {n} " + ("post" if n == 1 else "posts")
            d.wait_for_function("([w, c]) => document.querySelector('.bb-board-head') && document.querySelector('.bb-board-head').textContent.trim() === w && document.querySelector('#winTitle').textContent.endsWith('DEMO·' + c)", arg=[want, code])
            p.wait_for_function("([w, c]) => document.querySelector('.pk-thread h2') && document.querySelector('.pk-thread h2').textContent.trim() === w && document.querySelector('.pk-tbar .pk-ref').textContent === 'DEMO·' + c", arg=[want, code])
            self.assertEqual(d.locator(".bb-board-head").inner_text().lower(), p.locator(".pk-thread h2").inner_text().lower())
        self.assertEqual(self.errors, [])

    def test_lane_notes_wrap_and_show_codes(self):
        self.st.move_lane(Actor(name="a-very-long-agent-name-for-testing-wrap", owner=False), "DEMO", "A", "test")
        for width in (1180, 900):
            d = self.page()
            d.set_viewport_size({"width": width, "height": 718})
            d.goto(self.origin + "/#/bay/DEMO/A")
            d.wait_for_selector(".bb-lane-note")
            notes = d.locator(".bb-lane-note")
            self.assertEqual(notes.count(), 2)
            for i in range(notes.count()):
                data = notes.nth(i).evaluate("""e => {
                  const r=e.getBoundingClientRect(), icon=e.querySelector('svg').getBoundingClientRect(),
                    text=e.children[1], t=text.getBoundingClientRect(),
                    range=document.createRange(); range.selectNodeContents(text);
                    const first=range.getClientRects()[0];
                  return {left:r.left,right:r.right,iconRight:icon.right,iconTop:icon.top,iconBottom:icon.bottom,
                    textLeft:t.left,textRight:t.right,firstTop:first.top,firstBottom:first.bottom,
                    overflow:e.scrollWidth>e.clientWidth,code:e.querySelector('.bb-post-code').textContent,
                    post:e.dataset.post};
                }""")
                self.assertEqual(data["code"], "/" + data["post"])
                self.assertLessEqual(data["iconRight"], data["textLeft"])
                self.assertLess(data["iconTop"], data["firstBottom"])
                self.assertGreater(data["iconBottom"], data["firstTop"])
                self.assertFalse(data["overflow"], data)
        p = self.page(phone=True)
        self.open_phone(p)
        self.assertIn("/d", p.locator('.pk-lane-note[data-post="d"]').inner_text())
        self.assertEqual(self.errors, [])

    def test_post_context_menu_and_version(self):
        import json
        d, p = self.page(), self.page(phone=True)
        d.goto(self.origin + "/#/bay/DEMO/A")
        d.wait_for_selector("#post-c")
        menu = d.locator("#menu")

        d.locator("#post-c .bb-post-body").click(button="right")
        self.assertEqual([x.strip() for x in menu.locator("[role=menuitem]").all_inner_texts()],
                         ["Reply", "Copy text", "Copy post code"])
        style = menu.locator("[role=menuitem]").first.evaluate(
            "e => ({h:e.getBoundingClientRect().height, fs:parseFloat(getComputedStyle(e).fontSize), icons:e.querySelectorAll('svg').length})")
        self.assertAlmostEqual(style["h"], 27, delta=1.5)
        self.assertEqual(style["icons"], 1)
        menu.get_by_role("menuitem", name="Copy text").click()
        self.assertEqual(d.evaluate("navigator.clipboard.readText()"), "Which side should Export use?")

        d.locator("#post-c .bb-post-body").click(button="right")
        menu.get_by_role("menuitem", name="Copy post code").click()
        d.wait_for_function("document.querySelector('#toast').textContent.includes('DEMO·A/c')")
        self.assertEqual(d.evaluate("navigator.clipboard.readText()"), "DEMO·A/c")

        d.locator("#post-c .bb-post-body").click(button="right")
        menu.get_by_role("menuitem", name="Reply").click()
        form = d.locator("#post-c form[data-reply-form]")
        form.locator("textarea").fill("Draft for c")
        # Reopening from the menu keeps the draft.
        prevented = form.locator("textarea").evaluate("""e => {
          const ev=new MouseEvent('contextmenu',{bubbles:true,cancelable:true});
          e.dispatchEvent(ev); return ev.defaultPrevented;
        }""")
        self.assertFalse(prevented)
        d.locator("#post-c .bb-post-body").click(button="right")
        menu.get_by_role("menuitem", name="Reply").click()
        self.assertEqual(form.locator("textarea").input_value(), "Draft for c")

        d.locator("#post-d").click(button="right")
        menu.get_by_role("menuitem", name="Reply").click()
        d.wait_for_selector(".bb-lane-reply textarea")
        d.locator("#post-a .bb-headline").click(button="right")
        menu.get_by_role("menuitem", name="Copy post code").click()
        d.wait_for_function("document.querySelector('#toast').textContent.includes('DEMO·A/a')")
        self.assertEqual(d.evaluate("navigator.clipboard.readText()"), "DEMO·A/a")

        self.st.seal(OWNER, "DEMO", "A")
        d.reload()
        d.wait_for_selector("#post-c")
        d.locator("#post-c .bb-post-body").click(button="right")
        self.assertEqual([x.strip() for x in menu.locator("[role=menuitem]").all_inner_texts()],
                         ["Copy text", "Copy post code"])
        d.keyboard.press("Escape")

        version = json.loads((HERE.parent.parent / "rom.manifest").read_text())["version"]
        d.wait_for_function("document.querySelector('.rw-rail-foot .bb-version').textContent.includes('v')")
        self.assertEqual(d.locator(".rw-rail-foot .bb-version").inner_text(), "bugBAY v" + version)
        self.open_phone(p)
        p.wait_for_function("document.querySelector('#pk-version').textContent.includes('v')")
        self.assertEqual(p.locator("#pk-version").inner_text(), "bugBAY v" + version)
        health = json.load(urllib.request.urlopen(self.origin + "/api/health"))
        self.assertEqual(health["version"], version)
        self.assertEqual(self.errors, [])

if __name__ == "__main__":
    unittest.main()
