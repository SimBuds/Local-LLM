#!/usr/bin/env python3
"""
background-usage: what the workstation uses besides llama-server, right now.

  ./eval/background-usage.py                      # 10 readings, 3 s apart
  ./eval/background-usage.py --samples 20 --interval 1
  ./eval/background-usage.py --no-header          # the row alone, to paste under an existing table

It prints one markdown table row: whether the desktop session is locked or in
use, then the GPU memory, RAM and CPU that everything except llama-server holds,
and the swap in use, each as min / median / max over the sample.

Why it exists: the pinned GPU/CPU splits are sized against what the desktop
holds, and a benchmark's timings depend on what else is running. Both differ
between Casey working at the desk and the box left locked (2026-12-04), so the
two states are measured the same way and recorded in TESTING.md, *Hardware*.

It only observes: it reads /proc, nvidia-smi and loginctl, and writes nothing.
"""

from __future__ import annotations

import argparse
import os
import statistics
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

DEFAULT_SAMPLES = 10
DEFAULT_INTERVAL_S = 3.0
CMD_TIMEOUT_S = 10
# llama-server and llama-perplexity are the benchmark, not the background.
LLAMA_PREFIX = "llama-"
DESKTOP_TYPES = ("wayland", "x11")

HEADER = ("| When (UTC) | Session | Readings | Other GPU, MiB | Other RAM, MiB | "
          "Other CPU, % of the box | Swap in use, MiB |\n"
          "|---|---|---:|---:|---:|---:|---:|")


@dataclass(frozen=True)
class Proc:
    pid: int
    name: str
    ticks: int        # user + system CPU time so far, in clock ticks
    rss_bytes: int


@dataclass(frozen=True)
class Reading:
    gpu_other_mib: int | None
    ram_other_mib: int | None
    cpu_other_pct: float | None
    swap_used_mib: int | None


# --- parsing (pure) -----------------------------------------------------------

def lock_state(sessions: list[str]) -> str:
    """"locked", "in use" or "unknown", from `loginctl show-session` texts.

    Only a graphical user session decides. The systemd user manager has a
    session of its own whose LockedHint is always "no", and reading that one
    would call a locked box in use.
    """
    for text in sessions:
        props = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
        if props.get("Class") == "user" and props.get("Type") in DESKTOP_TYPES:
            hint = props.get("LockedHint")
            if hint in ("yes", "no"):
                return "locked" if hint == "yes" else "in use"
    return "unknown"


def gpu_other(total_csv: str, apps_csv: str) -> int | None:
    """MiB on the card that llama processes do not hold. None when unreadable.

    The card total less llama's rows, not the sum of the other rows: the
    compositor's display memory is on the card and in no process row (784 MiB
    against 174 MiB of listed desktop apps, measured 2026-12-04).

    `total_csv` is `--query-gpu=memory.used`, `apps_csv` is
    `--query-compute-apps=pid,process_name,used_memory`, both noheader, nounits.
    """
    first = total_csv.strip().splitlines()[0].strip() if total_csv.strip() else ""
    if not first.isdigit():
        return None
    llama = 0
    for line in apps_csv.splitlines():
        cols = [c.strip() for c in line.split(",")]
        if (len(cols) == 3 and cols[2].isdigit()
                and os.path.basename(cols[1]).startswith(LLAMA_PREFIX)):
            llama += int(cols[2])
    return int(first) - llama


def other_procs(proc_root: Path = Path("/proc")) -> list[Proc]:
    """Every process except llama's. One that exits mid-read is skipped."""
    page = os.sysconf("SC_PAGE_SIZE")
    out = []
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text(encoding="utf-8", errors="replace")
            # The name sits in brackets and may itself hold spaces and brackets.
            name = stat[stat.index("(") + 1:stat.rindex(")")]
            fields = stat[stat.rindex(")") + 2:].split()
            proc = Proc(int(entry.name), name, int(fields[11]) + int(fields[12]),
                        int(fields[21]) * page)
        except (OSError, ValueError, IndexError):
            continue
        if not name.startswith(LLAMA_PREFIX):
            out.append(proc)
    return out


