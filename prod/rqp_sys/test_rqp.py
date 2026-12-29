"""REPREQ tests. Scratch stores only (tempfile); never touches .mypi/data.

    python -m unittest test_rqp -v      (or: python -m pytest test_rqp.py)
"""
from __future__ import annotations

import datetime as dt
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import rqpstore as rs  # noqa: E402
from rqpstore import Actor, Conflict, Invalid, NotFound, Refused, Store  # noqa: E402
import rqp  # noqa: E402

OWNER = Actor(name="owner", owner=True, source="test")
ASKED = Actor(name="dev", owner_asked=True, source="test")
AGENT = Actor(name="dev", source="test")
AUDITOR = Actor(name="auditor", source="test")
QA_OK = Actor(name="qa", qa_confirmed=True, source="test")


class Scratch(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="rqp-test-")
        self.root = Path(self.tmp.name) / "bb.rqp"
        self.st = Store(self.root)
        self.st.ensure()
        self.st.add_bay(OWNER, "CHI", "Sample Game")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def bay_dir(self, code: str = "CHI") -> Path:
        return next(self.root.glob(f"{code}-*.bay"))

    def file(self, body: str = "FAKE ticket", actor: Actor = AUDITOR, kind: str = "BUG") -> dict:
        return self.st.file_ticket(actor, "CHI", body, kind)


class Codes(unittest.TestCase):
    def test_letter_runs_round_trip(self):
        for n in range(1, 3000):
            self.assertEqual(rs.code_to_n(rs.n_to_code(n)), n)
        self.assertEqual([rs.n_to_code(n) for n in (1, 26, 27, 28, 52, 53, 702, 703)],
                         ["A", "Z", "AA", "AB", "AZ", "BA", "ZZ", "AAA"])

    def test_reply_codes_start_at_b(self):
        self.assertEqual([rs.reply_code(i) for i in (0, 1, 24, 25)], ["b", "c", "z", "aa"])

    def test_loose_refs(self):
        for text in ("CHI·A", "chi-a", "CHI A", "chi.ab", " CHI:AB "):
            self.assertEqual(rs.parse_ref(text)[0], "CHI")
        with self.assertRaises(Invalid):
            rs.parse_ref("CHI-12")


class Bays(Scratch):
    def test_new_bay_needs_owner(self):
        with self.assertRaises(Refused):
            self.st.add_bay(AGENT, "GTD", "GTD")
        self.st.add_bay(ASKED, "GTD", "GTD")
        self.assertEqual([b["code"] for b in self.st.desk()["bays"]], ["CHI", "GTD"])

    def test_bay_code_rules(self):
        with self.assertRaises(Invalid):
            self.st.add_bay(OWNER, "CHI", "again")
        for bad in ("C", "CHIPS", "C1", "chi!"):
            with self.assertRaises(Invalid):
                self.st.add_bay(OWNER, bad, "x")

    def test_folder_name_and_empty(self):
        self.assertEqual(self.bay_dir().name, "CHI-sample-game.bay")
        self.assertEqual(self.st.find_bay("CHI")["tickets"], [])

    def test_status_needs_owner_and_back_shelf(self):
        with self.assertRaises(Refused):
            self.st.set_bay(AGENT, "CHI", status="shelved")
        self.file()
        self.st.set_bay(OWNER, "CHI", status="shelved")
        desk = self.st.desk()
        self.assertEqual(desk["bays"][0]["shelf"], "back")
        self.assertEqual(desk["tiles"]["talking"], [])  # back-shelf bays stay off the tiles


class Tickets(Scratch):
    def test_new_tickets_land_in_discussion_with_letter_codes(self):
        refs = [self.file(f"FAKE {i}")["ref"] for i in range(3)]
        self.assertEqual(refs, ["CHI·A", "CHI·B", "CHI·C"])
        self.assertTrue(all(t["lane"] == "discussion" for t in self.st.find_bay("CHI")["tickets"]))

    def test_after_z_comes_aa(self):
        for i in range(27):
            last = self.file(f"FAKE {i}")
        self.assertEqual(last["code"], "AA")

    def test_never_renumbered_or_reused(self):
        self.file("FAKE a"), self.file("FAKE b"), self.file("FAKE c")
        self.st.trash(OWNER, "CHI", "C")
        self.st.trash(OWNER, "CHI", "A")
        self.assertEqual([t["code"] for t in self.st.find_bay("CHI")["tickets"]], ["B"])
        self.assertEqual(self.file("FAKE d")["code"], "D")
        with self.assertRaises(NotFound):
            self.st.find_ticket("CHI", "A")

    def test_yaml_boolean_looking_codes_survive(self):
        for i in range(25):  # N (14) and Y (25) read as booleans if unquoted
            self.file(f"FAKE {i}")
        row = self.st.find_bay("CHI")
        codes = [t["code"] for t in row["tickets"]]
        self.assertIn("N", codes)
        self.assertIn("Y", codes)
        self.assertEqual(row["_order"], codes)

    def test_reply_letters(self):
        self.file()
        self.st.reply(AGENT, "CHI", "A", "FAKE one")
        t = self.st.reply(OWNER, "CHI", "A", "FAKE two")
        self.assertEqual([r["code"] for r in t["thread"]], ["b", "c"])
        self.assertEqual([r["by"] for r in t["thread"]], ["dev", "owner"])

    def test_provenance(self):
        t = self.st.file_ticket(Actor(name="auditor", source="chat"), "CHI", "FAKE", "BUG")
        self.assertEqual((t["added_by"], t["source"]), ("auditor", "chat"))


