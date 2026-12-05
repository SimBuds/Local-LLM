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
import sys
import time

from _workstation import HEADER, read_lock_state, row, take

DEFAULT_SAMPLES = 10
DEFAULT_INTERVAL_S = 3.0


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
