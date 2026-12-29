"""bugBAY v0.2 message-board threads: posts, screenshots, feed, unread, migration, concurrency.

Every store here is a fresh temporary folder seeded from examples/demo-store (invented demo tickets).
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
DEMO = ROOT / "examples" / "demo-store"
sys.path.insert(0, str(HERE))

from rqpstore import Actor, Conflict, Invalid, Store  # noqa: E402

OWNER = Actor(name="owner", owner=True, source="test")
AUBEL = Actor(name="aubel", source="test")
MIRA = Actor(name="mira", source="test")

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


def cli(store: Path, *args: str, by: str = "aubel") -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(ROOT / "rqp.py"), "--store", str(store), "--by", by, *args],
                          capture_output=True, text=True, encoding="utf-8", timeout=60)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bb-threads-"))
        self.store = self.tmp / "store"
        shutil.copytree(DEMO, self.store)
        self.st = Store(self.store)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def ticket(self, bay="DEMO", code="A"):
        return self.st.find_ticket(bay, code)[1]


class Threads(Base):
    def test_post_kinds_and_reply_to(self):
        self.st.reply(AUBEL, "DEMO", "A", "Reproduced at 860px.", kind="progress")
        self.st.reply(AUBEL, "DEMO", "A", "Wrap or shrink?", to="a", kind="question")
        t = self.st.reply(OWNER, "DEMO", "A", "Shrink it.", to="/c")
        kinds = [(r["code"], r.get("kind", "reply"), r.get("to", "")) for r in t["thread"]]
        self.assertEqual(kinds[1:], [("c", "progress", ""), ("d", "question", "a"), ("e", "reply", "c")])
        self.assertEqual(t["turn"], "owner")  # a question hands the turn to Owner

    def test_reply_to_missing_post_refused(self):
        with self.assertRaises(Invalid):
            self.st.reply(OWNER, "DEMO", "A", "hello", to="zz")

    def test_lane_move_is_a_post(self):
        t = self.st.move_lane(OWNER, "DEMO", "A", "run")
        last = t["thread"][-1]
        self.assertEqual(last["kind"], "lane")
        self.assertEqual((last["lane_from"], last["lane_to"]), ("test", "run"))
        self.assertEqual(t["lane"], "run")
        pub = Store.public_ticket(t)
        self.assertEqual(pub["replies"], 1)  # the demo reply /b; the lane note is not a reply

    def test_screenshot_post_and_first_post(self):
        t = self.st.attach(AUBEL, "DEMO", "A", PNG, "After the fix")
        shot = t["thread"][-1]
        self.assertEqual(shot["kind"], "shot")
        name = shot["shots"][0]
        path, mime = self.st.shot_path("DEMO", "A", name)
        self.assertEqual(path.read_bytes(), PNG)
        self.assertEqual(mime, "image/png")
        t = self.st.attach(OWNER, "DEMO", "A", PNG, on="a")
        self.assertEqual(t["first_shots"], [name])
        with self.assertRaises(Invalid):
            self.st.attach(AUBEL, "DEMO", "A", b"not an image")
        with self.assertRaises(Exception):
            self.st.shot_path("DEMO", "A", "../../bay.yaml")

    def test_feed_newest_first_across_bays(self):
        self.st.reply(AUBEL, "SMPL", "A", "x") if False else None
        self.st.file_ticket(OWNER, "DEMO", "Clock drifts after sleep", "BUG")
        time.sleep(1.05)
        self.st.reply(MIRA, "DEMO", "C", "Is the tint a setting?")
        feed = self.st.feed(50)
        refs = [(p["ref"], p["post"]) for p in feed["posts"]]
        self.assertEqual(refs[0], ("DEMO·C", "b"))
        self.assertIn(("DEMO·D", "a"), refs)
        self.assertTrue(any(r[0].startswith("SMPL") for r in refs))
        ats = [p["at"] for p in feed["posts"]]
        self.assertEqual(ats, sorted(ats, reverse=True))

    def test_unread_and_ack_per_agent(self):
        self.st.reply(AUBEL, "DEMO", "B", "Starting on this.")
        self.st.reply(OWNER, "DEMO", "B", "Thanks, go ahead.")
        u = self.st.unread("aubel")
        refs = {i["ref"]: [p["by"] for p in i["posts"]] for i in u["tickets"]}
        self.assertIn("owner", refs["DEMO·B"])
        self.assertNotIn("aubel", [b for bs in refs.values() for b in bs])
        shown = next(i for i in self.st.unread("aubel")["tickets"] if i["ref"] == "DEMO·B")
        self.st.ack("aubel", "DEMO", "B", shown["ack_posts"])
        refs = {i["ref"] for i in self.st.unread("aubel")["tickets"]}
        self.assertNotIn("DEMO·B", refs)
        # another agent's unread is separate
        self.assertIn("DEMO·B", {i["ref"] for i in self.st.unread("mira")["tickets"]})

    def test_cli_thread_commands(self):
        r = cli(self.store, "post", "DEMO·B", "--text", "Halfway there", "--progress")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Posted progress on DEMO·B as /b", r.stdout)
        r = cli(self.store, "ask", "DEMO·B", "--text", "Which notebook?", "--to", "a")
        self.assertIn("Asked on DEMO·B as /c", r.stdout)
        img = self.tmp / "shot.png"
        img.write_bytes(PNG)
        r = cli(self.store, "attach", "DEMO·B", "--file", str(img), "--text", "See this")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = cli(self.store, "ticket", "show", "DEMO·B")
        self.assertIn("[progress]", r.stdout)
        self.assertIn("[question] (reply to /a)", r.stdout)
        self.assertIn("screenshot: /api/media/DEMO/B/", r.stdout)
        r = cli(self.store, "unread", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        json.loads(r.stdout)
        r = cli(self.store, "ack", "DEMO·B")
        self.assertIn("Acknowledged DEMO·B for aubel", r.stdout)
        r = cli(self.store, "feed", "--limit", "3")
        self.assertEqual(r.returncode, 0, r.stderr)


class Migration(Base):
    def test_v010_ticket_opens_unchanged(self):
        path = next(self.store.glob("DEMO-*.bay")) / "A.ticket"
        before = path.read_bytes()
        t = self.ticket()
        self.assertEqual(t["body"].split("\n")[0], "Export button clips on narrow windows")
        self.assertEqual([(r["code"], r["by"], r["text"]) for r in t["thread"]],
                         [("b", "dev-bot", "Clamped the toolbar gap and tested down to 760px.")])
        self.assertEqual(path.read_bytes(), before)  # reading never rewrites
        posts = self.st.posts_of(t)
        self.assertEqual(posts[0]["post"], "a")
        self.assertEqual(posts[0]["kind"], "request")

    def test_v010_ticket_keeps_its_words_after_a_v02_reply(self):
        self.st.reply(OWNER, "DEMO", "A", "Still clips for me.", to="b")
        t = self.ticket()
        self.assertEqual(t["thread"][0]["text"], "Clamped the toolbar gap and tested down to 760px.")
        self.assertEqual(t["thread"][1]["code"], "c")
        self.assertIn("overlaps the margin", t["body"])

    def test_hand_added_post_fields_survive_a_save(self):
        path = next(self.store.glob("DEMO-*.bay")) / "A.ticket"
        path.write_text(path.read_text() + "  mood: curious\n", encoding="utf-8")
        self.st.reply(OWNER, "DEMO", "A", "Noted.")
        self.assertIn("mood: curious", path.read_text())


class Concurrency(Base):
    def test_parallel_cli_processes_both_survive(self):
        procs = [subprocess.Popen([sys.executable, str(ROOT / "rqp.py"), "--store", str(self.store),
                                   "--by", f"bot{i}", "reply", "DEMO·B", "--text", f"post from bot{i}"],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) for i in range(8)]
        for p in procs:
            out, err = p.communicate(timeout=60)
            self.assertEqual(p.returncode, 0, err)
        texts = sorted(r["text"] for r in self.ticket(code="B")["thread"])
        self.assertEqual(texts, sorted(f"post from bot{i}" for i in range(8)))
        codes = [r["code"] for r in self.ticket(code="B")["thread"]]
        self.assertEqual(len(codes), len(set(codes)))

    def test_owner_reply_and_agent_lane_move_both_survive(self):
        self.st.move_lane(OWNER, "DEMO", "B", "run")
        stale = self.ticket(code="B")["etag"]
        time.sleep(0.01)
        results = {}

        def owner():
            results["o"] = Store(self.store).reply(OWNER, "DEMO", "B", "Owner note", expect_etag=stale)

        def agent():
            results["a"] = Store(self.store).move_lane(AUBEL, "DEMO", "B", "test", expect_etag=stale)

        ts = [threading.Thread(target=owner), threading.Thread(target=agent)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        t = self.ticket(code="B")
        self.assertEqual(t["lane"], "test")
        texts = [r["text"] for r in t["thread"]]
        self.assertIn("Owner note", texts)
        self.assertTrue(any(r.get("kind") == "lane" and r["lane_to"] == "test" for r in t["thread"]))

    def test_edit_still_refuses_stale(self):
        old = self.ticket(code="B")["etag"]
        time.sleep(0.01)
        self.st.reply(OWNER, "DEMO", "B", "newer")
        with self.assertRaises(Conflict):
            self.st.edit(OWNER, "DEMO", "B", body="stale edit", expect_etag=old)


if __name__ == "__main__":
    unittest.main()