class Permissions(Scratch):
    def test_agent_lane_rules(self):
        self.file()
        with self.assertRaises(Refused):
            self.st.move_lane(AGENT, "CHI", "A", "run")
        self.st.move_lane(ASKED, "CHI", "A", "run")
        self.assertEqual(self.st.move_lane(AGENT, "CHI", "A", "test")["lane"], "test")
        with self.assertRaises(Refused):
            self.st.move_lane(AGENT, "CHI", "A", "closed")
        self.assertEqual(self.st.move_lane(OWNER, "CHI", "A", "closed")["lane"], "closed")

    def test_gated_verbs(self):
        self.file()
        for fn in (lambda a: self.st.seal(a, "CHI", "A"),
                   lambda a: self.st.set_priority(a, "CHI", "A", "High"),
                   lambda a: self.st.trash(a, "CHI", "A")):
            with self.assertRaises(Refused):
                fn(AGENT)
        self.st.set_priority(ASKED, "CHI", "A", "High")
        t = self.st.seal(OWNER, "CHI", "A")
        self.assertEqual(t["seal"]["note"], "AGREED")
        with self.assertRaises(Refused):
            self.st.reopen(AGENT, "CHI", "A")

    def test_sealed_ticket_takes_no_replies(self):
        self.file()
        self.st.seal(OWNER, "CHI", "A")
        with self.assertRaises(Refused):
            self.st.reply(AGENT, "CHI", "A", "FAKE")
        self.st.reopen(OWNER, "CHI", "A")
        self.st.reply(AGENT, "CHI", "A", "FAKE")

    def test_keep_her_words(self):
        self.file("FAKE hers", actor=OWNER)
        with self.assertRaises(Refused):
            self.st.edit(AGENT, "CHI", "A", body="rewritten")
        self.file("FAKE mine", actor=AGENT)
        self.assertEqual(self.st.edit(AGENT, "CHI", "B", body="FAKE mine, fixed")["body"], "FAKE mine, fixed")


