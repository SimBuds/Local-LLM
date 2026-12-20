#!/usr/bin/env python3
"""
Unit tests for promote.py's choice of which run feeds each leaderboard row.
No router and no real run folder: `promote.RUNS` points at a temp dir. Run with:

    python3 -m unittest eval/test_promote.py -v

Why this exists: the README leaderboard is the newest summary per suite, so
which run counts as "newest" and which rows are flagged as older decides what
the README says.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import promote  # noqa: E402


class RunsDirCase(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.runs = Path(td.name)
        patch = mock.patch.object(promote, "RUNS", self.runs)
        patch.start()
        self.addCleanup(patch.stop)

    def write(self, stamp: str, suite: str, column: str, value: str, head: str = "") -> None:
        d = self.runs / stamp / suite
        d.mkdir(parents=True)
        (d / "summary.md").write_text(
            f"{head}| Rank | Model | {column} |\n|---|---|---|\n| 1 | `lite` | {value} |\n",
            encoding="utf-8")

    def json_run(self, stamp: str, score: str, pressure: str | None) -> None:
        head = "" if pressure is None else (
            f"- Context pressure: **{pressure}** (×1.0 normal doc length), "
            f"needle position: default\n\n")
        self.write(stamp, "json", "Score", score, head)

    def row(self, block: str, label: str) -> str:
        rows = [ln for ln in block.splitlines() if ln.startswith(f"| {label} |")]
        self.assertEqual(len(rows), 1, block)
        return rows[0]


class PromotionCliTests(RunsDirCase):
    STAMP = "20261120T010000Z"

    def setUp(self):
        super().setUp()
        root = self.runs
        self.runs = root / "eval/runs"
        self.runs.mkdir(parents=True)
        self.script = root / "eval/promote.py"
        shutil.copy(promote.__file__, self.script)
        self.readme = root / "README.md"
        self.original = f"before\n{promote.START}\nold scores\n{promote.END}\nafter\n".encode()
        self.readme.write_bytes(self.original)

    def cli(self, *args):
        return subprocess.run([sys.executable, str(self.script), *args],
                              capture_output=True, text=True, timeout=10)

    def assert_rejected(self, diagnostic, *args):
        for mode in ([], ["--check"], ["--dry-run"]):
            with self.subTest(mode=mode):
                self.readme.write_bytes(self.original)
                result = self.cli(*args, *mode)
                self.assertEqual(self.readme.read_bytes(), self.original)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("Traceback", result.stderr)
                self.assertIn(diagnostic, result.stderr)
                self.assertNotIn(promote.START, result.stdout)

    def manifest(self, stamp):
        files = {k: {"name": k + ".gguf", "size": 20, "mtime_ns": 123}
                 for k in ("model", "spec-draft-model", "mmproj")}
        model = {"build_info": "b123", "prompt_sha256": "a" * 64, "files": files,
                 "launch": {"temp": "0.2", "ctx-size": "131072", "n-cpu-moe": "28"}}
        data = {"version": 1, "run_id": stamp, "output_class": "official",
                "revision": "b" * 40, "dirty": False, "models": {"lite": model}}
        path = self.runs / stamp / "manifest.json"
        path.write_text(json.dumps(data))
        return path, data

    def test_legacy_and_mixed_lineups_remain_visible(self):
        self.write(self.STAMP, "speed", "Gen tok/s", "80")
        self.write(self.STAMP, "code", "Passed", "4/5")
        path = self.runs / self.STAMP / "code/summary.md"
        path.write_text(path.read_text().replace("lite", "qwen"))
        result = self.cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        for text in ("Unverified", "Different model lineups"):
            self.assertIn(text, self.readme.read_text())
            self.assertIn(text, result.stderr)
        self.assertIn("4/5", self.readme.read_text())

    def test_scratch_is_skipped_and_cannot_be_pinned(self):
        later = self.STAMP + "-1"
        self.write(self.STAMP, "speed", "Gen tok/s", "80")
        self.write(later, "speed", "Gen tok/s", "99")
        path, data = self.manifest(later)
        data["output_class"] = "scratch"
        path.write_text(json.dumps(data))
        result = self.cli("--dry-run")
        self.assertIn(self.STAMP + "/speed", result.stdout)
        self.assertNotIn(later, result.stdout)
        self.assert_rejected("scratch", "--run", later)

    def test_invalid_manifest_stops_promotion(self):
        self.write(self.STAMP, "speed", "Gen tok/s", "80")
        path, data = self.manifest(self.STAMP)
        for raw in ("{", "[]", "{}", json.dumps(dict(data, version=2)),
                    json.dumps(dict(data, run_id="wrong")), json.dumps(dict(data, dirty=1)),
                    json.dumps(dict(data, models={"lite": []})),
                    json.dumps(data).replace('"size": 20', '"size": -1'),
                    json.dumps(data).replace('"temp": "0.2"', '"temp": true'),
                    json.dumps(data).replace('"size": 20', '"size": "bad"')):
            with self.subTest(raw=raw):
                path.write_text(raw)
                self.assert_rejected(str(path))

    def test_conflicting_known_inputs_block_all_modes(self):
        later = self.STAMP + "-1"
        self.write(self.STAMP, "speed", "Gen tok/s", "80")
        self.write(later, "code", "Passed", "4/5")
        self.manifest(self.STAMP)
        for field, value in (("prompt_sha256", "c" * 64), ("build_info", "b124"),
                             ("files.model.name", "other.gguf"), ("files.mmproj.size", 30),
                             ("files.spec-draft-model.mtime_ns", 456),
                             ("launch.temp", "0.4"), ("launch.n-cpu-moe", "22")):
            with self.subTest(field=field):
                path, data = self.manifest(later)
                item = data["models"]["lite"]
                *parents, key = field.split(".")
                for parent in parents:
                    item = item[parent]
                item[key] = value
                path.write_text(json.dumps(data))
                self.assert_rejected(field)
        pinned = self.cli("--run", later, "--dry-run")
        self.assertEqual(pinned.returncode, 0, pinned.stderr)
        self.assertIn("4/5", pinned.stdout)

    def test_missing_launch_evidence_is_visible_even_for_a_pin(self):
        self.write(self.STAMP, "speed", "Gen tok/s", "80")
        path, data = self.manifest(self.STAMP)
        data["models"]["lite"]["launch"] = {"ctx-size": "131072"}
        path.write_text(json.dumps(data))
        result = self.cli("--run", self.STAMP, "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Incomplete", result.stdout)

    def test_matching_inputs_and_uncertain_evidence(self):
        later = self.STAMP + "-1"
        self.write(self.STAMP, "speed", "Gen tok/s", "80")
        self.write(later, "code", "Passed", "4/5")
        self.manifest(self.STAMP)
        path, data = self.manifest(later)
        result = self.cli("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        data.update(revision="c" * 40, dirty=True)
        data["models"]["lite"]["build_info"] = None
        path.write_text(json.dumps(data))
        result = self.cli("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        for text in ("Incomplete", "Different Git revisions", "Uncommitted"):
            self.assertIn(text, result.stdout)
            self.assertIn(text, result.stderr)

    def test_failed_write(self):
        self.write(self.STAMP, "speed", "Gen tok/s", "80")
        before = set(self.readme.parent.iterdir())
        # Limit only this scratch process. Ignore SIGXFSZ so the write raises OSError.
        script = """import resource, runpy, signal, sys
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
resource.setrlimit(resource.RLIMIT_FSIZE, (32, 32))
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""
        result = subprocess.run([sys.executable, "-B", "-c", script, str(self.script)],
                                capture_output=True, text=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("File too large", result.stderr)
        self.assertEqual(self.readme.read_bytes(), self.original)
        self.assertEqual(set(self.readme.parent.iterdir()), before)

    def test_atomic_replacement(self):
        self.write(self.STAMP, "speed", "Gen tok/s", "80")
        self.readme.chmod(0o640)
        inode = self.readme.stat().st_ino
        result = self.cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotEqual(self.readme.stat().st_ino, inode)
        self.assertEqual(self.readme.stat().st_mode & 0o777, 0o640)
        self.assertIn("80", self.readme.read_text())

    def test_no_runs_or_missing_pin(self):
        self.assert_rejected("no runs found")
        self.write(self.STAMP, "speed", "Gen tok/s", "80")
        self.assert_rejected("20261121T010000Z", "--run", "20261121T010000Z")

    def test_reject_invalid_summary_even_alongside_good_results(self):
        path = self.runs / self.STAMP / "code/summary.md"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"")
        self.assert_rejected(str(path))
        self.write(self.STAMP, "speed", "Gen tok/s", "80")
        table = b"| Rank | Model | Passed |\n|---|---|---|\n| 1 | lite | 4/5 |\n"
        for data in (b"no table", b"\xff", table + b"| 2 | qwen |\n",
                     table + b"| 2 |  | 3/5 |\n", table + b"| 2 | lite | 2/5 |\n",
                     table.replace(b"4/5", b""), table.replace(b"Passed", b"Avg s"),
                     table.replace(b"---", b"bad")):
            with self.subTest(data=data):
                path.write_bytes(data)
                self.assert_rejected(str(path))

    def test_invalid_stamp(self):
        for stamp in ("20260230T010000Z", self.STAMP + "-oops", self.STAMP + "-0"):
            with self.subTest(stamp=stamp):
                self.write(stamp, "speed", "Gen tok/s", "80")
                self.assert_rejected(stamp, "--run", stamp)

    def test_newer_score_keeps_first_seen_suite_order(self):
        self.write(self.STAMP, "speed", "Gen tok/s", "80")
        self.write(self.STAMP + "-1", "code", "Passed", "4/5")
        self.write(self.STAMP + "-2", "speed", "Gen tok/s", "90")
        path = self.runs / (self.STAMP + "-1") / "code/summary.md"
        path.write_text(path.read_text().replace("lite", "qwen"))
        result = self.cli("--dry-run")
        self.assertIn("| Suite | Winner | `lite` | `qwen` |", result.stdout)
        self.assertIn("90", result.stdout)

    def test_numeric_suffix_order_and_pin(self):
        for suffix in ("-9", "-10"):
            self.write(self.STAMP + suffix, "speed", "Gen tok/s", suffix[1:])
        preview = self.cli("--dry-run")
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertIn(self.STAMP + "-10/speed", preview.stdout)
        self.assertEqual(self.readme.read_bytes(), self.original)
        result = self.cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(preview.stdout.strip(), self.readme.read_text())
        self.assertEqual(self.cli("--check").returncode, 0)
        pinned = self.cli("--run", self.STAMP + "-9", "--dry-run")
        self.assertIn(self.STAMP + "-9/speed", pinned.stdout)