def swap_used_mib(meminfo: str) -> int | None:
    kib = {}
    for line in meminfo.splitlines():
        key, _, rest = line.partition(":")
        if key in ("SwapTotal", "SwapFree") and rest.split():
            kib[key] = int(rest.split()[0])
    if len(kib) != 2:
        return None
    return (kib["SwapTotal"] - kib["SwapFree"]) // 1024


def cpu_share(before: list[Proc], after: list[Proc], seconds: float, hz: int,
              threads: int) -> float:
    """CPU the processes used between two readings, as a % of the whole box.

    A process seen only in `after` has no earlier reading to subtract, so it
    adds nothing rather than its whole lifetime.
    """
    earlier = {p.pid: p.ticks for p in before}
    ticks = sum(p.ticks - earlier[p.pid] for p in after if p.pid in earlier)
    return 100.0 * ticks / hz / seconds / threads


def row(when: str, state: str, readings: list[Reading]) -> str:
    """One markdown row, each measure as min / median / max over what was read."""
    if not readings:
        raise ValueError("no readings to report")

    def cell(values: list, fmt: str) -> str:
        got = sorted(v for v in values if v is not None)
        if not got:
            return "unreadable"
        mid = statistics.median(got) if isinstance(got[0], float) else statistics.median_low(got)
        return " / ".join(format(v, fmt) for v in (got[0], mid, got[-1]))

    return (f"| {when} | {state} | {len(readings)} | "
            f"{cell([r.gpu_other_mib for r in readings], 'd')} | "
            f"{cell([r.ram_other_mib for r in readings], 'd')} | "
            f"{cell([r.cpu_other_pct for r in readings], '.2f')} | "
            f"{cell([r.swap_used_mib for r in readings], 'd')} |")


# --- reading the box ----------------------------------------------------------

def run(*cmd: str) -> str:
    """The command's stdout, or "" with the reason on stderr when it fails."""
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=CMD_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"warning: {cmd[0]} could not run ({e})", file=sys.stderr)
        return ""
    if done.returncode != 0:
        print(f"warning: {' '.join(cmd)} exited {done.returncode}: {done.stderr.strip()}",
              file=sys.stderr)
        return ""
    return done.stdout


def read_lock_state() -> str:
    ids = [line.split()[0] for line in run("loginctl", "list-sessions", "--no-legend").splitlines()
           if line.split()]
    return lock_state([run("loginctl", "show-session", sid, "-p", "Type", "-p", "Class",
                           "-p", "LockedHint") for sid in ids])


def read_gpu_other() -> int | None:
    return gpu_other(
        run("nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"),
        run("nvidia-smi", "--query-compute-apps=pid,process_name,used_memory",
            "--format=csv,noheader,nounits"))


def take(samples: int, interval: float) -> list[Reading]:
    hz, threads = os.sysconf("SC_CLK_TCK"), os.cpu_count() or 1
    readings = []
    before, t_before = other_procs(), time.monotonic()
    for _ in range(samples):
        time.sleep(interval)
        after, t_after = other_procs(), time.monotonic()
        try:
            meminfo = Path("/proc/meminfo").read_text(encoding="utf-8")
        except OSError:
            meminfo = ""
        readings.append(Reading(
            gpu_other_mib=read_gpu_other(),
            ram_other_mib=sum(p.rss_bytes for p in after) // 2**20,
            cpu_other_pct=cpu_share(before, after, t_after - t_before, hz, threads),
            swap_used_mib=swap_used_mib(meminfo)))
        before, t_before = after, t_after
    return readings


def positive(kind):
    def parse(text: str):
        value = kind(text)
        if value <= 0:
            raise argparse.ArgumentTypeError("must be above 0")
        return value
    return parse


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--samples", type=positive(int), default=DEFAULT_SAMPLES)
    ap.add_argument("--interval", type=positive(float), default=DEFAULT_INTERVAL_S,
                    help="seconds between readings")
    ap.add_argument("--no-header", action="store_true", help="print the row without the table header")
    args = ap.parse_args()

    state = read_lock_state()          # read first, so a sample is labelled by how it began
    when = time.strftime("%Y-%m-%d %H:%M", time.gmtime())
    readings = take(args.samples, args.interval)
    if not args.no_header:
        print(HEADER)
    print(row(when, state, readings))
    return 0


if __name__ == "__main__":
    sys.exit(main())