class SafeWrites(Scratch):
    def test_stale_save_refused(self):
        self.file()
        _, t = self.st.find_ticket("CHI", "A")
        path = t["_path"]
        time.sleep(0.01)
        path.write_text(path.read_text() + "# hand edit\n")
        t["body"] = "clobber"
        with self.assertRaises(Conflict):
            self.st.save_ticket(t)
        self.assertIn("# hand edit", path.read_text())

    def test_stale_etag_refused(self):
        self.file()
        old = self.st.find_ticket("CHI", "A")[1]["etag"]
        time.sleep(0.01)
        self.st.reply(AGENT, "CHI", "A", "FAKE newer")
        # v0.2: a reply only adds a post, so one written from a stale page is still kept,
        # on top of the newer reply. Neither side is lost.
        self.st.reply(AGENT, "CHI", "A", "FAKE from a stale page", expect_etag=old)
        texts = [r["text"] for r in self.st.find_ticket("CHI", "A")[1]["thread"]]
        self.assertEqual(texts, ["FAKE newer", "FAKE from a stale page"])

    def test_broken_file_skipped_and_untouched(self):
        self.file()
        broken = self.bay_dir() / "B.ticket"
        junk = b"body: [unclosed\n  : : :\n"
        broken.write_bytes(junk)
        row = self.st.find_bay("CHI")
        self.assertEqual([t["code"] for t in row["tickets"]], ["A"])
        self.assertTrue(any("B.ticket did not parse" in w for w in row["_warnings"]))
        self.assertEqual(self.file("FAKE next")["code"], "C")  # B is taken on disk, so it steps past
        self.assertEqual(broken.read_bytes(), junk)

    def test_crlf_kept_and_no_bom(self):
        self.file()
        path = self.bay_dir() / "A.ticket"
        path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes().replace(b"\n", b"\r\n"))
        self.st.reply(AGENT, "CHI", "A", "FAKE")
        raw = path.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
        self.assertIn(b"\r\n", raw)
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))

    def test_hand_added_keys_kept(self):
        self.file()
        path = self.bay_dir() / "A.ticket"
        path.write_text(path.read_text() + "owner_note: keep me\n")
        self.st.reply(AGENT, "CHI", "A", "FAKE")
        self.assertIn("owner_note: keep me", path.read_text())

    def test_no_tmp_files_left(self):
        for i in range(5):
            self.file(f"FAKE {i}")
            self.st.reply(AGENT, "CHI", rs.n_to_code(i + 1), "FAKE")
        self.assertEqual(list(self.root.rglob("*.tmp")), [])

    def test_two_writers_never_share_a_code(self):
        other = Store(self.root)  # its own lock, like a second process
        made: list[str] = []
        errors: list[Exception] = []

        def run(st: Store, n: int) -> None:
            for i in range(n):
                try:
                    made.append(st.file_ticket(AUDITOR, "CHI", f"FAKE {i}", "BUG")["code"])
                except Conflict as e:  # allowed: caller retries
                    errors.append(e)
        threads = [threading.Thread(target=run, args=(s, 10)) for s in (self.st, other, self.st, other)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(len(made), len(set(made)))
        on_disk = sorted(p.stem for p in self.bay_dir().glob("*.ticket"))
        self.assertEqual(sorted(made), sorted(c for c in on_disk if c in made))
        self.assertEqual(len(self.st.find_bay("CHI")["tickets"]), len(on_disk))


class Turns(Scratch):
    """RQP·S: the turn field, its defaults, and that it never moves a lane or a seal."""

    QA = Actor(name="ROM tester", source="test")

    def test_filing_sets_the_first_turn(self):
        self.assertEqual(self.st.file_ticket(AGENT, "CHI", "FAKE slice")["turn"], "owner")
        self.assertEqual(self.st.file_ticket(self.QA, "CHI", "FAKE finding")["turn"], "dev")
        self.assertEqual(self.st.file_ticket(OWNER, "CHI", "FAKE ask")["turn"], "dev")
        self.assertEqual(self.st.file_ticket(AUDITOR, "CHI", "FAKE audit")["turn"], "dev")

    def test_notes_hand_the_turn_over_in_talking_only(self):
        t = self.file("FAKE talk")
        c = t["code"]
        self.assertEqual(self.st.reply(AGENT, "CHI", c, "answer")["turn"], "owner")
        self.assertEqual(self.st.reply(OWNER, "CHI", c, "ok")["turn"], "dev")
        self.assertEqual(self.st.reply(self.QA, "CHI", c, "note")["turn"], "dev")  # QA sets it by hand
        self.assertEqual(self.st.reply(self.QA, "CHI", c, "fail", turn="dev")["turn"], "dev")
        self.assertEqual(self.st.reply(AGENT, "CHI", c, "x", turn="qa")["turn"], "qa")
        self.st.move_lane(ASKED, "CHI", c, "run")
        self.assertEqual(self.st.reply(AGENT, "CHI", c, "working")["turn"], "")  # not Talking: no hand-over (the move cleared it)
        self.st.set_turn(AGENT, "CHI", c, "qa")
        self.assertEqual(self.st.reply(AGENT, "CHI", c, "still working")["turn"], "qa")
        with self.assertRaises(Invalid):
            self.st.reply(AGENT, "CHI", c, "x", turn="bob")

    def test_run_to_test_hands_it_to_qa_and_other_moves_do_not(self):
        c = self.file("FAKE ship")["code"]
        self.st.move_lane(ASKED, "CHI", c, "run")
        self.st.set_turn(AGENT, "CHI", c, "dev")
        t = self.st.move_lane(AGENT, "CHI", c, "test")
        self.assertEqual((t["lane"], t["turn"]), ("test", "qa"))
        t = self.st.move_lane(ASKED, "CHI", c, "run")  # any other move drops the old turn: the lane reads again
        self.assertEqual((t["lane"], t["turn"], self.st.public_ticket(t)["turn_now"]), ("run", "", "dev"))

    def test_anyone_can_set_a_turn_but_seal_stays_owners(self):
        c = self.file("FAKE set")["code"]
        self.assertEqual(self.st.set_turn(self.QA, "CHI", c, "ROM tester")["turn"], "qa")
        with self.assertRaises(Invalid):
            self.st.set_turn(AGENT, "CHI", c, "nobody")
        with self.assertRaises(Refused):
            self.st.seal(AGENT, "CHI", c)
        self.st.seal(OWNER, "CHI", c)
        with self.assertRaises(Refused):
            self.st.set_turn(AGENT, "CHI", c, "owner")
        self.assertEqual(self.st.public_ticket(self.st.find_ticket("CHI", c)[1])["turn_now"], "")

    def test_effective_turn_and_buckets(self):
        a = self.file("FAKE legacy test")["code"]
        self.st.move_lane(ASKED, "CHI", a, "test")
        self.st.set_turn(OWNER, "CHI", a, "qa")
        b = self.file("FAKE talk for owner")["code"]
        self.st.set_turn(AGENT, "CHI", b, "owner")
        c = self.file("FAKE talk for dev")["code"]
        d = self.file("FAKE paused")["code"]
        self.st.move_lane(ASKED, "CHI", d, "paused")
        tiles = self.st.desk()["tiles"]
        self.assertEqual([i["code"] for i in tiles["your_turn"]], [b])
        self.assertEqual([i["code"] for i in tiles["agents_turn"]], [a])
        self.assertEqual([i["code"] for i in tiles["talking"]], [c])
        self.assertEqual(self.st.public_bay(self.st.find_bay("CHI"))["turns"], {"owner": 1, "dev": 1, "qa": 1})
        self.assertEqual([t["code"] for L in self.st.inbox(turn="qa")["lanes"].values() for t in L], [a])
        with self.assertRaises(Invalid):
            self.st.inbox(turn="zed")

    def test_unknown_keys_and_line_endings_survive_a_turn_write(self):
        c = self.file("FAKE keep")["code"]
        path = self.bay_dir() / f"{c}.ticket"
        raw = path.read_bytes().replace(b"\n", b"\r\n") + b"foo_extra: keepme\r\n"
        path.write_bytes(raw)
        self.st.set_turn(AGENT, "CHI", c, "qa")
        out = path.read_bytes()
        self.assertIn(b"foo_extra: keepme", out)
        self.assertIn(b"turn: qa", out)
        self.assertEqual(out.count(b"\n"), out.count(b"\r\n"))
        self.assertFalse(out.startswith(b"\xef\xbb\xbf"))

    def test_untouched_tickets_get_no_turn_key(self):
        c = self.file("FAKE old")["code"]
        path = self.bay_dir() / f"{c}.ticket"
        path.write_bytes(path.read_bytes().replace(b"turn: dev\n", b""))
        self.st.set_priority(OWNER, "CHI", c, "High")
        self.assertNotIn(b"turn:", path.read_bytes())

    def test_cli_turn_verbs(self):
        c = self.file("FAKE cli")["code"]
        base = ["--store", str(self.root), "--by", "dev", "--source", "test", "--no-focus"]
        self.assertEqual(rqp.main(base + ["turn", f"CHI·{c}", "qa"]), 0)
        self.assertEqual(self.st.find_ticket("CHI", c)[1]["turn"], "qa")
        self.assertEqual(rqp.main(base + ["reply", f"CHI·{c}", "--text", "FAKE note", "--turn", "owner"]), 0)
        self.assertEqual(self.st.find_ticket("CHI", c)[1]["turn"], "owner")
        self.assertEqual(rqp.main(base + ["inbox", "--turn", "owner"]), 0)


class Derived(Scratch):
    def test_tiles(self):
        self.file("FAKE talk")
        self.file("FAKE build")
        self.file("FAKE check")
        self.st.move_lane(OWNER, "CHI", "B", "run")
        self.st.move_lane(OWNER, "CHI", "C", "test")
        tiles = self.st.desk()["tiles"]
        self.assertEqual([t["ref"] for t in tiles["talking"]], ["CHI·A"])
        self.assertEqual([t["ref"] for t in tiles["agents_turn"]], ["CHI·B"])
        self.assertEqual([t["ref"] for t in tiles["your_turn"]], ["CHI·C"])

    def test_inbox_and_find(self):
        self.file("FAKE sprite flickers on load")
        self.file("FAKE menu font")
        self.assertEqual(len(self.st.inbox(lane="discussion")["lanes"]["discussion"]), 2)
        self.assertEqual([h["ref"] for h in self.st.find("sprite")], ["CHI·A"])

    def test_follow_rev(self):
        r0 = self.st.read_view()["rev"]
        self.file()
        v = self.st.read_view()
        self.assertGreater(v["rev"], r0)
        self.assertEqual((v["bay"], v["ticket"]), ("CHI", "A"))


class RealSeal(Scratch):
    """RQP·E: sealing is what makes a ticket done; the closed lane alone still waits on her."""

    def your_turn(self) -> list[str]:
        return [t["ref"] for t in self.st.desk()["tiles"]["your_turn"]]

    def test_closed_lane_alone_still_waits_on_the_seal(self):
        self.file()
        self.st.move_lane(OWNER, "CHI", "A", "closed")
        self.assertEqual(self.your_turn(), ["CHI·A"])
        self.assertEqual(self.st.desk()["tiles"]["your_turn"][0]["why"], "seal it")

    def test_seal_leaves_your_turn_and_reopen_undoes_it(self):
        self.file()
        self.st.move_lane(OWNER, "CHI", "A", "test")
        t = self.st.seal(OWNER, "CHI", "A", close=True)
        self.assertTrue(t["sealed"])
        self.assertEqual(t["lane"], "closed")
        self.assertEqual(self.your_turn(), [])
        self.assertEqual(self.st.inbox()["lanes"]["closed"], [])
        bay = Store.public_bay(self.st.find_bay("CHI"))
        self.assertEqual((bay["open"], bay["sealed"]), (0, 1))
        t = self.st.reopen(OWNER, "CHI", "A")
        self.assertFalse(t["sealed"])
        self.assertIsNone(t["seal"])
        self.assertEqual(self.your_turn(), ["CHI·A"])

    def test_plain_seal_keeps_the_lane(self):
        self.file()
        self.st.move_lane(OWNER, "CHI", "A", "test")
        t = self.st.seal(OWNER, "CHI", "A")
        self.assertEqual((t["sealed"], t["lane"]), (True, "test"))
        self.assertEqual(self.your_turn(), [])


    # QA-confirmed seal (Owner, Dec 8 2026): --qa-confirmed is the other way to seal.
    def test_qa_confirmed_seal_records_qa(self):
        self.file()
        t = self.st.seal(QA_OK, "CHI", "A")
        self.assertEqual((t["sealed"], t["seal"]["by"], t["seal"]["note"]), (True, "QA", "QA confirmed"))
        raw = (self.bay_dir() / "A.ticket").read_text(encoding="utf-8")
        self.assertIn("by: QA", raw)
        self.assertIn("note: QA confirmed", raw)
        self.assertEqual(self.your_turn(), [])

    def test_owner_asked_seal_is_unchanged(self):
        self.file()
        t = self.st.seal(ASKED, "CHI", "A")
        self.assertEqual((t["seal"]["by"], t["seal"]["note"]), ("dev (owner asked)", "AGREED"))
        self.st.reopen(OWNER, "CHI", "A")
        t = self.st.seal(OWNER, "CHI", "A")
        self.assertEqual((t["seal"]["by"], t["seal"]["note"]), ("owner", "AGREED"))

    def test_both_flags_keep_the_owner_asked_seal(self):
        self.file()
        both = Actor(name="dev", owner_asked=True, qa_confirmed=True, source="test")
        t = self.st.seal(both, "CHI", "A")
        self.assertEqual((t["seal"]["by"], t["seal"]["note"]), ("dev (owner asked)", "AGREED"))

    def test_qa_confirmed_opens_only_the_seal(self):
        self.file()
        for fn in (lambda: self.st.reopen(QA_OK, "CHI", "A"),
                   lambda: self.st.set_priority(QA_OK, "CHI", "A", "High"),
                   lambda: self.st.trash(QA_OK, "CHI", "A")):
            with self.assertRaises(Refused):
                fn()
        with self.assertRaises(Refused):
            self.st.seal(AGENT, "CHI", "A")

    def test_cli_qa_confirmed_seal(self):
        self.file()
        base = ["--store", str(self.root), "--by", "qa", "--source", "test", "--no-focus"]
        with self.assertRaises(SystemExit) as cm:
            rqp.main(base + ["seal", "CHI·A"])
        self.assertEqual(cm.exception.code, 3)
        self.assertEqual(rqp.main(base + ["seal", "CHI·A", "--qa-confirmed"]), 0)
        seal = self.st.find_ticket("CHI", "A")[1]["seal"]
        self.assertEqual((seal["by"], seal["note"]), ("QA", "QA confirmed"))


class DataRoot(unittest.TestCase):
    def test_resolution(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "mypi.yaml").write_text("root: .mypi\n")
            rom = d / "Maker_BB" / "REPREQ" / "prod" / "rqp_sys"
            rom.mkdir(parents=True)
            old = {k: os.environ.pop(k, None) for k in ("REPREQ_STORE", "MYPI_ROOT")}
            try:
                self.assertEqual(rs.data_root(start=rom / "x.py"), (d / ".mypi" / "data" / "bb.rqp").resolve())
                os.environ["REPREQ_STORE"] = str(d / "elsewhere")
                self.assertEqual(rs.data_root(start=rom / "x.py"), (d / "elsewhere").resolve())
                del os.environ["REPREQ_STORE"]
                (d / "mypi.yaml").unlink()
                with self.assertRaises(FileNotFoundError):
                    rs.data_root(start=rom / "x.py")
            finally:
                for k, v in old.items():
                    if v is not None:
                        os.environ[k] = v


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class Http(Scratch):
    def setUp(self) -> None:
        super().setUp()
        import server
        self.server = server
        server.STORE = self.st
        server.SECRET = ""
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", free_port()), server.Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        super().tearDown()

    def req(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict | bytes]:
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(self.base + path, data=data, method=method,
                                   headers={"Content-Type": "application/json"} if data else {})
        try:
            with urllib.request.urlopen(r, timeout=5) as res:
                raw = res.read()
                code = res.status
        except urllib.error.HTTPError as e:
            raw, code = e.read(), e.code
        try:
            return code, json.loads(raw)
        except ValueError:
            return code, raw

    def test_health_and_static(self):
        code, obj = self.req("GET", "/api/health")
        self.assertEqual((code, obj["sku"]), (200, "bb.rqp"))
        code, raw = self.req("GET", "/")
        self.assertEqual(code, 200)
        self.assertIn(b"bugBAY", raw)
        for bad in ("/rqpstore.py", "/vendor/yaml/__init__.py", "/../server.py", "/%2e%2e/rqp.py"):
            self.assertEqual(self.req("GET", bad)[0], 404, bad)

    def test_ui_is_owner_agents_are_not(self):
        code, obj = self.req("POST", "/api/bays/CHI/tickets", {"body": "FAKE", "kind": "BUG", "by": "auditor"})
        self.assertEqual((code, obj["ticket"]["lane"]), (201, "discussion"))
        self.assertEqual(self.req("POST", "/api/tickets/CHI/A/seal", {"by": "dev"})[0], 403)
        self.assertEqual(self.req("POST", "/api/tickets/CHI/A/seal", {"by": "owner"})[0], 403)  # a name is not her
        self.assertEqual(self.req("POST", "/api/tickets/CHI/A/seal", {"as": "owner"})[0], 200)

    def test_ui_lane_menu_seal_really_seals_and_reopens(self):
        self.req("POST", "/api/bays/CHI/tickets", {"body": "FAKE"})
        self.assertEqual(self.req("POST", "/api/tickets/CHI/A/lane", {"as": "owner", "to": "closed"})[0], 200)
        desk = self.req("GET", "/api/desk")[1]
        self.assertEqual([t["ref"] for t in desk["tiles"]["your_turn"]], ["CHI·A"])
        etag = self.req("GET", "/api/tickets/CHI/A")[1]["ticket"]["etag"]
        code, obj = self.req("POST", "/api/tickets/CHI/A/seal",
                             {"as": "owner", "source": "ui", "note": "AGREED", "close": True, "expect": etag})
        self.assertEqual(code, 200)
        self.assertEqual((obj["ticket"]["sealed"], obj["ticket"]["lane"]), (True, "closed"))
        self.assertEqual(self.req("GET", "/api/desk")[1]["tiles"]["your_turn"], [])
        code, obj = self.req("POST", "/api/tickets/CHI/A/reopen", {"as": "owner"})
        self.assertEqual((code, obj["ticket"]["sealed"]), (200, False))
        desk = self.req("GET", "/api/desk")[1]
        self.assertEqual([t["ref"] for t in desk["tiles"]["your_turn"]], ["CHI·A"])

    def test_stale_page_gets_409(self):
        self.req("POST", "/api/bays/CHI/tickets", {"body": "FAKE"})
        etag = self.req("GET", "/api/tickets/CHI/A")[1]["ticket"]["etag"]
        time.sleep(0.01)
        self.req("POST", "/api/tickets/CHI/A/reply", {"text": "FAKE newer"})
        code, obj = self.req("POST", "/api/tickets/CHI/A/reply", {"text": "FAKE stale", "expect": etag})
        self.assertEqual(code, 200)  # v0.2: replies append, so both survive
        self.assertEqual([r["text"] for r in obj["ticket"]["thread"]], ["FAKE newer", "FAKE stale"])
        # edits still refuse a stale page
        code, obj = self.req("POST", "/api/tickets/CHI/A/edit", {"body": "FAKE stale edit", "expect": etag})
        self.assertEqual(code, 409)

    def test_changes(self):
        rev = self.req("GET", "/api/changes")[1]["rev"]
        self.assertFalse(self.req("GET", f"/api/changes?since={rev}")[1]["changed"])
        self.req("POST", "/api/bays/CHI/tickets", {"body": "FAKE"})
        obj = self.req("GET", f"/api/changes?since={rev}")[1]
        self.assertTrue(obj["changed"])
        self.assertEqual(obj["ticket"], "A")


    def test_pocket_page_and_files(self):
        """RQP_POCKET: /pocket serves only its named files."""
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=5)
        c.request("GET", "/pocket")
        r = c.getresponse(); r.read()
        self.assertEqual((r.status, r.getheader("Location")), (303, "/pocket/"))
        code, raw = self.req("GET", "/pocket/")
        self.assertEqual(code, 200)
        self.assertIn(b'apple-mobile-web-app-title" content="bugBAY"', raw)
        for name, ctype in self.server.POCKET_FILES.items():
            r = urllib.request.urlopen(self.base + "/pocket/" + name, timeout=5)
            self.assertEqual((r.status, r.headers["Content-Type"]), (200, ctype), name)
            self.assertGreater(len(r.read()), 100, name)
        for bad in ("/pocket/../server.py", "/pocket/%2e%2e/rqp.py", "/pocket/nope.js", "/pocket/pocket/app.js",
                    "/pocket/server.py", "/pocket/app.css/x"):
            self.assertEqual(self.req("GET", bad)[0], 404, bad)
        man = json.loads((self.server.POCKET_DIR / "manifest.webmanifest").read_text(encoding="utf-8"))
        self.assertEqual((man["short_name"], man["start_url"], man["display"]), ("bugBAY", "/pocket/", "standalone"))

    def test_pocket_js_has_no_lookbehind(self):
        for name in ("app.js", "md.js"):
            text = (self.server.POCKET_DIR / name).read_text(encoding="utf-8")
            self.assertNotIn("(?<", text, name)

    def test_pocket_everything_open_and_search(self):
        """RQP·M: the pocket page has the everything-open route, a search box on /api/find, and busts its cache."""
        code, raw = self.req("GET", "/pocket/")
        self.assertIn(b'href="#/all"', raw)
        self.assertIn(b"app.js?v=8", raw)
        js = (self.server.POCKET_DIR / "app.js").read_text(encoding="utf-8")
        for needle in ('"#/all"', "/api/find?q=", 'type="search"'):
            self.assertIn(needle, js)
        self.req("POST", "/api/bays/CHI/tickets", {"body": "FAKE find me", "by": "auditor"})
        hits = self.req("GET", "/api/find?q=find+me")[1]["hits"]
        self.assertEqual([h["ref"] for h in hits], ["CHI·A"])
        self.assertIn("bay", hits[0])

    def test_pocket_new_ticket_sheet(self):
        """RQP·N: the phone's new-ticket sheet files through the existing route and lands in Talking."""
        code, raw = self.req("GET", "/pocket/")
        self.assertIn(b'id="b-new"', raw)
        js = (self.server.POCKET_DIR / "app.js").read_text(encoding="utf-8")
        self.assertIn('"/api/bays/" + encodeURIComponent(pick.bay) + "/tickets"', js)
        code, obj = self.req("POST", "/api/bays/CHI/tickets",
                             {"as": "owner", "source": "pocket", "no_focus": True, "kind": "BUG", "body": "FAKE from the phone\n\nmore"})
        self.assertEqual((code, obj["ticket"]["lane"], obj["ticket"]["kind"]), (201, "discussion", "BUG"))
        self.assertEqual((obj["ticket"]["added_by"], obj["ticket"]["source"]), ("owner", "pocket"))
        self.assertEqual(obj["ticket"]["headline"], "FAKE from the phone")

    def test_pocket_writes_do_not_move_the_desk(self):
        self.req("POST", "/api/bays/CHI/tickets", {"body": "FAKE"})
        before = self.req("GET", "/api/changes")[1]
        code, _ = self.req("POST", "/api/tickets/CHI/A/reply",
                           {"as": "owner", "source": "pocket", "no_focus": True, "text": "FAKE from the phone"})
        self.assertEqual(code, 200)
        after = self.req("GET", "/api/changes")[1]
        self.assertNotEqual(after["rev"], before["rev"])