class JsonPressureTests(RunsDirCase):
    """Only a normal-pressure JSON run is the leaderboard's JSON row. A
    `--context-pressure high` pass that finished last used to replace it."""

    LABEL = "JSON / long-context"

    def test_a_newer_high_pressure_run_does_not_replace_the_normal_one(self):
        self.json_run("20261120T010000Z", "90%", "normal")
        self.json_run("20261120T040000Z", "70%", "high")
        self.assertEqual(promote.newest_runs(None)["json"][0], "20261120T010000Z")
        block, _ = promote.build_block(None)
        self.assertIn("90%", self.row(block, self.LABEL))
        self.assertNotIn("70%", block)

    def test_a_newer_medium_pressure_run_does_not_replace_the_normal_one(self):
        self.json_run("20261120T010000Z", "90%", "normal")
        self.json_run("20261120T040000Z", "80%", "medium")
        self.assertEqual(promote.newest_runs(None)["json"][0], "20261120T010000Z")

    def test_the_newest_normal_run_still_wins_among_normal_runs(self):
        self.json_run("20261120T010000Z", "90%", "normal")
        self.json_run("20261120T040000Z", "80%", "normal")
        self.assertEqual(promote.newest_runs(None)["json"][0], "20261120T040000Z")

    def test_with_only_a_pressure_run_the_json_row_says_not_run(self):
        self.write("20261120T010000Z", "speed", "Gen tok/s", "100")
        self.json_run("20261120T040000Z", "70%", "high")
        self.assertNotIn("json", promote.newest_runs(None))
        block, _ = promote.build_block(None)
        self.assertIn("_not run_", self.row(block, self.LABEL))

    def test_a_summary_with_no_pressure_line_counts_as_normal(self):
        self.json_run("20261120T010000Z", "90%", None)
        self.assertEqual(promote.newest_runs(None)["json"][0], "20261120T010000Z")

    def test_another_suite_is_not_filtered_by_a_pressure_line(self):
        self.write("20261120T010000Z", "speed", "Gen tok/s", "100",
                   "- Context pressure: **high**\n\n")
        self.assertIn("speed", promote.newest_runs(None))


