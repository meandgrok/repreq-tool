"""Exact-post acknowledgements: same-second replies, delivery between read and ack, old stores."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

from test_threads_v02 import AUBEL, HERE, OWNER, Base, cli
import rqpstore as rs

STAMP = 1798588800


class ExactUnread(Base):
    def setUp(self):
        super().setUp()
        self.clock = mock.patch.object(rs, "now", return_value=STAMP)
        self.clock.start()
        self.addCleanup(self.clock.stop)

    def unread(self, who="aubel"):
        for item in self.st.unread(who)["tickets"]:
            if item["ref"] == "DEMO·B":
                return item
        return None

    def codes(self, who="aubel"):
        item = self.unread(who)
        return [p["post"] for p in item["posts"]] if item else []

    def runcli(self, *args, by="aubel"):
        r = cli(self.store, *args, by=by)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def test_many_same_second_rounds_exact_posts(self):
        first = self.unread()
        self.st.ack("aubel", "DEMO", "B", first["ack_posts"])
        for n in range(60):
            before = self.st.reply(OWNER, "DEMO", "B", f"Question {n}")["thread"][-1]["code"]
            shown = self.unread()
            self.assertEqual([p["post"] for p in shown["posts"]], [before])
            between = self.st.reply(OWNER, "DEMO", "B", f"Wait, change {n}")["thread"][-1]["code"]
            self.st.move_lane(OWNER, "DEMO", "B", "run" if n % 2 == 0 else "discussion")
            result = self.st.ack("aubel", "DEMO", "B", shown["ack_posts"])
            self.assertEqual(result["remaining"], [between])
            self.assertEqual(self.codes(), [between])
            self.st.ack("aubel", "DEMO", "B", [between])
            self.assertEqual(self.codes(), [])
            after = self.st.reply(OWNER, "DEMO", "B", f"After {n}")["thread"][-1]["code"]
            self.assertEqual(self.codes(), [between, after][1:])
            self.st.ack("aubel", "DEMO", "B", after)
        reopened = rs.Store(self.store)
        self.assertFalse([i for i in reopened.unread("aubel")["tickets"] if i["ref"] == "DEMO·B"])
        self.assertIn("c", self.codes("mira"))

    def test_bare_ack_only_uses_remembered_delivery(self):
        self.assertEqual(cli(self.store, "ack", "DEMO·B").returncode, 1)
        with self.assertRaises(rs.Invalid):
            self.st.ack("aubel", "DEMO", "B")
        for n in range(40):
            shown = self.st.unread("aubel", remember=True)
            seen = next(i for i in shown["tickets"] if i["ref"] == "DEMO·B")
            seen_codes = [p["post"] for p in seen["posts"]]
            missed = self.st.reply(OWNER, "DEMO", "B", f"Incoming {n}")["thread"][-1]["code"]
            # Another reader seeing it must not make it seen for aubel.
            self.st.unread("mira", remember=True)
            result = self.st.ack("aubel", "DEMO", "B", explicit=False)
            self.assertEqual(result["posts"], seen_codes)
            self.assertEqual(self.codes(), [missed])

    def test_cli_unread_and_ticket_show(self):
        u = json.loads(self.runcli("unread", "--json").stdout)
        item = next(i for i in u["tickets"] if i["ref"] == "DEMO·B")
        self.assertEqual(item["ack_posts"], "a")
        self.st.reply(OWNER, "DEMO", "B", "Between unread and ack")
        r = self.runcli("ack", "DEMO·B")
        self.assertIn("Still unread: /b", r.stdout)
        self.assertEqual(self.codes(), ["b"])

        # The owner window and anonymous reads do not deliver posts to another reader.
        self.runcli("ticket", "show", "DEMO·B", by="")
        self.runcli("ticket", "show", "DEMO·B")
        self.st.reply(OWNER, "DEMO", "B", "Between ticket show and ack")
        self.runcli("ack", "DEMO·B")
        self.assertEqual(self.codes(), ["c"])
        text = self.runcli("unread").stdout
        self.assertIn("ack DEMO·B --posts c --for aubel", text)
        self.st.reply(OWNER, "DEMO", "B", "Still later")
        self.runcli("ack", "DEMO·B", "--posts", "/c")
        self.assertEqual(self.codes(), ["d"])

        path = self.store / "reads.yaml"
        before = path.read_bytes()
        bad = cli(self.store, "ack", "DEMO·B", "--posts", "d,zz")
        self.assertEqual(bad.returncode, 1)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.codes(), ["d"])

    def test_legacy_020_and_010_stores(self):
        # 0.1.0 has no reads.yaml.
        reads = self.store / "reads.yaml"
        self.assertFalse(reads.exists())
        tickets = {p: p.read_bytes() for p in self.store.glob("*.bay/*.ticket")}
        self.assertIn("b", [p["post"] for i in self.st.unread("aubel")["tickets"]
                            if i["ref"] == "DEMO·A" for p in i["posts"]])
        self.assertFalse(reads.exists())

        with mock.patch.object(rs, "now", return_value=STAMP - 10):
            self.st.reply(OWNER, "DEMO", "B", "Read earlier")
        self.st.reply(OWNER, "DEMO", "B", "Lost in the same second")
        with mock.patch.object(rs, "now", return_value=STAMP + 10):
            self.st.reply(OWNER, "DEMO", "B", "Later reply")
        stamp = rs.to_stamp(STAMP)
        reads.write_text(rs.dump({"aubel": {"DEMO·B": stamp, "DEMO·A": stamp},
                                  "mira": {"DEMO·B": stamp}}), encoding="utf-8")
        before = reads.read_bytes()
        self.assertEqual(self.codes(), ["c", "d"])
        self.assertEqual(reads.read_bytes(), before)  # conversion happens only on ack
        self.st.ack("aubel", "DEMO", "B", "c")
        saved = rs.parse_yaml(reads.read_text())
        self.assertEqual(saved["aubel"]["DEMO·B"], {"posts": ["a", "b", "c"]})
        self.assertEqual(saved["aubel"]["DEMO·A"], stamp)
        self.assertEqual(saved["mira"]["DEMO·B"], stamp)
        self.assertEqual(self.codes(), ["d"])
        # Clock moving backwards must not hide a new post.
        with mock.patch.object(rs, "now", return_value=STAMP - 100):
            self.st.reply(OWNER, "DEMO", "B", "Clock went backwards")
        self.assertEqual(self.codes(), ["d", "e"])
        for p, raw in tickets.items():
            if p != next(self.store.glob("DEMO-*.bay")) / "B.ticket":
                self.assertEqual(p.read_bytes(), raw)

    def test_post_codes_that_look_like_yaml_booleans(self):
        for n in range(30):
            self.st.reply(OWNER, "DEMO", "B", f"Post {n}")
        codes = self.codes()
        self.assertIn("n", codes)
        self.assertIn("y", codes)
        self.st.unread("aubel", remember=True)
        self.st.ack("aubel", "DEMO", "B", explicit=False)
        self.assertEqual(self.codes(), [])

    def test_concurrent_reply_and_ack(self):
        for n in range(30):
            item = self.st.unread("aubel", remember=True)
            b = threading.Barrier(2)
            made = []

            def reply():
                b.wait()
                t = rs.Store(self.store).reply(OWNER, "DEMO", "B", f"Concurrent {n}")
                made.append(t["thread"][-1]["code"])

            th = threading.Thread(target=reply)
            th.start()
            b.wait()
            rs.Store(self.store).ack("aubel", "DEMO", "B", explicit=False)
            th.join()
            self.assertEqual(self.codes(), made)

    def test_http_server(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        env = dict(os.environ, REPREQ_STORE=str(self.store), REPREQ_PORT=str(port), REPREQ_HOST="127.0.0.1")
        proc = subprocess.Popen([sys.executable, str(HERE / "server.py")], env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (proc.terminate(), proc.wait(timeout=10)))
        origin = f"http://127.0.0.1:{port}"
        for _ in range(100):
            try:
                urllib.request.urlopen(origin + "/api/health", timeout=1).close()
                break
            except OSError:
                time.sleep(0.05)

        def run(*args, check=True):
            e = {k: v for k, v in os.environ.items() if k not in ("REPREQ_STORE", "REPREQ_BY", "MYPI_ROOT")}
            r = subprocess.run([sys.executable, str(HERE.parent.parent / "rqp.py"), "--port", str(port),
                                "--by", "aubel", *args], capture_output=True, text=True, env=e, timeout=30)
            if check:
                self.assertEqual(r.returncode, 0, r.stderr)
            return r

        run("ticket", "show", "DEMO·B")
        self.st.reply(OWNER, "DEMO", "B", "Arrived after reading")
        run("ack", "DEMO·B")
        self.assertEqual(self.codes(), ["b"])
        req = urllib.request.Request(origin + "/api/tickets/DEMO/B/ack",
                                     data=json.dumps({"for": "aubel"}).encode(),
                                     headers={"Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(caught.exception.code, 400)
        self.assertEqual(self.codes(), ["b"])
        run("ack", "DEMO·B", "--posts", "b")
        self.assertEqual(self.codes(), [])


if __name__ == "__main__":
    unittest.main()
