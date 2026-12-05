#!/usr/bin/env python3
"""
Unit tests for the grounded writing checks in content_tasks.py and for how
run-content.py runs them. No live server: generate() is patched. Run with:

    python3 -m unittest eval/test_content.py -v

Every task ships with its proof: a reference answer that passes, a second
wording that passes, and answers that break one rule each and fail on it.
"""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

EVAL = Path(__file__).resolve().parent
sys.path.insert(0, str(EVAL))

import content_tasks as ct  # noqa: E402
from test_failure_paths import load_runner  # noqa: E402

TASK = ct.GROUNDED_TASKS["seo_section"]

REFERENCE = """## Service Turnaround and Pricing

Larkfield Cycle Works keeps its prices and timelines simple, so a commuter can plan around a repair. A standard tune-up costs $85 and takes 2 business days. That leaves most riders without their bike for a short stretch of the working week, and the date is agreed when the bike is dropped off.

Flats are quicker. A flat repair costs $18 per wheel, tube included, and same-day service is available for flat repairs booked before 11 am. Riders who puncture on the morning ride can often be rolling again by the evening.

Every repair carries a 90-day workmanship warranty. If the same fault returns inside that window, bring the bike back and the shop will look at it again at no charge for the labour already paid for.

The shop is open Tuesday to Saturday, so a weekend drop-off is possible. Anyone comparing a bike tune-up cost across shops in Port Hadley can use these figures as a starting point.
"""

# A second valid answer: other wording, another order, a number as a word.
ALTERNATIVE = """## Service Turnaround and Pricing

How long will you be without your bike, and what will it cost? At Larkfield Cycle Works the answers are fixed in advance.

A puncture is the fastest job. The shop charges $18 per wheel for a flat repair, and the tube is included in that price. Book before 11 am and the work is done the same day, which suits riders who need the bike for the trip home.

A standard tune-up takes longer. Allow two business days and budget $85. The shop is open Tuesday to Saturday, so plan the drop-off around the days you can manage without riding.

Whatever the job, the work is covered. Each repair comes with a 90-day workmanship warranty, which means a fault that comes back within that period is the shop's problem and not yours. For a commuter in Port Hadley, that makes the real price of a repair easy to predict before the bike leaves your hands.
"""


def swap(old: str, new: str, text: str = REFERENCE) -> str:
    assert text.count(old) == 1, old
    return text.replace(old, new)


class GroundingCheckTests(unittest.TestCase):
    SOURCE = "Tune-up costs $85 and takes 2 business days at Larkfield Cycle Works in Port Hadley."

    def test_a_number_from_the_source_is_grounded(self):
        self.assertEqual(ct.ungrounded("It costs $85 and takes 2 days.", self.SOURCE), [])

    def test_a_number_written_as_a_word_is_the_same_number(self):
        self.assertEqual(ct.ungrounded("It takes two business days.", self.SOURCE), [])

    def test_an_invented_number_is_reported(self):
        self.assertEqual(ct.ungrounded("Over 4,000 riders and a 15% discount.", self.SOURCE),
                         ["15", "4000"])

    def test_an_invented_number_word_is_reported(self):
        self.assertEqual(ct.ungrounded("It takes five days.", self.SOURCE), ["5"])

    def test_an_invented_name_inside_a_sentence_is_reported(self):
        self.assertEqual(ct.ungrounded("The shop fits Shimano parts in Port Hadley.", self.SOURCE),
                         ["Shimano"])

    def test_a_capital_at_the_start_of_a_sentence_or_line_is_not_a_name(self):
        text = "Riders wait. Most leave happy!\n- Bring the bike.\n## Repairs today"
        self.assertEqual(ct.ungrounded(text, self.SOURCE), [])

    def test_names_from_the_source_are_grounded_in_any_markup(self):
        self.assertEqual(ct.ungrounded("Visit **Larkfield Cycle Works** in Port Hadley.",
                                       self.SOURCE), [])

    def test_empty_text_has_nothing_ungrounded(self):
        self.assertEqual(ct.ungrounded("", self.SOURCE), [])

    def test_covered_reports_the_required_facts_that_are_missing(self):
        required = {"price": (r"\$\s?85\b",), "time": (r"\b2 business days?\b",)}
        self.assertEqual(ct.covered("A tune-up is $85.", required), ["time"])
        self.assertEqual(ct.covered("A tune-up is $85 and takes two business days.", required), [])
        self.assertEqual(ct.covered("", required), ["price", "time"])

    def test_a_fact_needs_every_one_of_its_patterns(self):
        required = {"same_day": (r"same[- ]day", r"\b11 ?am\b")}
        self.assertEqual(ct.covered("Same-day service is offered.", required), ["same_day"])
        self.assertEqual(ct.covered("Same-day if booked before 11 am.", required), [])