class StaleWindowTests(RunsDirCase):
    """A row is flagged as older when its run began more than STALE_AFTER_HOURS
    before the newest run. The old rule compared UTC days, so a pass that ran
    through midnight flagged its own earlier suites."""

    def stale(self) -> list[str]:
        _, warnings = promote.build_block(None)
        hits = [w for w in warnings if w.startswith("stale suites")]
        self.assertLessEqual(len(hits), 1, warnings)
        return hits

    def test_a_pass_that_crosses_midnight_utc_is_one_pass(self):
        self.write("20261119T230000Z", "code", "Passed", "40/45")
        self.write("20261120T010000Z", "speed", "Gen tok/s", "100")
        self.assertEqual(self.stale(), [])
        block, _ = promote.build_block(None)
        self.assertNotIn("⚠", block)

    def test_a_run_thirteen_hours_older_is_flagged_across_days(self):
        self.write("20261119T120000Z", "code", "Passed", "40/45")
        self.write("20261120T010000Z", "speed", "Gen tok/s", "100")
        hits = self.stale()
        self.assertEqual(len(hits), 1)
        self.assertIn("code", hits[0])
        self.assertNotIn("speed", hits[0])
        block, _ = promote.build_block(None)
        self.assertIn("⚠", self.row(block, "Coding"))
        self.assertNotIn("⚠", self.row(block, "Speed"))

    def test_a_run_thirteen_hours_older_is_flagged_on_the_same_day(self):
        self.write("20261120T010000Z", "code", "Passed", "40/45")
        self.write("20261120T140000Z", "speed", "Gen tok/s", "100")
        hits = self.stale()
        self.assertEqual(len(hits), 1)
        self.assertIn("code", hits[0])

    def test_exactly_the_window_is_not_flagged(self):
        self.write("20261120T010000Z", "code", "Passed", "40/45")
        self.write("20261120T130000Z", "speed", "Gen tok/s", "100")
        self.assertEqual(self.stale(), [])

    def test_a_single_run_is_never_flagged(self):
        self.write("20261120T010000Z", "code", "Passed", "40/45")
        self.assertEqual(self.stale(), [])

    def test_the_warning_names_the_window(self):
        self.write("20261119T120000Z", "code", "Passed", "40/45")
        self.write("20261120T010000Z", "speed", "Gen tok/s", "100")
        block, _ = promote.build_block(None)
        self.assertIn(f"more than {promote.STALE_AFTER_HOURS} hours before the newest run", block)


if __name__ == "__main__":
    unittest.main()
