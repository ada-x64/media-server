#!/usr/bin/env python3
from __future__ import annotations

import unittest
from unittest.mock import patch

import bisac_openrouter
import bisac_typesafe
from bisac_taxonomy import load_taxonomy


def choice_answer(criteria: dict[str, object], selected: str, confidence: float = 0.9) -> dict[str, object]:
    remainder = (1.0 - 0.9) / (len(criteria) - 1)
    probabilities = {key: (0.9 if key == selected else remainder) for key in criteria}
    return {
        "type": "choice",
        "choice": selected,
        "probabilities": probabilities,
        "confidence": confidence,
    }


class TypeSafeClassifierTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.taxonomy = load_taxonomy(bisac_openrouter.AUTHORITY)

    def test_hierarchical_choice_and_typed_refinement(self):
        payloads = []

        def fake_system_one(payload):
            payloads.append(payload)
            questions = payload["questions"]
            if "root" in questions:
                answers = {"root": choice_answer(questions["root"]["criteria"], "PHILOSOPHY")}
            elif "primary" in questions:
                answers = {
                    "primary": choice_answer(questions["primary"]["criteria"], "PHI018000"),
                    "include_0": {"type": "noul", "noul": 0.94},
                }
            else:
                question_id, question = next(iter(questions.items()))
                criteria = question["criteria"]
                selected = "Movements" if "Movements" in criteria else "Phenomenology"
                answers = {question_id: choice_answer(criteria, selected)}
            return {
                "model": "jev-test",
                "answers": answers,
                "usage": {"input_tokens": 10, "output_tokens": 2},
            }

        # Supplying fake_system_one is the test seam. The patch makes the test
        # fail immediately if classify ever falls through to the live client.
        with patch.object(
            bisac_typesafe,
            "_system_one",
            side_effect=AssertionError("unit test attempted a live TypeSafe call"),
        ):
            result = bisac_typesafe.classify(
                "9780000000002",
                {
                    "title": "An Introduction to Phenomenology",
                    "creators": ["A. Scholar"],
                    "description": "A study of the phenomenological movement.",
                    "subjects": ["Phenomenology"],
                },
                {"categories": ["Philosophy"], "description": ""},
                system_one=fake_system_one,
                taxonomy=self.taxonomy,
                beam_width=1,
                shortlist_size=1,
            )

        self.assertEqual(["PHI018000"], result.subjects)
        self.assertEqual("jev-test", result.model)
        self.assertEqual(0.9, result.confidence)
        self.assertEqual(40, result.details["usage"]["input_tokens"])
        self.assertEqual(4, len(result.details["raw_responses"]))
        self.assertEqual("An Introduction to Phenomenology", payloads[0]["state"]["book"]["file_metadata"]["title"])
        self.assertNotIn("available_bisac_categories", payloads[0]["state"])

    def test_rejects_low_primary_confidence(self):
        def ask(payload):
            questions = payload["questions"]
            if "root" in questions:
                answer = choice_answer(questions["root"]["criteria"], "PHILOSOPHY")
                return {"model": "jev-test", "answers": {"root": answer}, "usage": {}}
            if "primary" in questions:
                answers = {
                    "primary": choice_answer(questions["primary"]["criteria"], "PHI018000", confidence=0.2),
                    "include_0": {"type": "noul", "noul": 0.95},
                }
                return {"model": "jev-test", "answers": answers, "usage": {}}
            question_id, question = next(iter(questions.items()))
            selected = "Movements" if "Movements" in question["criteria"] else "Phenomenology"
            return {
                "model": "jev-test",
                "answers": {question_id: choice_answer(question["criteria"], selected)},
                "usage": {},
            }

        with self.assertRaisesRegex(ValueError, "confidence too low"):
            bisac_typesafe.classify(
                "9780000000002",
                {"title": "Phenomenology"},
                {"categories": [], "description": ""},
                system_one=ask,
                taxonomy=self.taxonomy,
                beam_width=1,
                shortlist_size=1,
            )


if __name__ == "__main__":
    unittest.main()
