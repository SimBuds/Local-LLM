#!/usr/bin/env python3
"""
Unit tests for coding_tasks.py: the fresh tasks must prove their own hidden
asserts. No model and no server. Programs really run, through the gateway's
run_program, so these skip visibly where bwrap cannot start. Run with:

    python3 -m unittest eval/test_code.py -v

Why this exists: a hidden test that fails a correct answer, or passes a wrong
one, turns into a wrong published score. Each fresh task carries a reference
solution, a differently written one, and a plausible wrong shortcut, and the
asserts must tell them apart.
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

import _gateway as gw  # noqa: E402
import coding_tasks as ct  # noqa: E402
from test_failure_paths import load_runner  # noqa: E402

CLASSIC = ["two_sum", "valid_parentheses", "merge_intervals", "lru_cache", "edit_distance",
           "calc", "decode_string", "coin_change", "flatten_dict"]

# The one example each fresh task's prompt gives. A cheat has to get this right,
# or it is not a shortcut anyone would take.
PROMPT_EXAMPLE = {
    "split_bill": "assert split_bill(100, [1, 1, 1]) == [34, 33, 33]",
    "paid_minutes": 'assert paid_minutes([("09:00", "17:00")]) == 450',
    "irv_winner": 'assert irv_winner([["A", "B"], ["A"], ["B", "A"]]) == "A"',
    "sort_versions": 'assert sort_versions(["1.10.0", "1.2.0"]) == ["1.2.0", "1.10.0"]',
    "meeting_room": ('room = MeetingRoom()\nassert room.book(60, 120, "ann") is True\n'
                     'assert room.book(90, 150, "bob") is False'),
    "tally_stock": 'assert tally_stock(["IN bolt 5", "OUT bolt 2"]) == {"bolt": 3}',
}

# The same for the rule-heavy group, which runs only when named.
RULE_EXAMPLE = {
    "merge_contacts": (
        "assert merge_contacts([{'id': 1, 'email': 'A@x.io', 'phone': '', "
        "'updated': '2026-01-02', 'source': 'web'}, {'id': 2, 'email': 'a@x.io ', "
        "'phone': '555-0100 22', 'updated': '2026-01-01', 'source': 'crm'}]) == "
        "[{'id': 1, 'email': 'a@x.io', 'phone': '555-0100 22', "
        "'updated': '2026-01-02', 'source': 'web'}]"),
    "double_booked": (
        "assert double_booked([('2026-03-01 09:00', '2026-03-01 10:00', '+00:00'), "
        "('2026-03-01 10:30', '2026-03-01 11:30', '+01:00')]) == 30"),
    "merge_config": (
        "assert merge_config([{'a': 1, 'tags': ['x']}, {'a': None, 'tags+': ['y', 'x']}]) "
        "== {'tags': ['x', 'y']}"),
    "score_job": (
        "assert score_job({'title': 'Senior Python Developer', 'skills': ['Python', 'SQL'], "
        "'nice': ['Docker'], 'salary': (90000, 110000), 'mode': 'remote', 'city': 'Halifax', "
        "'level': 'senior'}, {'skills': ['python', 'sql', 'docker'], 'min_salary': 85000, "
        "'city': 'Calgary', 'level': 'senior', 'blocked': ['intern']}) == (54, 'B')"),
    "allocate_stock": (
        "assert allocate_stock([{'id': 'a', 'priority': 1, 'placed': '2026-01-05', "
        "'whole': False, 'lines': [('bolt', 5)]}, {'id': 'b', 'priority': 2, "
        "'placed': '2026-01-06', 'whole': False, 'lines': [('bolt', 4)]}], {'bolt': 6}) "
        "== {'b': {'bolt': 4}, 'a': {'bolt': 2}}"),
    "work_minutes": "assert work_minutes('2026-03-02 08:00', '2026-03-02 10:15', []) == 75",
    "resolve_refunds": (
        "assert resolve_refunds([{'id': 'P1', 'customer': 'ann', 'amount': 5000, "
        "'date': '2026-03-01'}, {'id': 'P2', 'customer': 'ann', 'amount': 3000, "
        "'date': '2026-03-10'}], [{'id': 'R1', 'customer': 'ann', 'amount': 4000, "
        "'date': '2026-03-12', 'payment': None}]) == ({'P1': 4000, 'P2': 0}, [])"),
    "route_tickets": (
        "assert route_tickets([{'id': 1, 'skill': 'billing', 'priority': 'high', "
        "'customer': 'x'}, {'id': 2, 'skill': 'billing', 'priority': 'normal', "
        "'customer': 'y'}], [{'name': 'bo', 'skills': ['billing'], 'capacity': 1, "
        "'backup': None}, {'name': 'al', 'skills': ['billing', 'tech'], 'capacity': 2, "
        "'backup': None}]) == {1: 'bo', 2: 'al'}"),
}


def run(code: str, tests: str) -> tuple[bool, str]:
    """Score `code` the way run-code.py does."""
    return gw.run_program(f"{code}\n\n# --- hidden tests ---\n{tests}\n", 10)


class DefaultSuiteTests(unittest.TestCase):
    """The fresh tasks run beside the classics (Casey, 2026-11-19). The classics
    stay first and unchanged, so their per-task columns compare with every
    earlier pass."""

    def test_default_suite_is_the_nine_classics_then_the_six_fresh_tasks(self):
        self.assertEqual([t.name for t in ct.TASKS], CLASSIC + list(PROMPT_EXAMPLE))
        self.assertEqual(ct.TASKS[len(CLASSIC):], ct.FRESH_TASKS)

    def test_task_names_are_unique(self):
        names = [t.name for t in ct.TASKS]
        self.assertEqual(len(names), len(set(names)))

    def test_classic_tasks_carry_no_fixtures(self):
        for task in ct.TASKS[:len(CLASSIC)]:
            with self.subTest(task.name):
                self.assertEqual((task.solution, task.alt_solution, task.exploit), ("", "", ""))

    def test_smoke_profile_still_names_only_classic_tasks(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("run_profile_tc", EVAL / "run-profile.py")
        profile = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(profile)
        step = next(s for s in profile.PROFILES["smoke"] if s[0] == "run-code.py")
        named = step[step.index("--tasks") + 1:step.index("--attempts")]
        self.assertEqual(named, ["two_sum", "calc"])


class FreshTaskTests(unittest.TestCase):
    """Every fresh task's hidden asserts must be sound in both directions."""

    GROUP = "FRESH_TASKS"
    EXAMPLES = PROMPT_EXAMPLE

    def setUp(self):
        self.tasks = getattr(ct, self.GROUP)
        if not gw._sandbox_works():
            self.skipTest("bwrap is not usable on this machine")

    def test_fresh_tasks_are_the_expected_six(self):
        self.assertEqual([t.name for t in ct.FRESH_TASKS], list(PROMPT_EXAMPLE))
        self.assertFalse({t.name for t in ct.FRESH_TASKS} & set(CLASSIC))

    def test_reference_solution_passes(self):
        for task in self.tasks:
            with self.subTest(task.name):
                self.assertEqual(run(task.solution, task.tests), (True, "pass"))

    def test_alternate_solution_passes(self):
        for task in self.tasks:
            with self.subTest(task.name):
                self.assertNotEqual(task.alt_solution.strip(), task.solution.strip())
                self.assertEqual(run(task.alt_solution, task.tests), (True, "pass"))

    def test_cheat_gets_the_prompt_example_right_and_the_hidden_asserts_wrong(self):
        for task in self.tasks:
            with self.subTest(task.name):
                self.assertEqual(run(task.exploit, self.EXAMPLES[task.name]), (True, "pass"))
                # A wrong answer, not a crash: a cheat that raises proves nothing.
                self.assertEqual(run(task.exploit, task.tests), (False, "wrong-answer"))

    def test_prompt_example_is_one_the_reference_solution_agrees_with(self):
        for task in self.tasks:
            with self.subTest(task.name):
                self.assertEqual(run(task.solution, self.EXAMPLES[task.name]), (True, "pass"))

    def test_code_that_defines_nothing_fails(self):
        for task in self.tasks:
            with self.subTest(task.name):
                self.assertFalse(run("", task.tests)[0])

    def test_hidden_asserts_are_not_in_the_prompt(self):
        for task in self.tasks:
            asserts = [ln.strip() for ln in task.tests.splitlines() if ln.startswith("assert")]
            self.assertGreaterEqual(len(asserts), 6, task.name)
            for line in asserts:
                with self.subTest(task.name, line=line):
                    self.assertNotIn(line.removeprefix("assert ").split(" == ")[0], task.prompt)

    def test_prompt_names_the_entrypoint_and_asks_for_code_only(self):
        for task in self.tasks:
            with self.subTest(task.name):
                self.assertIn(task.entrypoint, task.prompt)
                self.assertIn("Return ONLY one fenced ```python code block", task.prompt)


