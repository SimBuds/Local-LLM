#!/usr/bin/env python3
"""
Unit tests for run-profile.py's --out-root passthrough. No runner is started:
dry runs print the commands, and the one real-run case patches subprocess.run.
Run with:

    python3 -m unittest eval/test_profile.py -v

Why this exists: without the passthrough a verification smoke run writes into
eval/runs/, and promote.py then publishes it as the README leaderboard.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

EVAL = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("run_profile", EVAL / "run-profile.py")
profile = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(profile)


def run_main(argv: list[str]) -> tuple[int, str]:
    out = io.StringIO()
    with mock.patch.object(sys, "argv", ["run-profile.py", *argv]), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        rc = profile.main()
    return rc, out.getvalue()


class DryRunTests(unittest.TestCase):
    def test_without_out_root_commands_are_unchanged(self):
        _, text = run_main(["smoke", "--models", "lite", "--dry-run"])
        expected = [" ".join([str(EVAL / step[0]), "--models", "lite", *step[1:]])
                    for step in profile.PROFILES["smoke"]]
        self.assertEqual(text.splitlines(), expected)
        self.assertNotIn("--out-root", text)

    def test_out_root_reaches_every_step(self):
        with tempfile.TemporaryDirectory() as d:
            _, text = run_main(["standard", "--models", "lite", "qwen",
                                "--out-root", d, "--dry-run"])
        lines = text.splitlines()
        self.assertEqual(len(lines), len(profile.PROFILES["standard"]))
        for line in lines:
            self.assertTrue(line.endswith(f"--out-root {d}"), line)

    def test_relative_out_root_is_made_absolute_once(self):
        with tempfile.TemporaryDirectory() as d:
            old = os.getcwd()
            os.chdir(d)
            try:
                _, text = run_main(["smoke", "--models", "lite",
                                    "--out-root", "scratch/v", "--dry-run"])
            finally:
                os.chdir(old)
            want = str(Path(d).resolve() / "scratch" / "v")
        for line in text.splitlines():
            self.assertTrue(line.endswith(f"--out-root {want}"), line)


class AgentSuiteTests(unittest.TestCase):
    """The agent suite runs in smoke and deep. `standard` waits on a measured cost."""

    def agent_lines(self, name: str, *extra: str) -> list[str]:
        _, text = run_main([name, "--models", "lite", "qwen", *extra, "--dry-run"])
        return [ln for ln in text.splitlines() if ln.startswith(str(EVAL / "run-agent.py"))]

    def test_smoke_runs_one_shell_and_one_desk_task_once_and_passes_out_root_through(self):
        with tempfile.TemporaryDirectory() as d:
            lines = self.agent_lines("smoke", "--out-root", d)
            self.assertEqual(lines, [f"{EVAL / 'run-agent.py'} --models lite qwen --tasks "
                                     f"fix_failing_test desk_cancel --attempts 1 --out-root {d}"])

    def test_deep_runs_the_whole_agent_suite_at_its_default_attempts(self):
        self.assertEqual(self.agent_lines("deep"),
                         [f"{EVAL / 'run-agent.py'} --models lite qwen"])

    def test_standard_does_not_run_the_agent_suite(self):
        self.assertEqual(self.agent_lines("standard"), [])

    def test_smoke_tasks_exist_in_the_task_table(self):
        sys.path.insert(0, str(EVAL))
        from agent_tasks import TASKS
        step = next(s for s in profile.PROFILES["smoke"] if s[0] == "run-agent.py")
        named = step[step.index("--tasks") + 1:step.index("--attempts")]
        self.assertEqual(len(named), 2)
        for key in named:
            self.assertIn(key, TASKS)


class QualityProfileTests(unittest.TestCase):
    """`quality` holds the suites built to separate models that tie on `standard`.
    It names tasks outside the default sets, so `standard` scores stay comparable."""

    def lines(self, name: str, *extra: str) -> list[str]:
        _, text = run_main([name, "--models", "lite", "qwen", *extra, "--dry-run"])
        return text.splitlines()

    def test_quality_runs_every_grounded_writing_task_at_three_attempts(self):
        sys.path.insert(0, str(EVAL))
        from content_tasks import GROUNDED_TASKS
        self.assertEqual(self.lines("quality")[:1],
                         [f"{EVAL / 'run-content.py'} --models lite qwen --tasks "
                          f"{' '.join(GROUNDED_TASKS)} --attempts 3"])
        self.assertEqual(len(GROUNDED_TASKS), 14)

    def test_quality_runs_the_rule_heavy_coding_tasks_with_thinking_off_then_on(self):
        sys.path.insert(0, str(EVAL))
        from coding_tasks import RULE_TASKS, TASKS
        names = " ".join(t.name for t in RULE_TASKS)
        step = f"{EVAL / 'run-code.py'} --models lite qwen --tasks {names} --attempts "
        self.assertEqual(self.lines("quality")[1:3],
                         [step + "3", step + "2 --thinking on --timeout 300"])
        self.assertEqual(len(RULE_TASKS), 8)
        for name in ("smoke", "standard", "deep"):
            for step in profile.PROFILES[name]:
                self.assertFalse(set(step) & {t.name for t in RULE_TASKS}, (name, step))
        self.assertFalse({t.name for t in RULE_TASKS} & {t.name for t in TASKS})

    def test_quality_runs_the_multi_hop_json_tasks_at_max_pressure(self):
        sys.path.insert(0, str(EVAL))
        from json_tasks import LONG_TASKS, TASKS as JSON_TASKS
        names = ["chain_trace_2x3", "chain_trace_3x3", "ledger_match_12x24", *LONG_TASKS]
        self.assertEqual(len(names), 9)
        # One attempt: the JSON suite runs at temperature 0, so repeats barely differ.
        self.assertEqual(self.lines("quality")[3:4],
                         [f"{EVAL / 'run-json.py'} --models lite qwen --tasks {' '.join(names)} "
                          "--attempts 1 --context-pressure max --timeout 600"])
        for name in names[:3]:
            self.assertIn(name, JSON_TASKS)
        for name in ("smoke", "standard"):
            for step in profile.PROFILES[name]:
                self.assertNotIn("max", step, (name, step))

    def test_quality_ends_with_the_long_agent_tasks_at_raised_limits(self):
        sys.path.insert(0, str(EVAL))
        from agent_tasks import LONG_TASKS, TASKS as AGENT_TASKS
        self.assertEqual(self.lines("quality")[4:],
                         [f"{EVAL / 'run-agent.py'} --models lite qwen --tasks {' '.join(LONG_TASKS)} "
                          "--attempts 2 --max-steps 60 --wall-clock 1800 --num-predict 8192"])
        self.assertFalse(set(LONG_TASKS) & set(AGENT_TASKS))
        for name in ("smoke", "standard", "deep"):
            for step in profile.PROFILES[name]:
                self.assertFalse(set(step) & set(LONG_TASKS), (name, step))

    def test_quality_passes_out_root_through(self):
        with tempfile.TemporaryDirectory() as d:
            for line in self.lines("quality", "--out-root", d):
                self.assertTrue(line.endswith(f"--out-root {d}"), line)

    def test_quality_content_tasks_are_grounded_ones_and_standard_names_none(self):
        sys.path.insert(0, str(EVAL))
        from content_tasks import GROUNDED_TASKS
        step = next(s for s in profile.PROFILES["quality"] if s[0] == "run-content.py")
        for key in step[step.index("--tasks") + 1:step.index("--attempts")]:
            self.assertIn(key, GROUNDED_TASKS)
        for name in ("smoke", "standard", "deep"):
            for step in profile.PROFILES[name]:
                self.assertFalse(set(step) & set(GROUNDED_TASKS), (name, step))


class JudgedSuiteTests(unittest.TestCase):
    """Learn and tutor left `standard` on 2026-11-20: they were about 70% of its
    runtime. `judged` runs them at one judge repeat, and `deep` keeps three."""

    JUDGED = ("run-learn.py", "run-tutor.py")

    def lines(self, name: str, *extra: str) -> list[str]:
        _, text = run_main([name, "--models", "lite", "qwen", *extra, "--dry-run"])
        return text.splitlines()

    def scripts(self, name: str) -> list[str]:
        return [Path(ln.split()[0]).name for ln in self.lines(name)]

    def test_standard_runs_the_six_deterministic_suites_and_no_judged_one(self):
        self.assertEqual(self.scripts("standard"),
                         ["run-speed.py", "run-code.py", "run-content.py",
                          "run-persona.py", "run-json.py", "run-tools.py"])

    def test_judged_runs_learn_and_tutor_at_one_judge_repeat(self):
        self.assertEqual(self.lines("judged"),
                         [f"{EVAL / script} --models lite qwen --judge-repeats 1"
                          for script in self.JUDGED])

    def test_judged_passes_out_root_to_both_steps(self):
        with tempfile.TemporaryDirectory() as d:
            lines = self.lines("judged", "--out-root", d)
        self.assertEqual(len(lines), 2)
        for line in lines:
            self.assertTrue(line.endswith(f"--out-root {d}"), line)

    def test_deep_keeps_both_judged_suites_at_the_default_repeats(self):
        judged = [ln for ln in self.lines("deep") if Path(ln.split()[0]).name in self.JUDGED]
        self.assertEqual(judged, [f"{EVAL / script} --models lite qwen --attempts 5"
                                  for script in self.JUDGED])

    def test_smoke_runs_no_judged_suite(self):
        self.assertFalse(set(self.scripts("smoke")) & set(self.JUDGED))

    def test_vision_is_the_image_suite_alone_at_three_attempts(self):
        # Its own profile: every step gets the same --models, and run-vision.py
        # refuses a model served without a projector.
        self.assertEqual(profile.PROFILES["vision"], [["run-vision.py", "--attempts", "3"]])
        rc, out = run_main(["vision", "--models", "qwen4", "--dry-run"])
        self.assertEqual(rc, 0)
        self.assertEqual(out.strip().splitlines(),
                         [f"{EVAL / 'run-vision.py'} --models qwen4 --attempts 3"])

    def test_no_other_profile_runs_the_image_suite(self):
        for name, steps in profile.PROFILES.items():
            if name != "vision":
                self.assertNotIn("run-vision.py", [s[0] for s in steps], name)

    def test_an_unknown_profile_is_refused(self):
        with self.assertRaises(SystemExit) as cm:
            run_main(["routine", "--models", "lite", "--dry-run"])
        self.assertEqual(cm.exception.code, 2)


class LeaderboardRefreshAdviceTests(unittest.TestCase):
    """promote.py tells the reader how to refresh rows. Since learn and tutor left
    `standard`, a `standard` pass alone no longer refreshes every row."""

    BOTH = "`./eval/run-profile.py standard` and `judged`"

    def setUp(self):
        sys.path.insert(0, str(EVAL))
        import promote
        self.promote = promote
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.runs = Path(self._tmp.name)
        patch = mock.patch.object(promote, "RUNS", self.runs)
        patch.start()
        self.addCleanup(patch.stop)

    def write(self, stamp: str, suite: str, column: str) -> None:
        d = self.runs / stamp / suite
        d.mkdir(parents=True)
        (d / "summary.md").write_text(
            f"| Rank | Model | {column} |\n|---|---|---|\n| 1 | `lite` | 9 |\n",
            encoding="utf-8")

    def test_with_no_runs_the_block_names_both_profiles(self):
        block, warnings = self.promote.build_block(None)
        self.assertEqual(warnings, ["no runs found"])
        self.assertIn("run-profile.py standard --models", block)
        self.assertIn("`judged`", block)

    def test_a_stale_judged_row_is_told_to_rerun_both_profiles(self):
        self.write("20261119T000000Z", "learn", "Teach /10")
        self.write("20261120T000000Z", "speed", "Gen tok/s")
        block, warnings = self.promote.build_block(None)
        stale = [w for w in warnings if w.startswith("stale suites")]
        self.assertEqual(len(stale), 1, warnings)
        self.assertIn("learn", stale[0])
        self.assertIn("run-profile.py standard and judged", stale[0])
        self.assertIn(self.BOTH, block)


class RealRunTests(unittest.TestCase):
    def test_summaries_are_listed_from_the_out_root_and_eval_runs_is_untouched(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d).resolve() / "repo"

            def fake_run(cmd, *a, **k):
                root = Path(cmd[cmd.index("--out-root") + 1])
                self.assertEqual(root, expected_root)
                stamp = root / "20260925T000000Z" / Path(cmd[1]).stem.removeprefix("run-")
                stamp.mkdir(parents=True, exist_ok=True)
                summary = stamp / "summary.md"
                summary.write_text("# fake\n", encoding="utf-8")
                expected.append(summary)
                return mock.Mock(returncode=0)

            for expected_root in (repo / "scratch", repo.parent / "external"):
                with self.subTest(root=expected_root):
                    expected = []
                    before = sorted(profile.RUNS.iterdir()) if profile.RUNS.is_dir() else []
                    with mock.patch.object(profile, "EVAL_DIR", repo / "eval"), \
                            mock.patch.object(profile.subprocess, "run", side_effect=fake_run):
                        rc, text = run_main(["smoke", "--models", "lite", "--out-root", str(expected_root)])
                    self.assertEqual(rc, 0)
                    after = sorted(profile.RUNS.iterdir()) if profile.RUNS.is_dir() else []
                    self.assertEqual(before, after, "a run with --out-root changed eval/runs/")
                    listed = [Path(line.strip()) for line in text.splitlines()
                              if line.strip().endswith("summary.md")]
                    self.assertEqual(len(listed), len(profile.PROFILES["smoke"]))
                    self.assertCountEqual([(repo / path).resolve() for path in listed], expected)
                    for path in listed:
                        self.assertEqual(path.is_absolute(), expected_root.parent != repo)


if __name__ == "__main__":
    unittest.main()
