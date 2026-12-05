#!/usr/bin/env python3
"""
Unit tests for the workstation readings in _workstation.py, which
background-usage.py prints and the gateway stamps runs with. No GPU and no login session needed: the
nvidia-smi and loginctl text was captured from this box on 2026-12-04, and
/proc is a folder the tests write. Run with:

    python3 -m unittest eval/test_background_usage.py -v
"""

from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

# WORKSTATION_SRC points a mutation run at a scratch copy (AGENTS.md,
# project rules: a mutation harness never rewrites the tracked file).
_PATH = Path(os.environ.get("WORKSTATION_SRC",
                            Path(__file__).resolve().parent / "_workstation.py"))
_spec = importlib.util.spec_from_file_location("_workstation_under_test", _PATH)
bg = importlib.util.module_from_spec(_spec)
# Registered before it runs: dataclasses look their module up in sys.modules.
sys.modules[_spec.name] = bg
_spec.loader.exec_module(bg)

# `loginctl show-session ID -p Type -p Class -p LockedHint`, the graphical
# session while locked, and the systemd user manager's own session.
DESKTOP_LOCKED = "Type=wayland\nClass=user\nLockedHint=yes\n"
DESKTOP_OPEN = "Type=wayland\nClass=user\nLockedHint=no\n"
MANAGER = "Type=unspecified\nClass=manager\nLockedHint=no\n"

# `nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits` and
# `--query-compute-apps=pid,process_name,used_memory`, with qwen loaded.
SMI_TOTAL = "6718\n"
SMI_APPS = ("1502, /usr/bin/kwin_wayland, 97\n"
            "7634, /usr/share/code/code, 77\n"
            "538355, /home/casey/src/llama.cpp/build/bin/llama-server, 5934\n")

MEMINFO = ("MemTotal:       32756636 kB\nMemAvailable:    8968192 kB\n"
           "SwapTotal:      16777212 kB\nSwapFree:       13198332 kB\n")


def stat_line(pid: int, name: str, utime: int, stime: int, rss_pages: int) -> str:
    """One /proc/<pid>/stat line with the fields the script reads in place."""
    fields = ["S"] + ["0"] * 10 + [str(utime), str(stime)] + ["0"] * 8 + [str(rss_pages)]
    return f"{pid} ({name}) " + " ".join(fields) + " 0 0\n"


class LockStateTests(unittest.TestCase):
    def test_locked_desktop_is_locked(self):
        self.assertEqual(bg.lock_state([MANAGER, DESKTOP_LOCKED]), "locked")

    def test_unlocked_desktop_is_in_use(self):
        self.assertEqual(bg.lock_state([DESKTOP_OPEN, MANAGER]), "in use")

    def test_the_manager_session_never_decides(self):
        # Its LockedHint is always "no", which would read as "in use".
        self.assertEqual(bg.lock_state([MANAGER]), "unknown")

    def test_no_session_is_unknown(self):
        self.assertEqual(bg.lock_state([]), "unknown")

    def test_a_session_without_the_hint_is_unknown(self):
        self.assertEqual(bg.lock_state(["Type=wayland\nClass=user\n"]), "unknown")

    def test_x11_counts_as_a_desktop(self):
        self.assertEqual(bg.lock_state(["Type=x11\nClass=user\nLockedHint=yes\n"]), "locked")


class GpuTests(unittest.TestCase):
    def test_other_use_is_the_card_total_less_llama(self):
        # 6718 on the card, 5934 of it llama-server. The 174 MiB of listed
        # desktop apps is less than the 784 left over, because the compositor's
        # display memory is on the card but in no process row.
        self.assertEqual(bg.gpu_other(SMI_TOTAL, SMI_APPS), 784)

    def test_no_llama_server_means_everything_is_other(self):
        apps = "1502, /usr/bin/kwin_wayland, 97\n"
        self.assertEqual(bg.gpu_other("1104\n", apps), 1104)

    def test_llama_perplexity_counts_as_llama(self):
        apps = "9, /home/casey/src/llama.cpp/build/bin/llama-perplexity, 3000\n"
        self.assertEqual(bg.gpu_other("3800\n", apps), 800)

    def test_unreadable_total_is_none_not_zero(self):
        self.assertIsNone(bg.gpu_other("", SMI_APPS))
        self.assertIsNone(bg.gpu_other("[N/A]\n", SMI_APPS))

    def test_a_malformed_app_row_is_skipped(self):
        self.assertEqual(bg.gpu_other("1000\n", "garbage\n1, /x/llama-server, 400\n"), 600)


class ProcTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.proc = Path(self.tmp.name)

    def add(self, pid: int, name: str, utime: int, stime: int, rss_pages: int) -> None:
        (self.proc / str(pid)).mkdir()
        (self.proc / str(pid) / "stat").write_text(stat_line(pid, name, utime, stime, rss_pages))

    def test_llama_processes_are_left_out(self):
        self.add(10, "plasmashell", 5, 5, 1000)
        self.add(11, "llama-server", 900, 100, 5_000_000)
        self.assertEqual([p.name for p in bg.other_procs(self.proc)], ["plasmashell"])

    def test_ticks_and_rss_are_read(self):
        self.add(10, "code", 7, 3, 2560)
        (p,) = bg.other_procs(self.proc)
        self.assertEqual((p.pid, p.ticks), (10, 10))
        self.assertEqual(p.rss_bytes, 2560 * os.sysconf("SC_PAGE_SIZE"))

    def test_a_name_with_spaces_and_brackets_parses(self):
        self.add(12, "Web Content (x)", 1, 1, 10)
        self.assertEqual(bg.other_procs(self.proc)[0].name, "Web Content (x)")

    def test_a_process_that_exited_is_skipped(self):
        self.add(10, "code", 1, 1, 10)
        (self.proc / "13").mkdir()          # the folder is there, its stat is gone
        (self.proc / "self").mkdir()        # not a pid
        self.assertEqual([p.pid for p in bg.other_procs(self.proc)], [10])


class ReadingTests(unittest.TestCase):
    def test_meminfo_gives_swap_in_use(self):
        self.assertEqual(bg.swap_used_mib(MEMINFO), (16777212 - 13198332) // 1024)

    def test_meminfo_without_swap_lines_is_none(self):
        self.assertIsNone(bg.swap_used_mib("MemTotal: 1 kB\n"))

    def test_cpu_share_is_of_the_whole_box(self):
        P = bg.Proc
        before = [P(1, "a", 100, 0), P(2, "b", 50, 0)]
        after = [P(1, "a", 340, 0), P(2, "b", 50, 0), P(3, "new", 999, 0)]
        # 240 ticks at 100 Hz over 2 s on 24 threads is 5 %. A process first
        # seen in `after` has no earlier reading, so it adds nothing.
        self.assertAlmostEqual(bg.cpu_share(before, after, seconds=2.0, hz=100, threads=24), 5.0)

    def test_cpu_share_ignores_a_process_that_left(self):
        P = bg.Proc
        self.assertEqual(bg.cpu_share([P(1, "a", 100, 0)], [], 2.0, 100, 24), 0.0)


class RowTests(unittest.TestCase):
    def sample(self, gpu, ram, cpu, swap):
        return bg.Reading(gpu_other_mib=gpu, ram_other_mib=ram, cpu_other_pct=cpu, swap_used_mib=swap)

    def test_row_shows_min_median_max(self):
        readings = [self.sample(790, 2400, 0.2, 3500), self.sample(757, 1800, 0.04, 3200),
                    self.sample(795, 2700, 2.9, 3900)]
        row = bg.row("2026-12-04 20:51", "locked", readings)
        self.assertEqual(row, "| 2026-12-04 20:51 | locked | 3 | 757 / 790 / 795 | "
                              "1800 / 2400 / 2700 | 0.04 / 0.20 / 2.90 | 3200 / 3500 / 3900 |")

    def test_unreadable_gpu_is_said_and_the_rest_still_prints(self):
        row = bg.row("t", "in use", [self.sample(None, 2000, 1.0, 0)] * 2)
        self.assertIn("| unreadable |", row)
        self.assertIn("| 2000 / 2000 / 2000 |", row)

    def test_a_partly_unreadable_column_uses_what_was_read(self):
        row = bg.row("t", "locked", [self.sample(None, 1, 1.0, 1), self.sample(800, 1, 1.0, 1)])
        self.assertIn("| 800 / 800 / 800 |", row)

    def test_no_readings_is_an_error_not_an_empty_row(self):
        with self.assertRaises(ValueError):
            bg.row("t", "locked", [])

    def test_header_has_one_cell_per_row_cell(self):
        row = bg.row("t", "locked", [self.sample(1, 1, 1.0, 1)])
        self.assertEqual(bg.HEADER.splitlines()[0].count("|"), row.count("|"))


if __name__ == "__main__":
    unittest.main()