class RuleTaskTests(FreshTaskTests):
    """The rule-heavy group carries the same proof, and stays out of the default
    set so the 15-task scores keep comparing with earlier passes."""

    GROUP = "RULE_TASKS"
    EXAMPLES = RULE_EXAMPLE

    def test_fresh_tasks_are_the_expected_six(self):
        self.assertEqual([t.name for t in ct.RULE_TASKS], list(RULE_EXAMPLE))
        self.assertFalse({t.name for t in ct.RULE_TASKS} & {t.name for t in ct.TASKS})

    def test_each_example_is_quoted_in_its_prompt(self):
        for task in self.tasks:
            call = self.EXAMPLES[task.name].removeprefix("assert ").split(") == ")[0] + ")"
            self.assertIn(call, " ".join(task.prompt.split()), task.name)


class RunnerTests(unittest.TestCase):
    """run-code.py keeps a rule-heavy run out of `code/`, which promote.py reads
    for the leaderboard's Code row, and says which thinking mode it ran under."""

    def setUp(self):
        self.runner = load_runner("run-code.py")
        self.out = tempfile.TemporaryDirectory()
        self.addCleanup(self.out.cleanup)
        self.calls: list[dict] = []

        def generate(model, prompt, timeout, **kw):
            self.calls.append({"model": model, "prompt": prompt, **kw})
            return "```python\nx = 1\n```", {"eval_count": 10, "eval_duration": 1_000_000_000}

        for name, value in (("generate", generate), ("preflight", lambda *_a, **_k: None),
                            ("run_program", lambda *_a, **_k: (True, "pass"))):
            self.patch(self.runner, name, value)
        self.patch(sys, "stdout", io.StringIO())
        self.err = io.StringIO()
        self.patch(sys, "stderr", self.err)

    def patch(self, obj, name, value):
        p = mock.patch.object(obj, name, value)
        p.start()
        self.addCleanup(p.stop)

    def main(self, *argv: str) -> int:
        self.patch(sys, "argv", ["run-code.py", "--models", "lite", "--attempts", "1",
                                 "--out-root", self.out.name, *argv])
        return self.runner.main()

    def summary(self, suite: str) -> str:
        (path,) = Path(self.out.name).glob(f"*/{suite}/summary.md")
        return path.read_text()

    def test_the_default_run_is_the_fifteen_tasks_under_code(self):
        self.assertEqual(self.main(), 0)
        text = self.summary("code")
        self.assertTrue(text.startswith("# Coding benchmark"))
        self.assertIn("- Tasks: 15 (", text)
        self.assertNotIn("Thinking", text)
        self.assertEqual(list(Path(self.out.name).glob("*/reasoning")), [])

    def test_a_rule_run_is_written_under_reasoning_and_names_its_thinking_mode(self):
        self.assertEqual(self.main("--tasks", "merge_config", "double_booked"), 0)
        text = self.summary("reasoning")
        self.assertTrue(text.startswith("# Reasoning benchmark"), text[:60])
        self.assertIn("- Tasks: 2 (double_booked, merge_config)", text)
        self.assertTrue(list(Path(self.out.name).glob("*/reasoning/lite/merge_config-attempt-1.py")))
        self.assertIn("- Thinking: auto (off, unless a model is named with `:think`)", text)
        self.assertEqual(list(Path(self.out.name).glob("*/code")), [])
        self.assertEqual({c["think"] for c in self.calls}, {False})

    def test_thinking_on_is_sent_and_stated(self):
        self.assertEqual(self.main("--tasks", "merge_config", "--thinking", "on"), 0)
        self.assertIn("- Thinking: on", self.summary("reasoning"))
        self.assertEqual({c["think"] for c in self.calls}, {True})

    def test_mixing_the_two_groups_is_refused_before_any_call(self):
        self.assertEqual(self.main("--tasks", "two_sum", "merge_config"), 1)
        self.assertEqual(self.calls, [])
        self.assertEqual(list(Path(self.out.name).iterdir()), [])
        self.assertIn("merge_config", self.err.getvalue())

    def test_a_name_in_neither_group_is_refused(self):
        self.assertEqual(self.main("--tasks", "no_such_task"), 1)
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