class PocketGate(Scratch):
    """RQP_POCKET: a LAN viewer (is_local patched to False) meets the passphrase gate. Scratch store, FAKE pass."""
    PASS = "FAKE-pocket-pass"

    def setUp(self) -> None:
        super().setUp()
        import lan_gate
        import server
        self.server, self.gate = server, lan_gate
        self._is_local = lan_gate.is_local
        lan_gate.is_local = lambda h: False
        server.STORE = self.st
        server.SECRET = self.PASS
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", free_port()), server.Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.st.file_ticket(AUDITOR, "CHI", "FAKE closed ticket", "BUG")
        self.st.move_lane(OWNER, "CHI", "A", "closed")

    def tearDown(self) -> None:
        self.gate.is_local = self._is_local
        self.server.SECRET = ""
        self.httpd.shutdown()
        self.httpd.server_close()
        super().tearDown()

    def raw(self, method: str, path: str, body: bytes | None = None, cookie: str = "",
            ctype: str = "application/json") -> tuple[int, dict, bytes]:
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = {"Content-Type": ctype} if body is not None else {}
        if cookie:
            h["Cookie"] = cookie
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, {k.lower(): v for k, v in r.getheaders()}, data

    def login(self, name: str = "owner", pw: str | None = None) -> tuple[int, dict, bytes]:
        from urllib.parse import urlencode
        form = urlencode({"name": name, "pass": self.PASS if pw is None else pw, "next": "/pocket/"}).encode()
        return self.raw("POST", "/__lan/login", form, ctype="application/x-www-form-urlencoded")

    def cookie_for(self, name: str = "owner") -> str:
        code, h, _ = self.login(name)
        self.assertEqual(code, 303)
        return h["set-cookie"].split(";", 1)[0]

    def test_nothing_opens_without_the_cookie(self):
        code, _, raw = self.raw("GET", "/pocket/")
        self.assertEqual(code, 200)
        self.assertIn(b'name="pass"', raw)          # the login form, not the page
        self.assertIn(b'value="owner"', raw)       # the pocket form starts as owner
        self.assertNotIn(b"pocket/app.js", raw)
        for path in ("/pocket/app.js", "/pocket/app.css", "/pocket/manifest.webmanifest", "/", "/app.js"):
            code, h, raw = self.raw("GET", path)
            self.assertIn(b'name="pass"', raw, path)
            self.assertTrue(h["content-type"].startswith("text/html"), path)
        self.assertEqual(self.raw("GET", "/api/desk")[0], 401)
        self.assertEqual(self.raw("GET", "/api/tickets/CHI/A")[0], 401)
        self.assertEqual(self.raw("POST", "/api/tickets/CHI/A/seal", b'{"as":"owner"}')[0], 401)
        self.assertFalse(self.st.find_ticket("CHI", "A")[1]["sealed"])

    def test_only_the_icons_are_public(self):
        for name in sorted(self.server.PUBLIC_ICONS):
            code, h, raw = self.raw("GET", "/pocket/" + name)
            self.assertEqual(code, 200, name)
            self.assertNotIn(b'name="pass"', raw, name)
        self.assertEqual(self.raw("POST", "/pocket/apple-touch-icon.png", b"{}")[0], 401)  # a write still meets the gate
        self.assertEqual(self.raw("GET", "/pocket/apple-touch-icon.png/../app.js")[0], 200)  # login form again
        self.assertIn(b'name="pass"', self.raw("GET", "/pocket/apple-touch-icon.png/../app.js")[2])

    def test_wrong_passphrase_is_refused(self):
        code, h, raw = self.login(pw="FAKE-wrong")
        self.assertEqual(code, 401)
        self.assertNotIn("set-cookie", h)
        self.assertNotIn(self.PASS.encode(), raw)

    def test_owner_on_the_phone_seals_and_reopens(self):
        ck = self.cookie_for("owner")
        self.assertIn("HttpOnly", self.login()[1]["set-cookie"])
        code, _, raw = self.raw("GET", "/pocket/", cookie=ck)
        self.assertEqual(code, 200)
        self.assertIn(b"/pocket/app.js", raw)
        meta = json.loads(self.raw("GET", "/api/meta", cookie=ck)[2])
        self.assertEqual((meta["viewer"], meta["is_owner"]), ("owner", True))
        etag = json.loads(self.raw("GET", "/api/tickets/CHI/A", cookie=ck)[2])["ticket"]["etag"]
        body = json.dumps({"as": "owner", "source": "pocket", "no_focus": True, "note": "AGREED",
                           "close": False, "expect": etag}).encode()
        code, _, raw = self.raw("POST", "/api/tickets/CHI/A/seal", body, cookie=ck)
        self.assertEqual(code, 200, raw)
        self.assertTrue(self.st.find_ticket("CHI", "A")[1]["sealed"])
        code, _, raw = self.raw("POST", "/api/tickets/CHI/A/reopen", b'{"as":"owner","no_focus":true}', cookie=ck)
        self.assertEqual(code, 200, raw)
        self.assertFalse(self.st.find_ticket("CHI", "A")[1]["sealed"])
        code, _, raw = self.raw("POST", "/api/tickets/CHI/A/lane", b'{"as":"owner","to":"run"}', cookie=ck)
        self.assertEqual((code, json.loads(raw)["ticket"]["lane"]), (200, "run"))

    def test_a_guest_cannot_seal(self):
        ck = self.cookie_for("guest")
        meta = json.loads(self.raw("GET", "/api/meta", cookie=ck)[2])
        self.assertFalse(meta["is_owner"])
        self.assertEqual(self.raw("POST", "/api/tickets/CHI/A/seal", b'{"as":"owner"}', cookie=ck)[0], 403)
        self.assertFalse(self.st.find_ticket("CHI", "A")[1]["sealed"])

    def test_lan_viewer_gets_only_the_pocket_page(self):
        ck = self.cookie_for("owner")
        for path in ("/", "/index.html", "/app.js", "/app.css"):
            code, h, _ = self.raw("GET", path, cookie=ck)
            self.assertEqual((code, h.get("location")), (303, "/pocket/"), path)
        code, h, _ = self.raw("POST", "/not-api", b"{}", cookie=ck)
        self.assertEqual(code, 303)

    def test_forged_and_logged_out_cookies(self):
        self.assertIn(b'name="pass"', self.raw("GET", "/pocket/", cookie="rqp_lan=owner.0000")[2])
        self.assertIn(b'name="pass"', self.raw("GET", "/pocket/", cookie="rqp_lan=host.abc")[2])
        code, h, _ = self.raw("GET", "/__lan/logout?next=/pocket/", cookie=self.cookie_for())
        self.assertEqual(code, 303)
        self.assertIn("Max-Age=0", h["set-cookie"])


