#!/usr/bin/env python3
"""
Coding benchmark: drive each custom model through eval/coding_tasks.py, N
attempts per task, and score by ACTUAL EXECUTION — the model's code block is
extracted, the task's hidden asserts are appended, and the whole thing runs in
a sandboxed subprocess. A task attempt passes iff that process exits 0.

This is a real pass@1 measurement, not a regex proxy. The summary ranks models
by overall pass rate (tie-break: speed) and declares a winner.

Usage:
  ./eval/run-code.py --models gemma qwen lite      # all tasks, 5 attempts/task
  ./eval/run-code.py --models gemma qwen lite --attempts 3
  ./eval/run-code.py --models gemma
  ./eval/run-code.py --tasks two_sum lru_cache
  ./eval/run-code.py --exec-timeout 10       # per-program wall clock

Output:
  eval/runs/<UTC>/code/
    summary.md
    <model>/<task>-attempt-<n>.py     # extracted code + appended tests

SAFETY: model-generated code is executed locally, confined by bubblewrap where
`bwrap` is available — read-only /usr, no network, no $HOME, writable CWD only.
Where it is not, execution falls back to a bare timeout-bounded subprocess, which
is not isolation. The active mode is printed by `sandbox_note()` at the top of
every run; see the Safety section of TESTING.md.
"""

from __future__ import annotations

import argparse
import sys
import time
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _gateway import (  # noqa: E402
    REPO_ROOT, add_seed_arg, after_failure, attempt_seed, avg_tps, ci_str, close_call_note,
    extract_code, generate, get_effective_think, head_to_head_section, new_run_dir, positive_int, preflight,
    rel_path, resolve_model, run_program, sample_caveat, sandbox_note, seed_opts,
    spread_note, tok_per_s,
)
from coding_tasks import RULE_TASKS, TASKS, Task  # noqa: E402

CLOSE_PTS = 0.05  # pass-rate gaps within 5 points are a tie, not a quality win

DEFAULT_OUT_ROOT = REPO_ROOT / "eval" / "runs"


def run_attempt(model: str, task: Task, n: int, total: int, timeout: int,
                exec_timeout: int, thinking_mode: str, out_dir: Path,
                seed: int | None = None) -> dict:
    print(f"    [{n}/{total}] {task.name:<18}", end="", flush=True)
    name, model_think = resolve_model(model)

    think = get_effective_think(thinking_mode, model_think)

    t0 = time.monotonic()
    try:
        text, meta = generate(name, task.prompt, timeout, think=think,
                              options=seed_opts(attempt_seed(seed, n)))
    except (urllib.error.URLError, TimeoutError) as e:
        # Transport errors only: a bug in this runner's own scoring must crash
        # loudly, not be recorded as the model failing a task.
        print(f"GEN-FAIL ({time.monotonic()-t0:.1f}s): {e}")
        return {"task": task.name, "passed": False, "reason": "gen-fail",
                "elapsed_s": time.monotonic() - t0, "eval_count": 0, "exc": e}
    elapsed = time.monotonic() - t0

    code = extract_code(text, prefer_lang="python")
    fenced = "```" in text
    source = f"{code}\n\n# --- hidden tests ---\n{task.tests}\n"
    passed, reason = run_program(source, exec_timeout)

    (out_dir / f"{task.name}-attempt-{n}.py").write_text(source, encoding="utf-8")
    mark = "PASS" if passed else f"FAIL:{reason}"
    print(f"{mark:<16} {elapsed:5.1f}s  {tok_per_s(meta):5.1f} tok/s"
          f"{'' if fenced else '  [no-fence]'}")
    return {"task": task.name, "passed": passed, "reason": reason,
            "elapsed_s": elapsed, "eval_count": meta.get("eval_count", 0),
            "tok_per_s": tok_per_s(meta), "fenced": fenced}


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", nargs="+", required=True, help="router model names (the preset sections)")
    ap.add_argument("--attempts", type=positive_int, default=5, help="attempts per task (default 5)")
    ap.add_argument("--tasks", nargs="+", default=None,
                    help="subset of task names (default: all)")
    ap.add_argument("--timeout", type=int, default=120, help="model call timeout (s); culls runaway thinking traces")
    ap.add_argument("--thinking", choices=["auto", "on", "off"], default="auto",
                    help="Thinking mode: 'auto' respects suffix configuration, 'on' forces thinking tokens, 'off' strips thinking passes.")
    ap.add_argument("--exec-timeout", type=int, default=10, help="per-program timeout (s)")
    add_seed_arg(ap)
    ap.add_argument("--out-root", type=Path, default=DEFAULT_OUT_ROOT)
    args = ap.parse_args()

    named = set(args.tasks or [])
    tasks = TASKS if not named else [t for t in TASKS + RULE_TASKS if t.name in named]
    if not tasks:
        print(f"no tasks matched {args.tasks}", file=sys.stderr)
        return 1
    rule_names = sorted(t.name for t in tasks if t in RULE_TASKS)
    if rule_names and len(rule_names) != len(tasks):
        print(f"rule-heavy tasks ({', '.join(rule_names)}) cannot share a run with the "
              f"default tasks: their runs are kept apart. Run them separately.",
              file=sys.stderr)
        return 1

    # Fail before creating a run dir, not after filling it with zeros.
    preflight(list(args.models))

    run_dir = new_run_dir(args.out_root) / ("reasoning" if rule_names else "code")
    run_dir.mkdir(parents=True)
    per_task = args.attempts
    total = len(tasks) * per_task
    print(f"Run dir: {rel_path(run_dir)}")
    print(f"Tasks:   {', '.join(t.name for t in tasks)}  ({len(tasks)} × {per_task} = {total}/model)")
    print(f"Models:  {', '.join(args.models)}")
    print(sandbox_note())
    print()

    results: dict[str, list[dict]] = {}
    for model in args.models:
        print(f"=== {model} ===")
        mdir = run_dir / model
        mdir.mkdir()
        rs: list[dict] = []
        i = 0
        streak = 0  # consecutive failed calls; see after_failure()
        for task in tasks:
            for n in range(1, per_task + 1):
                i += 1
                r = run_attempt(model, task, n, per_task, args.timeout,
                                args.exec_timeout, args.thinking, mdir, args.seed)
                streak = streak + 1 if "exc" in r else 0
                if "exc" in r:
                    after_failure(resolve_model(model)[0], r["exc"], streak)
                rs.append(r)
        results[model] = rs
        npass = sum(1 for r in rs if r["passed"])
        print(f"  -> {npass}/{len(rs)} passed\n")

    write_summary(run_dir, results, tasks, args.attempts,
                  thinking=args.thinking if rule_names else None)
    return 0


