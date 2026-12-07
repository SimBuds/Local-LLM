#!/usr/bin/env python3
"""
Image benchmark: can a model read what is in a picture, exactly?

Each task sends one or two generated images (vision_tasks.py draws them from a
seed with the standard library) and asks for schema JSON: bar charts, tables,
lines of digits, coloured squares to count, and two charts to compare. The
answer is known exactly, so scoring needs no judge:

  Images right   attempts where every value asked for was read correctly
  Values right   single values read correctly, across all attempts

Ranking is by images right, then values right, then speed. Temperature is forced
to 0, as in run-json.py.

Only a model served with a vision projector can run. The runner asks the router
before it starts and refuses a text-only model by name: such a model answers
every image with HTTP 500, which would read as a score of zero.

Usage:
  ./eval/run-vision.py --models qwen4
  ./eval/run-vision.py --models qwen4 qwen4:think --attempts 5

Output:
  eval/runs/<UTC>/vision/
    summary.md
    tasks/<task>.png                  (the images sent, to look at)
    <model>/<task>-attempt-<n>.json   (raw model output)
"""

from __future__ import annotations

import argparse
import sys
import time
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _gateway import (  # noqa: E402
    REPO_ROOT, add_seed_arg, after_failure, attempt_seed, avg_tps, ci_str, generate,
    get_effective_think, has_projector, head_to_head_section, new_run_dir, positive_int,
    preflight, rel_path, resolve_model, sample_caveat, seed_opts, tok_per_s,
)
from vision_tasks import TASKS, VisionTask, evaluate  # noqa: E402

DEFAULT_OUT_ROOT = REPO_ROOT / "eval" / "runs"


def require_projector(models: list[str]) -> None:
    """Abort before the run if any model is served without a vision projector."""
    names = [resolve_model(m)[0] for m in models]
    blind = sorted({n for n in names if not has_projector(n)})
    if blind:
        raise SystemExit(
            f"ERROR: {', '.join(blind)} is served without a vision projector, so it cannot "
            f"read an image.\n  A builder gives a model one with an `mmproj = FILE` LOAD line "
            f"(see build-qwen4).")


def run_attempt(model: str, task: VisionTask, n: int, total: int, timeout: int,
                thinking_mode: str, seed: int | None = None) -> dict:
    print(f"    {task.key:18s} [{n}/{total}] ", end="", flush=True)
    name, model_think = resolve_model(model)
    think = get_effective_think(thinking_mode, model_think)
    options = seed_opts(attempt_seed(seed, n), {"temperature": 0.0})

    t0 = time.monotonic()
    try:
        text, meta = generate(name, task.prompt, timeout, think=think, options=options,
                              fmt=task.schema, images=list(task.images))
    except (urllib.error.URLError, TimeoutError) as e:
        print(f"FAIL ({time.monotonic()-t0:.1f}s): {e}")
        return {"ok": False, "error": str(e), "exc": e, "elapsed_s": time.monotonic() - t0}
    elapsed = time.monotonic() - t0

    score = evaluate(task, text)
    tag = "ok" if score["ok"] else f"{score['n_pass']}/{score['n_checks']}"
    print(f"{tag:>5}  {elapsed:6.1f}s  {tok_per_s(meta):5.1f} tok/s  "
          f"prompt~{meta.get('prompt_eval_count', 0)}tok")
    return {
        "ok": True, "valid_json": score["valid_json"], "passed": score["ok"],
        "n_pass": score["n_pass"], "n_checks": score["n_checks"],
        "elapsed_s": elapsed, "tok_per_s": tok_per_s(meta),
        "prompt_tokens": meta.get("prompt_eval_count", 0), "text": text,
    }


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", nargs="+", required=True)
    ap.add_argument("--tasks", nargs="+", default=list(TASKS),
                    help=f"Subset of: {', '.join(TASKS)}")
    ap.add_argument("--attempts", type=positive_int, default=3)
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--thinking", choices=["auto", "on", "off"], default="off")
    ap.add_argument("--out-root", type=Path, default=DEFAULT_OUT_ROOT)
    add_seed_arg(ap)
    args = ap.parse_args()

    unknown = [t for t in args.tasks if t not in TASKS]
    if unknown:
        print(f"unknown tasks: {unknown}; choose from {list(TASKS)}", file=sys.stderr)
        return 1
    tasks = [TASKS[t] for t in args.tasks]
    # Fail before creating a run dir, not after filling it with zeros.
    preflight(list(args.models))
    require_projector(args.models)

    run_dir = new_run_dir(args.out_root) / "vision"
    (run_dir / "tasks").mkdir(parents=True)
    for task in tasks:
        for i, image in enumerate(task.images):
            suffix = f"-{i + 1}" if len(task.images) > 1 else ""
            (run_dir / "tasks" / f"{task.key}{suffix}.png").write_bytes(image)
    print(f"Run dir:  {rel_path(run_dir)}")
    print(f"Tasks:    {', '.join(t.key for t in tasks)}  ({args.attempts}/model each)")
    print(f"Models:   {', '.join(args.models)}\n")

    summary: dict[str, dict[str, list[dict]]] = {}
    for model in args.models:
        print(f"=== {model} ===")
        mdir = run_dir / model
        mdir.mkdir()
        summary[model] = {}
        streak = 0  # consecutive failed calls; see after_failure()
        for task in tasks:
            rs = []
            for n in range(1, args.attempts + 1):
                r = run_attempt(model, task, n, args.attempts, args.timeout,
                                args.thinking, args.seed)
                streak = streak + 1 if "exc" in r else 0
                if "exc" in r:
                    after_failure(resolve_model(model)[0], r["exc"], streak)
                if r.get("ok"):
                    (mdir / f"{task.key}-attempt-{n}.json").write_text(
                        r["text"], encoding="utf-8")
                rs.append(r)
            summary[model][task.key] = rs
        print()

    write_summary(run_dir, summary, args, tasks)
    return 0