class When(unittest.TestCase):
    def test_portable_local_stamp(self):
        # no Unix-only strftime flags; day and hour have no leading zero
        morning = dt.datetime(2026, 11, 3, 0, 5)
        self.assertEqual(rqp.when(morning.timestamp()), "Nov 3 12:05a")
        afternoon = dt.datetime(2026, 1, 15, 13, 7)
        self.assertEqual(rqp.when(afternoon.timestamp()), "Jan 15 1:07p")
        noon = dt.datetime(2026, 12, 21, 12, 0)
        self.assertEqual(rqp.when(noon.timestamp()), "Dec 21 12:00p")

    def test_empty_and_bad(self):
        self.assertEqual(rqp.when(0), "")
        self.assertEqual(rqp.when(None), "")
        self.assertEqual(rqp.when(""), "")
        self.assertEqual(rqp.when("nope"), "")


class Processes(unittest.TestCase):
    def run_py(self, args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, *args], cwd=HERE, env={**os.environ, **env},
                              capture_output=True, text=True, encoding="utf-8", timeout=30)

    def test_cli_scratch_store(self):
        with tempfile.TemporaryDirectory() as d:
            env = {"REPREQ_STORE": d}
            self.assertEqual(self.run_py(["rqp.py", "bay", "add", "--code", "CHI", "--name", "X", "--by", "a"], env).returncode, 3)
            self.assertEqual(self.run_py(["rqp.py", "bay", "add", "--code", "CHI", "--name", "X", "--owner-asked"], env).returncode, 0)
            out = self.run_py(["rqp.py", "file", "--bay", "CHI", "--kind", "BUG", "--body", "FAKE", "--by", "auditor"], env)
            self.assertIn("Filed CHI·A", out.stdout)
            shown = self.run_py(["rqp.py", "ticket", "show", "CHI·A"], env)
            self.assertEqual(shown.returncode, 0, shown.stderr)
            self.assertIn("CHI·A", shown.stdout)
            self.assertIn("FAKE", shown.stdout)
            self.assertEqual(self.run_py(["rqp.py", "seal", "CHI·A", "--by", "dev"], env).returncode, 3)
            self.assertIn("/b", self.run_py(["rqp.py", "reply", "chi a", "--text", "FAKE", "--by", "dev"], env).stdout)
            out = self.run_py(["--store", d, "inbox"] if False else ["rqp.py", "--store", d, "inbox", "--json"], {})
            self.assertEqual(json.loads(out.stdout)["lanes"]["discussion"][0]["ref"], "CHI·A")

    def test_cli_long_text_from_file(self):
        """RQP·B: --body-file / --text-file / '-' keep the text as written, quotes and parentheses too."""
        with tempfile.TemporaryDirectory() as d:
            env = {"REPREQ_STORE": str(Path(d) / "store")}
            self.run_py(["rqp.py", "bay", "add", "--code", "CHI", "--name", "X", "--owner-asked"], env)
            body = 'FAKE headline (dsc-load.js) "quoted" $HOME\n\nStep 1. It\'s ‘curly’ — café\n'
            f = Path(d) / "ticket.txt"
            f.write_bytes(b"\xef\xbb\xbf" + body.encode("utf-8"))  # Notepad BOM
            out = self.run_py(["rqp.py", "file", "--bay", "CHI", "--body-file", str(f), "--by", "dev"], env)
            self.assertEqual(out.returncode, 0, out.stderr)
            st = Store(Path(env["REPREQ_STORE"]))
            t = st.find_ticket("CHI", "A")[1]
            self.assertEqual(t["body"], body.strip("\n"))
            self.assertEqual(t["headline"], 'FAKE headline (dsc-load.js) "quoted" $HOME')
            r = subprocess.run([sys.executable, "rqp.py", "reply", "CHI·A", "--text-file", "-", "--by", "dev"],
                               cwd=HERE, env={**os.environ, **env}, input="FAKE (reply) 'from' stdin — ok".encode("utf-8"),
                               capture_output=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(st.find_ticket("CHI", "A")[1]["thread"][-1]["text"], "FAKE (reply) 'from' stdin — ok")
            f.write_text("FAKE edited (again)\n", encoding="utf-8")
            out = self.run_py(["rqp.py", "edit", "CHI·A", "--body-file", str(f), "--by", "dev"], env)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertEqual(st.find_ticket("CHI", "A")[1]["body"], "FAKE edited (again)")
            both = self.run_py(["rqp.py", "file", "--bay", "CHI", "--body", "x", "--body-file", str(f)], env)
            self.assertEqual(both.returncode, 2)
            self.assertNotEqual(self.run_py(["rqp.py", "file", "--bay", "CHI", "--body-file", str(Path(d) / "nope.txt")], env).returncode, 0)
            (Path(d) / "bad.txt").write_bytes("FAKE caf\xe9".encode("latin-1"))
            bad = self.run_py(["rqp.py", "reply", "CHI·A", "--text-file", str(Path(d) / "bad.txt")], env)
            self.assertIn("not UTF-8", bad.stderr)
            self.assertEqual(len(st.find_bay("CHI")["tickets"]), 1)

    def test_refuses_lan_without_passphrase(self):
        # REPREQ_LAN_FILE points at a scratch path with no passphrase, so the real lan.local never matters
        with tempfile.TemporaryDirectory() as d:
            out = self.run_py(["server.py"], {"REPREQ_STORE": d, "REPREQ_HOST": "0.0.0.0",
                                             "REPREQ_LAN_FILE": str(Path(d) / "missing.local"),
                                             "REPREQ_PORT": str(free_port())})
            self.assertEqual(out.returncode, 2)
            self.assertIn("refusing to bind", out.stderr)

    def test_passphrase_file_format(self):
        import server
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "lan.local"
            p.write_text("# comment\n\npassphrase: 'FAKE-pass'\n", encoding="utf-8")
            self.assertEqual(server.read_passphrase(p), "FAKE-pass")
            p.write_text("FAKE-bare\n", encoding="utf-8")
            self.assertEqual(server.read_passphrase(p), "FAKE-bare")
            # the Surface / DATBOX line, read the same way DATBOX reads it
            p.write_text("# shared\nOTHER=1\nSURFACE_LAN_PASS= FAKE-surface \n", encoding="utf-8")
            self.assertEqual(server.read_passphrase(p), "FAKE-surface")

    def test_bind_refusal(self):
        import server
        self.assertIn("refusing to bind", server.bind_refusal("0.0.0.0", ""))
        self.assertIn("refusing to bind", server.bind_refusal("192.168.4.28", ""))
        self.assertEqual(server.bind_refusal("0.0.0.0", "FAKE-pass"), "")
        self.assertEqual(server.bind_refusal("127.0.0.1", ""), "")


if __name__ == "__main__":
    unittest.main()
