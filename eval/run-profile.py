#!/usr/bin/env python3
"""
Profile wrapper: run a named benchmark profile instead of remembering six
command lines. Profiles are the documented way to run routine comparisons;
the underlying runners stay independently usable for targeted sweeps.

Profiles:
  smoke     fast sanity check after a model rebuild or runner change (~5-10 min)
  standard  the routine comparison on the six deterministic suites; trims
            code/content/persona to 3 attempts to keep the task set tractable
  judged    the two judge-scored suites, learn and tutor, at one judge repeat
  quality   suites built to separate models that tie on `standard`: grounded
            writing (<UTC>/writing/), rule-heavy coding with thinking off and on
            (<UTC>/reasoning/), nine long-context JSON tasks at max pressure, and
            a repo-scale agent task (<UTC>/longagent/)
  vision    the image suite alone (<UTC>/vision/), for models served with a
            vision projector. Its own profile because every step gets the same
            --models, and run-vision.py refuses a model that cannot see
  deep      several-hour confidence run: full attempts everywhere, the judged
            suites at three repeats, plus medium and high context-pressure sweeps

Learn and tutor were part of `standard` until 2026-11-20, when they were about
70% of its runtime (78 of 111 minutes with four models). Their runtime scales
with the MODEL COUNT SQUARED, not linearly: run-learn/run-tutor generate
N models × tasks × attempts responses, and each is then graded by N-1 judges ×
--judge-repeats calls. `judged` grades each response once per judge, which gives
up the median that damps judge noise, so settle a close call with `deep`.

Usage:
  ./eval/run-profile.py smoke --models gemma qwen qwen4 lite
  ./eval/run-profile.py standard --models gemma qwen qwen4 lite
  ./eval/run-profile.py judged --models gemma qwen qwen4 lite
  ./eval/run-profile.py deep --models gemma qwen qwen4 lite
  ./eval/run-profile.py vision --models gemma qwen qwen4 lite
  ./eval/run-profile.py standard --models gemma qwen qwen4 lite --dry-run  # show commands

Each underlying runner still writes its own eval/runs/<UTC>/<suite>/ directory;
the wrapper lists every summary.md the profile produced at the end. A failed
step does not abort the profile; failures are reported and set the exit code.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

EVAL_DIR = Path(__file__).resolve().parent
RUNS = EVAL_DIR / "runs"

# Each step: runner script + profile-specific flags (--models is appended).
PROFILES: dict[str, list[list[str]]] = {
    "smoke": [
        ["run-speed.py", "--num-predict", "128"],
        ["run-code.py", "--tasks", "two_sum", "calc", "--attempts", "2"],
        ["run-content.py", "--tasks", "seo_product", "--attempts", "2"],
        ["run-persona.py", "--tasks", "identity", "familiar_skill", "--attempts", "2"],
        ["run-json.py", "--tasks", "jd_extract", "--attempts", "2"],
        ["run-tools.py", "--tasks", "pick_tool", "grounded_answer", "--attempts", "2"],
        ["run-agent.py", "--tasks", "fix_failing_test", "desk_cancel", "--attempts", "1"],
    ],
    "standard": [
        ["run-speed.py"],
        ["run-code.py", "--attempts", "3"],
        ["run-content.py", "--attempts", "3"],
        ["run-persona.py", "--attempts", "3"],
        ["run-json.py"],
        ["run-tools.py", "--attempts", "3"],
    ],
    # Suites built to separate models that tie on `standard`: grounded writing,
    # reasoning, long context and long agent work.
    "quality": [
        ["run-content.py", "--tasks", "seo_section", "section_clinic", "section_roaster",
         "section_solar", "check_cycle", "check_clinic", "check_roaster", "check_solar",
         "rewrite_cycle", "rewrite_roaster", "letter_clinic", "letter_grocer",
         "answer_clinic", "answer_grocer", "--attempts", "3"],
        # Rule-heavy coding, thinking off and then on, so the readout shows what
        # thinking buys each model and what it costs. A thinking reply needs longer
        # than the 120 s default.
        ["run-code.py", "--tasks", "merge_contacts", "double_booked", "merge_config",
         "score_job", "allocate_stock", "work_minutes", "resolve_refunds", "route_tickets",
         "--attempts", "3"],
        # Two attempts with thinking on: a reply takes minutes (Casey, 2026-12-05).
        ["run-code.py", "--tasks", "merge_contacts", "double_booked", "merge_config",
         "score_job", "allocate_stock", "work_minutes", "resolve_refunds", "route_tickets",
         "--attempts", "2",
         "--thinking", "on", "--timeout", "300"],
        # Long context: nine tasks in a document of about 109,000 tokens, the three
        # default multi-hop tasks and the six long-context ones. One attempt,
        # because temperature 0 makes repeats nearly identical. The prompt alone
        # takes over a minute to read, so the limit is doubled.
        ["run-json.py", "--tasks", "chain_trace_2x3", "chain_trace_3x3", "ledger_match_12x24",
         "chain_trace_1x6", "chain_trace_2x6", "ledger_match_6x12", "ledger_match_20x40",
         "latest_wins_3x3", "latest_wins_6x4",
         "--attempts", "1", "--context-pressure", "max", "--timeout", "600"],
        # Long agent work: a feature carried through a 32-file project. It needs
        # more steps and time than the default 30 and 600 s, and a higher token
        # ceiling: at the default 2,048 a command that writes a whole file is cut.
        ["run-agent.py", "--tasks", "pipeline_feature", "--attempts", "2",
         "--max-steps", "60", "--wall-clock", "1800", "--num-predict", "8192"],
    ],
    # Alone on purpose: run-vision.py refuses a model without a projector, so
    # this step inside another profile would fail for any model served without one.
    "vision": [
        ["run-vision.py", "--attempts", "3"],
    ],
    "judged": [
        ["run-learn.py", "--judge-repeats", "1"],
        ["run-tutor.py", "--judge-repeats", "1"],
    ],
    "deep": [
        ["run-speed.py"],
        ["run-code.py", "--attempts", "5"],
        ["run-content.py", "--attempts", "5"],
        ["run-persona.py", "--attempts", "5"],
        # Baseline pass: same persona tasks with a generic system prompt, so the
        # delta against the stacked run above shows what the prompt stack buys.
        ["run-persona.py", "--attempts", "5", "--system-mode", "baseline"],
        ["run-json.py", "--attempts", "5"],
        ["run-json.py", "--context-pressure", "medium", "--attempts", "2"],
        ["run-json.py", "--context-pressure", "high", "--attempts", "1"],
        ["run-tools.py", "--attempts", "5"],
        # The whole suite at its own default attempts. Not in `standard` until
        # its cost on the large models is measured.
        ["run-agent.py"],
        ["run-learn.py", "--attempts", "5"],
        ["run-tutor.py", "--attempts", "5"],
    ],
}


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("profile", choices=list(PROFILES))
    ap.add_argument("--models", nargs="+", required=True, help="router model names (the preset sections)")
    ap.add_argument("--dry-run", action="store_true",
                    help="print the underlying commands without running them")
    ap.add_argument("--out-root", type=Path, default=None,
                    help="write every runner's results here instead of eval/runs/. "
                         "Use it for any run that only checks the code or a build "
                         "works: the newest run in eval/runs/ becomes the README "
                         "leaderboard.")
    args = ap.parse_args()

    # Resolved once, so every runner writes to the same place whatever its cwd.
    out_root = args.out_root.resolve() if args.out_root else None
    extra = ["--out-root", str(out_root)] if out_root else []
    runs = out_root or RUNS
    cmds = [[sys.executable, str(EVAL_DIR / step[0]), "--models", *args.models,
             *step[1:], *extra] for step in PROFILES[args.profile]]
    if args.dry_run:
        for c in cmds:
            print(" ".join(c[1:2] + c[2:]))  # skip the interpreter for readability
        return 0

    before = {p.name for p in runs.iterdir()} if runs.is_dir() else set()
    t0 = time.monotonic()
    failures: list[str] = []
    for i, (step, cmd) in enumerate(zip(PROFILES[args.profile], cmds), 1):
        label = " ".join(step)
        print(f"\n##### [{i}/{len(cmds)}] {label}\n", flush=True)
        try:
            rc = subprocess.run(cmd).returncode
        except KeyboardInterrupt:
            # The terminal sends Ctrl-C to the runner too, which stops on its own.
            # 130 is what a shell reports for a command stopped by SIGINT.
            print(f"\ninterrupted (Ctrl-C) during step {i}/{len(cmds)}: {label}. "
                  f"Later steps were not run.", file=sys.stderr)
            return 130
        if rc != 0:
            failures.append(f"{label} (exit {rc})")
            print(f"##### step failed (exit {rc}) — continuing\n", file=sys.stderr)

    mins = (time.monotonic() - t0) / 60
    print(f"\n===== profile '{args.profile}' finished in {mins:.1f} min =====")
    new = sorted({p.name for p in runs.iterdir()} - before) if runs.is_dir() else []
    print("Summaries:")
    for d in new:
        for s in sorted((runs / d).glob("*/summary.md")):
            shown = s.relative_to(EVAL_DIR.parent) if s.is_relative_to(EVAL_DIR.parent) else s
            print(f"  {shown}")
    if failures:
        print(f"FAILED steps: {'; '.join(failures)}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
