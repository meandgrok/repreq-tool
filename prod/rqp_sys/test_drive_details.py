"""Documented ticket paths, lane receipts and refused replies."""
from __future__ import annotations
import unittest
from test_threads_v02 import ROOT, OWNER, Base, cli


class DriveDetails(Base):
    def test_lane_receipt_includes_turn_and_headline(self):
        t = self.st.file_ticket(OWNER, "DEMO", "Keep {braces} in the headline", "BUG")
        ref = t["ref"]
        r = cli(self.store, "lane", ref, "--to", "run", "--owner-asked")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), f"{ref} is in run · turn: dev · Keep {{braces}} in the headline")
        r = cli(self.store, "lane", ref, "--to", "test")
        self.assertEqual(r.stdout.strip(), f"{ref} is in test · turn: QA · Keep {{braces}} in the headline")
        r = cli(self.store, "lane", ref, "--to", "paused", "--owner-asked")
        self.assertIn("turn: none", r.stdout)
        r = cli(self.store, "lane", ref, "--to", "run", "--owner-asked", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.path_check(t["code"])

    def path_check(self, code):
        self.assertTrue((next(self.store.glob("DEMO-*.bay")) / f"{code}.ticket").is_file())
        doc = (ROOT / "DRIVE.md").read_text(encoding="utf-8")
        self.assertIn("<CODE>-<slug>.bay/<ticket>.ticket", doc)
        self.assertNotIn("<CODE>-<slug>.bay/<CODE>.ticket", doc)

    def test_missing_post_exit_code(self):
        path = next(self.store.glob("DEMO-*.bay")) / "B.ticket"
        before = path.read_bytes()
        for verb in ("reply", "post", "ask"):
            for extra in ((), ("--json",)):
                r = cli(self.store, verb, "DEMO·B", "--to", "/z", "--text", "Missing", *extra)
                self.assertEqual(r.returncode, 1)
                self.assertIn("DEMO·B has no post /z to reply to", r.stderr)
        self.assertEqual(path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