def write_summary(run_dir, summary, args, tasks) -> None:
    ranked = []
    for model, by_task in summary.items():
        all_r = [r for rs in by_task.values() for r in rs]
        ok = [r for r in all_r if r.get("ok")]
        row = {"model": model, "n_ok": len(ok), "total": len(all_r), "by_task": by_task,
               "right": sum(1 for r in ok if r["passed"]),
               "values": sum(r["n_pass"] for r in ok),
               "checks": sum(r["n_checks"] for r in ok)}
        if ok:
            row["avg_s"] = sum(r["elapsed_s"] for r in ok) / len(ok)
            row["avg_tps"] = avg_tps(ok)
            row["prompt"] = sum(r["prompt_tokens"] for r in ok) / len(ok)
        ranked.append(row)
    ranked.sort(key=lambda r: (-(r["right"] / r["n_ok"] if r["n_ok"] else -1),
                               -(r["values"] / r["checks"] if r["checks"] else 0),
                               -r.get("avg_tps", 0)))

    L = ["# Image benchmark", "",
         f"- Tasks: {len(tasks)} ({', '.join(t.key for t in tasks)})",
         f"- Attempts per task: {args.attempts}, thinking {args.thinking}, temperature 0",
         "- Each task sends one or two generated images and asks for schema JSON. "
         "**Images right** counts attempts where every value asked for was read "
         "correctly. **Values right** counts single values.", "",
         "| Rank | Model | Images right | Values right | Avg s | Tok/s | Prompt tok |",
         "|---|---|---:|---:|---:|---:|---:|"]
    for i, r in enumerate(ranked, 1):
        if not r["n_ok"]:
            L.append(f"| {i} | `{r['model']}` | (all failed) | n/a | n/a | n/a | n/a |")
            continue
        L.append(f"| {i} | `{r['model']}` | {r['right']}/{r['n_ok']} | "
                 f"{r['values']}/{r['checks']} | {r['avg_s']:.1f} | {r['avg_tps']:.0f} | "
                 f"{r['prompt']:.0f} |")

    done = [r for r in ranked if r["n_ok"]]
    L += ["", "### Per-task images right", "",
          "| Model | " + " | ".join(t.key for t in tasks) + " |",
          "|---|" + "---|" * len(tasks)]

    def task_counts(r: dict) -> dict[str, tuple[int, int]]:
        ok = {t.key: [x for x in r["by_task"][t.key] if x.get("ok")] for t in tasks}
        return {k: (sum(1 for x in rs if x["passed"]), len(rs)) for k, rs in ok.items()}

    for r in done:
        counts = task_counts(r)
        L.append(f"| `{r['model']}` | "
                 + " | ".join(f"{counts[t.key][0]}/{counts[t.key][1]}" if counts[t.key][1]
                              else "n/a" for t in tasks) + " |")

    L += head_to_head_section([(r["model"], task_counts(r)) for r in done][:2])

    L += ["", "### Uncertainty", ""]
    for r in ranked:
        if not r["n_ok"]:
            L.append(f"- `{r['model']}`: every call failed, so there is no score")
            continue
        bits = [f"{r['right']}/{r['n_ok']} images (95% CI {ci_str(r['right'], r['n_ok'])})"]
        caveat = sample_caveat(r["n_ok"])
        if caveat:
            bits.append(caveat)
        L.append(f"- `{r['model']}`: {', '.join(bits)}")

    (run_dir / "summary.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print(f"Summary: {rel_path(run_dir / 'summary.md')}")


if __name__ == "__main__":
    sys.exit(main())
