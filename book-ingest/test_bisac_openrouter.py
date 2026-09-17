#!/usr/bin/env python3
from __future__ import annotations

import json
import unittest

import bisac_openrouter


class OpenRouterClassifierTests(unittest.TestCase):
    def test_tool_selection_and_general_parent_cleanup(self):
        responses = iter([
            {
                "model": "test/free",
                "choices": [{"message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{
                        "id": "call-1",
                        "type": "function",
                        "function": {
                            "name": "get_bisac_headings",
                            "arguments": json.dumps({"categories": ["PHILOSOPHY"]}),
                        },
                    }],
                }}],
            },
            {
                "model": "test/free",
                "choices": [{"message": {"role": "assistant", "content": json.dumps({
                    "subjects": ["PHI009000", "PHI018000", "PHI016000"],
                    "reason": "A survey of modern continental philosophy and phenomenology.",
                })}}],
            },
        ])
        payloads = []

        def chat(payload):
            payloads.append(payload)
            return next(responses)

        result = bisac_openrouter.classify(
            "0192853597",
            {"title": "Continental Philosophy", "subjects": ["Philosophy"]},
            {"categories": ["History"]},
            chat=chat,
        )
        self.assertEqual(["PHI018000", "PHI016000"], result.subjects)
        self.assertEqual(["PHILOSOPHY"], result.categories_consulted)
        self.assertEqual(2, len(payloads))
        tool_payload = json.loads(payloads[1]["messages"][-1]["content"])
        self.assertTrue(any(item["code"] == "PHI018000" for item in tool_payload))


if __name__ == "__main__":
    unittest.main()