class SeoSectionTests(unittest.TestCase):
    def assert_fails_only(self, text: str, flag: str) -> None:
        s = TASK.evaluate(text)
        self.assertFalse(s["clean"], s)
        self.assertEqual(s["rules_passed"], s["rules"] - 1, s)
        self.assertIn(flag, s["flags"])

    def test_the_task_is_outside_the_default_set_and_has_its_own_system_message(self):
        self.assertNotIn("seo_section", ct.TASKS)
        self.assertEqual(list(ct.TASKS), ["seo_product", "tech_explain", "md_brief"])
        self.assertIn("only business specifics", TASK.system)
        self.assertTrue(all(t.system is None for t in ct.TASKS.values()))

    def test_the_prompt_carries_the_facts_and_no_unfilled_slot(self):
        self.assertIn("$85", TASK.prompt)
        self.assertIn("## Service Turnaround and Pricing", TASK.prompt)
        self.assertNotIn("{{", TASK.prompt)

    def test_the_reference_section_is_clean(self):
        s = TASK.evaluate(REFERENCE)
        self.assertEqual((s["clean"], s["flags"]), (True, "clean"), s)
        self.assertEqual(s["rules_passed"], s["rules"])
        self.assertGreaterEqual(s["rules"], 8)

    def test_a_second_wording_is_clean(self):
        s = TASK.evaluate(ALTERNATIVE)
        self.assertEqual((s["clean"], s["flags"]), (True, "clean"), s)

    def test_an_invented_statistic_fails(self):
        self.assert_fails_only(swap("Flats are quicker.", "Over 4,000 flats are fixed here."),
                               "ungrounded:4000")

    def test_an_invented_name_fails(self):
        self.assert_fails_only(swap("tube included", "a Schwalbe tube included"),
                               "ungrounded:Schwalbe")

    def test_a_changed_price_fails_as_missing_and_ungrounded(self):
        s = TASK.evaluate(swap("$85", "$95"))
        self.assertIn("missing:tune_up_price", s["flags"])
        self.assertIn("ungrounded:95", s["flags"])
        self.assertEqual(s["rules_passed"], s["rules"] - 2)

    def test_a_dropped_required_fact_fails(self):
        text = swap("Every repair carries a 90-day workmanship warranty.",
                    "Every repair is checked by a second mechanic before it leaves.")
        self.assert_fails_only(text, "missing:warranty")

    def test_a_wrong_heading_fails(self):
        self.assert_fails_only(swap("## Service Turnaround and Pricing", "## Pricing and Turnaround"),
                               "heading")

    def test_a_preface_before_the_heading_fails(self):
        s = TASK.evaluate("Here is the section.\n\n" + REFERENCE)
        self.assertIn("heading", s["flags"].split(","))

    def test_an_added_heading_fails(self):
        self.assert_fails_only(swap("Flats are quicker.", "### Flats\n\nFlats are quicker ones."),
                               "extra-heading")

    def test_a_section_that_is_too_short_or_too_long_fails(self):
        short = swap(" That leaves most riders without their bike for a short stretch of the "
                     "working week, and the date is agreed when the bike is dropped off.", "")
        self.assert_fails_only(short, "W")
        long = REFERENCE + "\n" + "The shop keeps the work area tidy and the queue short. " * 3
        self.assert_fails_only(long, "W")

    def test_a_leaked_guidance_line_fails(self):
        text = swap("\n\nLarkfield", "\nKeywords: bike tune-up cost\n\nLarkfield")
        self.assertIn("guidance", TASK.evaluate(text)["flags"].split(","))

    def test_a_keyword_cue_used_twice_fails(self):
        text = swap("keeps its prices and timelines simple",
                    "keeps every bike tune-up cost simple")
        self.assert_fails_only(text, "kw:bike tune-up cost")

    def test_a_place_name_in_lowercase_fails(self):
        self.assert_fails_only(swap("in Port Hadley", "in port hadley"), "lowercase-name")

    def test_a_code_fence_fails(self):
        self.assertIn("fence", TASK.evaluate("```markdown\n" + REFERENCE + "```")["flags"])

    def test_a_banned_transition_fails(self):
        self.assert_fails_only(swap("Flats are quicker.", "Moreover, flats are quick."), "banned")

    def test_an_empty_reply_fails_without_a_crash(self):
        s = TASK.evaluate("")
        self.assertFalse(s["clean"])
        self.assertEqual(s["words"], 0)
        self.assertLess(s["rules_passed"], s["rules"])