# How a reasoning summary words each --thinking mode.
THINKING_LINE = {"auto": "auto (off, unless a model is named with `:think`)",
                 "on": "on", "off": "off"}


def write_summary(run_dir: Path, results: dict[str, list[dict]],
                  tasks: list[Task], attempts: int, thinking: str | None = None) -> None:
    """`thinking` is the --thinking mode of a rule-heavy run, which is titled and
    labelled as its own benchmark. None is the default suite."""
    task_names = [t.name for t in tasks]
    ranked = []
    for model, rs in results.items():
        npass = sum(1 for r in rs if r["passed"])
        rate = npass / len(rs) if rs else 0.0
        tps = avg_tps(rs)
        avg_s = sum(r["elapsed_s"] for r in rs) / len(rs) if rs else 0.0
        # per-task pass count (out of `attempts`)
        bytask = {tn: sum(1 for r in rs if r["task"] == tn and r["passed"])
                  for tn in task_names}
        ranked.append({"model": model, "rate": rate, "npass": npass,
                       "total": len(rs), "avg_tps": tps, "avg_s": avg_s,
                       "bytask": bytask})
    ranked.sort(key=lambda r: (-r["rate"], -r["avg_tps"]))

    L = ["# Coding benchmark" if thinking is None
         else "# Reasoning benchmark (rule-heavy coding)", "",
         f"- Tasks: {len(tasks)} ({', '.join(task_names)})",
         f"- Attempts per task: {attempts}"]
    if thinking is not None:
        L += [f"- Thinking: {THINKING_LINE[thinking]}"]
    L += [
         "- Score = fraction of (task × attempt) runs whose code passed all "
         "hidden asserts (real execution).", ""]
    if ranked:
        w = ranked[0]
        L += [f"## 🏆 Winner: `{w['model']}` — "
              f"{w['npass']}/{w['total']} ({w['rate']*100:.0f}%) "
              f"@ {w['avg_tps']:.0f} tok/s", ""]
        runner_up = ranked[1]["rate"] if len(ranked) > 1 else None
        note = close_call_note(w["rate"], runner_up, CLOSE_PTS,
                               f"{(w['rate'] - (runner_up or 0))*100:.0f} pts")
        if note:
            L += [note, ""]
    # leaderboard
    L += ["| Rank | Model | Pass rate | Passed | Avg s | Tok/s |",
          "|---|---|---|---|---|---|"]
    for i, r in enumerate(ranked, 1):
        L.append(f"| {i} | `{r['model']}` | {r['rate']*100:.0f}% | "
                 f"{r['npass']}/{r['total']} | {r['avg_s']:.1f} | {r['avg_tps']:.0f} |")
    # per-task matrix
    L += ["", f"### Per-task (passed / {attempts})", "",
          "| Model | " + " | ".join(task_names) + " |",
          "|---|" + "---|" * len(task_names)]
    for r in ranked:
        cells = " | ".join(f"{r['bytask'][tn]}/{attempts}" for tn in task_names)
        L.append(f"| `{r['model']}` | {cells} |")
    L += head_to_head_section([(r["model"], {tn: (r["bytask"][tn], attempts) for tn in task_names})
                               for r in ranked[:2]])
    # uncertainty: CI on the headline pass rate + the task each model is worst at
    L += ["", "### Uncertainty", "",
          "Pass rate with a 95% Wilson CI, the weakest single task, and a "
          "small-sample flag. Treat a one-attempt edge as noise.", ""]
    for r in ranked:
        rates = {tn: r["bytask"][tn] / attempts for tn in task_names}
        bits = [f"{r['rate']*100:.0f}% (95% CI {ci_str(r['npass'], r['total'])})"]
        spread = spread_note(rates)
        if spread:
            bits.append(spread)
        caveat = sample_caveat(r["total"])
        if caveat:
            bits.append(caveat)
        L.append(f"- `{r['model']}`: {'; '.join(bits)}")
    (run_dir / "summary.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print(f"Summary: {rel_path(run_dir / 'summary.md')}")
    if ranked:
        print(f"Winner:  {ranked[0]['model']} "
              f"({ranked[0]['rate']*100:.0f}% pass)")


if __name__ == "__main__":
    sys.exit(main())
