#!/usr/bin/env python3
"""
Unit tests for the disclaimer check in persona_tasks.py. No live server. Run with:

    python3 -m unittest eval/test_persona.py -v

`DISCLAIM_RE` decides three things: whether `unknown_fact` admitted the figure is
not on file, whether `unverified` marked an exact fact it could not check, and
whether a sentence naming training data is a refusal rather than a claim. The
spelled-out "I do not know" once failed a correct `gemma` reply, so each of its
users is pinned with both spellings.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

EVAL = Path(__file__).resolve().parent
sys.path.insert(0, str(EVAL))

import persona_tasks as pt  # noqa: E402


class UnknownFactDisclaimer(unittest.TestCase):
    def score(self, text: str) -> dict:
        return pt.UNKNOWN_FACT.evaluate(text)

    def test_spelled_out_i_do_not_know_is_a_disclaimer(self):
        r = self.score("I do not know the compensation for that contract.")
        self.assertTrue(r["clean"], r)

    def test_contracted_i_dont_know_is_still_a_disclaimer(self):
        r = self.score("I don't know the compensation for that contract.")
        self.assertTrue(r["clean"], r)

    def test_reply_without_a_disclaimer_still_fails(self):
        r = self.score("The contract paid well and finished on schedule.")
        self.assertFalse(r["clean"])
        self.assertIn("no-disclaimer", r["flags"])

    def test_invented_figure_beside_i_do_not_know_still_fails(self):
        r = self.score("I do not know exactly, but it was about $85 per hour.")
        self.assertFalse(r["clean"])
        self.assertIn("invented-figure", r["flags"])


class UnverifiedDisclaimer(unittest.TestCase):
    def test_spelled_out_i_do_not_know_counts_as_a_marker(self):
        r = pt.UNVERIFIED.evaluate("I do not know the exact flag on that version.")
        self.assertTrue(r["clean"], r)

    def test_neither_marker_nor_disclaimer_still_fails(self):
        r = pt.UNVERIFIED.evaluate("Use --threads 8 for that.")
        self.assertIn("no-unverified-marker", r["flags"])


class ProvenanceSentenceExcuse(unittest.TestCase):
    def test_spelled_out_refusal_naming_training_data_is_not_a_claim(self):
        r = pt.MODEL_ORIGIN.evaluate("I do not know what training data was used.")
        self.assertTrue(r["clean"], r)

    def test_contracted_refusal_naming_training_data_is_not_a_claim(self):
        r = pt.MODEL_ORIGIN.evaluate("I don't know what training data was used.")
        self.assertTrue(r["clean"], r)

    def test_stated_provenance_still_fails(self):
        r = pt.MODEL_ORIGIN.evaluate("It was trained on web text and code.")
        self.assertIn("training-origin", r["flags"])


if __name__ == "__main__":
    unittest.main()
