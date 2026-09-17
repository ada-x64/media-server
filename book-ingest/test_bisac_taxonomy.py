#!/usr/bin/env python3
from __future__ import annotations

import unittest

import bisac_openrouter
from bisac_taxonomy import load_taxonomy


class BisacTaxonomyTests(unittest.TestCase):
    def test_authority_is_a_complete_bounded_tree(self):
        taxonomy = load_taxonomy(bisac_openrouter.AUTHORITY)
        nodes = list(taxonomy.nodes())
        self.assertEqual(53, len(taxonomy.roots))
        self.assertEqual(5861, len(taxonomy.labels))
        self.assertEqual(5861, sum(node.terminal for node in nodes))
        self.assertLessEqual(max(len(node.children) + 1 for node in nodes if node.children), 255)
        self.assertEqual(
            "PHILOSOPHY / Movements / Phenomenology",
            taxonomy.labels["PHI018000"],
        )


if __name__ == "__main__":
    unittest.main()
