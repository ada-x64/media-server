#!/usr/bin/env python3
from __future__ import annotations

import os
import unittest
from unittest.mock import patch

import bisac


class BackendSelectionTests(unittest.TestCase):
    def test_defaults_to_openrouter(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual("openrouter", bisac.backend_name())

    def test_rejects_unknown_backend(self):
        with patch.dict(os.environ, {"BISAC_BACKEND": "mystery"}, clear=True):
            with self.assertRaisesRegex(ValueError, "Unsupported BISAC_BACKEND"):
                bisac.backend_name()

    def test_dispatches_to_openrouter(self):
        sentinel = object()
        with (
            patch.dict(os.environ, {"BISAC_BACKEND": "openrouter"}, clear=True),
            patch.object(bisac.bisac_openrouter, "classify", return_value=sentinel) as classify,
        ):
            self.assertIs(sentinel, bisac.classify("isbn", {}, {}))
            classify.assert_called_once_with("isbn", {}, {})


if __name__ == "__main__":
    unittest.main()
