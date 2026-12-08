#!/usr/bin/env python3
"""
Tests for scripts/_probe.py's core dump guard.

Run: python3 -m unittest discover -s eval -p 'test_*.py'

On 2026-12-07 a spike test at a split that did not fit aborted five times with
CUDA out of memory, and systemd-coredump dumped a 21 GB llama-server each time.
A scratch server that is expected to die must start with core dumps off.
"""

from __future__ import annotations

import re
import resource
import subprocess
import sys
import unittest
from pathlib import Path

EVAL = Path(__file__).resolve().parent
REPO = EVAL.parent
sys.path.insert(0, str(REPO / "scripts"))
import _probe  # noqa: E402

REPORT = "import resource; print(*resource.getrlimit(resource.RLIMIT_CORE))"


def child_limit(**popen) -> tuple[int, int]:
    out = subprocess.run([sys.executable, "-c", REPORT], capture_output=True,
                         text=True, check=True, **popen).stdout.split()
    return int(out[0]), int(out[1])


class NoCoreDump(unittest.TestCase):
    def setUp(self):
        self.before = resource.getrlimit(resource.RLIMIT_CORE)
        if self.before[0] == 0:
            self.skipTest("this shell already has core dumps off, so the hook shows nothing")

    def test_child_started_with_the_hook_cannot_dump(self):
        self.assertEqual(child_limit(preexec_fn=_probe.no_core_dump), (0, 0))

    def test_child_started_without_the_hook_keeps_the_inherited_limit(self):
        self.assertEqual(child_limit(), self.before)

    def test_the_hook_leaves_the_parent_alone(self):
        child_limit(preexec_fn=_probe.no_core_dump)
        self.assertEqual(resource.getrlimit(resource.RLIMIT_CORE), self.before)


class SpawnSites(unittest.TestCase):
    """Every scratch llama-server these two tools start must carry the hook."""

    def spawns(self, path: Path) -> list[str]:
        text = path.read_text(encoding="utf-8")
        # Each Popen call up to its closing line. The VRAM holder in spike-test
        # is a Python child, not a server, and is told apart by sys.executable.
        calls = re.findall(r"subprocess\.Popen\((?:.|\n)*?\)\n", text)
        return [c for c in calls if "sys.executable" not in c]

    def test_spike_test_router_starts_with_the_hook(self):
        calls = self.spawns(EVAL / "spike-test.py")
        self.assertTrue(calls, "no server Popen found in spike-test.py")
        for c in calls:
            self.assertIn("preexec_fn=no_core_dump", c)

    def test_add_model_probe_starts_with_the_hook(self):
        calls = self.spawns(REPO / "add-model")
        self.assertTrue(calls, "no server Popen found in add-model")
        for c in calls:
            self.assertIn("preexec_fn=no_core_dump", c)


if __name__ == "__main__":
    unittest.main()
