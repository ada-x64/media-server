#!/usr/bin/env python3
from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("sync-zotero-ingest.py")
SPEC = importlib.util.spec_from_file_location("sync_zotero_ingest", SCRIPT)
sync = importlib.util.module_from_spec(SPEC)
assert SPEC.loader
SPEC.loader.exec_module(sync)


class ZoteroIngestSyncTests(unittest.TestCase):
    def test_merges_only_matching_bisac_codes(self):
        existing = [
            {"tag": "personal"},
            {"tag": "BISAC PHI016000 — stale label"},
            {"tag": "BISAC ART009000 — ART / Criticism & Theory"},
        ]
        canonical = ["BISAC PHI016000 — PHILOSOPHY / History & Surveys / Modern"]
        result = sync.merge_bisac_tags(existing, canonical)
        self.assertIn({"tag": "personal"}, result)
        self.assertIn({"tag": "BISAC ART009000 — ART / Criticism & Theory"}, result)
        self.assertIn({"tag": canonical[0], "type": 1}, result)
        self.assertNotIn({"tag": "BISAC PHI016000 — stale label"}, result)

    def test_exact_isbn_match_accepts_isbn_10_equivalent(self):
        items = [{"key": "ABC", "data": {"title": "Example", "ISBN": "0192853597"}}]
        book = {"title": "Example", "isbn": "9780192853592"}
        self.assertEqual("ABC", sync.matching_parent(items, book)["key"])

    def test_reason_note_has_stable_marker(self):
        event = {
            "isbn": "9780192853592",
            "classification": {
                "tags": ["BISAC PHI016000 — PHILOSOPHY / History & Surveys / Modern"],
                "reason": "A survey of modern philosophy.",
                "model": "deepseek/deepseek-v4-flash-0731",
            },
        }
        note = sync.note_html(event)
        self.assertIn("book-ingest-bisac:9780192853592", note)
        self.assertIn("A survey of modern philosophy.", note)


if __name__ == "__main__":
    unittest.main()