class RunnerTests(unittest.TestCase):
    """run-content.py sends a grounded task's own system message, keeps its runs
    out of `content/`, and shows the share of rules passed."""

    META = {"eval_count": 200, "eval_duration": 4_000_000_000}

    def setUp(self):
        self.runner = load_runner("run-content.py")
        self.out = tempfile.TemporaryDirectory()
        self.addCleanup(self.out.cleanup)
        self.calls: list[dict] = []
        self.reply = REFERENCE

        def generate(model, prompt, timeout, **kw):
            self.calls.append({"model": model, "prompt": prompt, **kw})
            return self.reply, dict(self.META)

        self.patch(self.runner, "generate", generate)
        self.patch(self.runner, "preflight", lambda *_a, **_k: None)
        self.patch(sys, "stdout", io.StringIO())
        self.err = io.StringIO()
        self.patch(sys, "stderr", self.err)

    def patch(self, obj, name, value):
        p = mock.patch.object(obj, name, value)
        p.start()
        self.addCleanup(p.stop)

    def main(self, *argv: str) -> int:
        self.patch(sys, "argv", ["run-content.py", "--models", "lite", "qwen", "--attempts", "1",
                                 "--out-root", self.out.name, *argv])
        return self.runner.main()

    def summary(self, suite: str) -> str:
        (path,) = Path(self.out.name).glob(f"*/{suite}/summary.md")
        return path.read_text()

    def test_a_grounded_task_is_sent_with_its_own_system_message(self):
        self.assertEqual(self.main("--tasks", "seo_section"), 0)
        self.assertEqual({c["system"] for c in self.calls}, {TASK.system})
        self.assertEqual({c["prompt"] for c in self.calls}, {TASK.prompt})

    def test_the_existing_tasks_still_use_the_models_prompt_stack(self):
        self.reply = "x"
        self.assertEqual(self.main("--tasks", "tech_explain"), 0)
        self.assertEqual({c["system"] for c in self.calls}, {None})

    def test_a_grounded_run_is_written_under_writing_not_content(self):
        self.main("--tasks", "seo_section")
        text = self.summary("writing")
        self.assertTrue(text.startswith("# Grounded writing benchmark"), text[:60])
        self.assertEqual(list(Path(self.out.name).glob("*/content")), [])
        self.assertTrue(list(Path(self.out.name).glob("*/writing/lite/seo_section-attempt-1.md")))

    def test_the_default_run_is_the_three_content_tasks_under_content(self):
        self.reply = "x"
        self.main()
        text = self.summary("content")
        self.assertTrue(text.startswith("# Content benchmark"))
        self.assertIn("- Tasks: 3 (seo_product, tech_explain, md_brief)", text)
        self.assertNotIn("Rules passed", text)
        self.assertEqual(list(Path(self.out.name).glob("*/writing")), [])

    def test_mixing_the_two_groups_is_refused_before_any_call(self):
        self.assertEqual(self.main("--tasks", "seo_product", "seo_section"), 1)
        self.assertEqual(self.calls, [])
        self.assertEqual(list(Path(self.out.name).iterdir()), [])
        self.assertIn("seo_section", self.err.getvalue())

    def test_the_summary_shows_rules_passed_beside_the_clean_rate(self):
        replies = iter([REFERENCE, swap("$85", "$95")])        # lite clean, qwen breaks 2 rules
        self.patch(self.runner, "generate",
                   lambda *_a, **_k: (next(replies), dict(self.META)))
        self.main("--tasks", "seo_section")
        text = self.summary("writing")
        rules = TASK.evaluate(REFERENCE)["rules"]
        self.assertIn("| Rules passed |", text)
        lite = next(ln for ln in text.splitlines() if ln.startswith("| 1 | `lite`"))
        qwen = next(ln for ln in text.splitlines() if ln.startswith("| 2 | `qwen`"))
        self.assertIn(f"| 1/1 |", lite)
        self.assertTrue(lite.rstrip().endswith(f"| {rules}/{rules} |"), lite)
        self.assertIn("| 0/1 |", qwen)
        self.assertTrue(qwen.rstrip().endswith(f"| {rules - 2}/{rules} |"), qwen)


if __name__ == "__main__":
    unittest.main()
