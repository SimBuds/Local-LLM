#!/usr/bin/env python3
"""
Content benchmark: drive a battery of short writing prompts (eval/content_tasks.py)
against each custom model, N attempts per task, and score format +
instruction-following with cheap deterministic regex signals (no LLM judge). Each
task owns its own scorer; an attempt is "clean" iff it obeys every rule that task
checks. The summary ranks models by overall clean rate (tie-break: speed),
reports a per-task matrix, and declares a winner.

Usage:
  ./eval/run-content.py --models gemma qwen lite          # the three content tasks
  ./eval/run-content.py --models gemma --tasks seo_section   # grounded writing
  ./eval/run-content.py --models gemma --tasks seo_product
  ./eval/run-content.py --models gemma --attempts 3
  ./eval/run-content.py --models gemma --prompt-file eval/prompts/x.md  # ad-hoc SEO prompt

Output:
  eval/runs/<UTC>/content/        (grounded writing tasks: eval/runs/<UTC>/writing/)
    summary.md
    <model>/<task>-attempt-<n>.md       (.json for a fact-check task)

The grounded writing tasks (GROUNDED_TASKS) are never run by default and never
mixed with the content tasks in one run. They are sent with their own system
message, and their runs go to `writing/` so promote.py's Content row, read from
the newest `content/` run, is not replaced by a different task set.

For the coding benchmark, see run-code.py.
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
    generate, get_effective_think, head_to_head_section, new_run_dir, positive_int, preflight, rel_path,
    resolve_model, sample_caveat, seed_opts, spread_note, tok_per_s,
)
from content_tasks import (  # noqa: E402
    GROUNDED_TASKS, TASKS, ContentTask, seo_task_from_prompt,
)

DEFAULT_OUT_ROOT = REPO_ROOT / "eval" / "runs"
CLOSE_PTS = 0.05  # clean-rate gaps within 5 points are a tie, not a quality win


def run_attempt(model: str, task: ContentTask, n: int, total: int, timeout: int,
                thinking_mode: str, seed: int | None = None) -> dict:
    print(f"    {task.key:14s} [{n}/{total}] ", end="", flush=True)
    name, model_think = resolve_model(model)
    think = get_effective_think(thinking_mode, model_think)

    t0 = time.monotonic()
    try:
        text, meta = generate(name, task.prompt, timeout, think=think,
                              options=seed_opts(attempt_seed(seed, n)), system=task.system,
                              fmt=task.schema)
    except (urllib.error.URLError, TimeoutError) as e:
        print(f"FAIL ({time.monotonic()-t0:.1f}s): {e}")
        return {"ok": False, "error": str(e), "exc": e,
                "elapsed_s": time.monotonic() - t0}
    elapsed = time.monotonic() - t0
    s = task.evaluate(text)
    tag = "clean" if s["clean"] else "DIRTY"
    print(f"{tag:<6} {elapsed:5.1f}s  "
          f"{tok_per_s(meta):5.1f} tok/s  {s['words']:4d} words  [{s['flags']}]")
    return {"ok": True, "task": task.key, "clean": s["clean"],
            "words": s["words"], "elapsed_s": elapsed,
            "tok_per_s": tok_per_s(meta), "text": text,
            "rules": s.get("rules", 0), "rules_passed": s.get("rules_passed", 0),
            "faithful": bool(s.get("faithful"))}


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", nargs="+", required=True, help="router model names (the preset sections)")
    ap.add_argument("--attempts", type=positive_int, default=5)
    ap.add_argument("--tasks", nargs="+", default=None,
                    help=f"subset of: {', '.join(TASKS)} (default: all of these), or of "
                         f"the grounded writing tasks: {', '.join(GROUNDED_TASKS)}")
    ap.add_argument("--prompt-file", type=Path, default=None,
                    help="ad-hoc mode: score a single SEO-style prompt from this file")
    ap.add_argument("--timeout", type=int, default=120)
    ap.add_argument("--thinking", choices=["auto", "on", "off"], default="auto",
                    help="Thinking mode: 'auto' respects suffix configuration, 'on' forces thinking tokens, 'off' strips thinking passes.")
    ap.add_argument("--out-root", type=Path, default=DEFAULT_OUT_ROOT)
    ap.add_argument("--keyword", type=str, default=None,
                    help="override the SEO target keyword (ad-hoc mode)")
    add_seed_arg(ap)
    args = ap.parse_args()

    if args.prompt_file is not None:
        if not args.prompt_file.is_file():
            print(f"prompt file not found: {args.prompt_file}", file=sys.stderr)
            return 1
        prompt = args.prompt_file.read_text(encoding="utf-8").strip()
        tasks = [seo_task_from_prompt(prompt, args.keyword)]
    else:
        known = {**TASKS, **GROUNDED_TASKS}
        unknown = [t for t in (args.tasks or []) if t not in known]
        if unknown:
            print(f"unknown tasks: {unknown}; choose from {list(known)}", file=sys.stderr)
            return 1
        keys = args.tasks or list(TASKS)
        grounded = [k for k in keys if k in GROUNDED_TASKS]
        if grounded and len(grounded) != len(keys):
            print(f"grounded writing tasks ({', '.join(grounded)}) cannot share a run with "
                  f"the content tasks: their runs are kept apart. Run them separately.",
                  file=sys.stderr)
            return 1
        tasks = [known[k] for k in keys]

    # Fail before creating a run dir, not after filling it with zeros.
    preflight(list(args.models))

    run_dir = new_run_dir(args.out_root) / ("writing" if is_grounded(tasks) else "content")
    run_dir.mkdir(parents=True)
    print(f"Run dir: {rel_path(run_dir)}")
    print(f"Tasks:   {', '.join(t.key for t in tasks)}  ({args.attempts}/model each)")
    print(f"Models:  {', '.join(args.models)}\n")

    summary: dict[str, list[dict]] = {}
    for model in args.models:
        print(f"=== {model} ===")
        mdir = run_dir / model
        mdir.mkdir()
        rs: list[dict] = []
        streak = 0  # consecutive failed calls; see after_failure()
        for task in tasks:
            for n in range(1, args.attempts + 1):
                r = run_attempt(model, task, n, args.attempts, args.timeout,
                                args.thinking, args.seed)
                streak = streak + 1 if "exc" in r else 0
                if "exc" in r:
                    after_failure(resolve_model(model)[0], r["exc"], streak)
                if r.get("ok"):
                    ext = "json" if task.schema else "md"
                    (mdir / f"{task.key}-attempt-{n}.{ext}").write_text(
                        r["text"], encoding="utf-8")
                rs.append(r)
        summary[model] = rs
        nclean = sum(1 for r in rs if r.get("clean"))
        print(f"  -> {nclean}/{len(rs)} clean\n")

    write_summary(run_dir, summary, tasks, args.attempts)
    return 0


def is_grounded(tasks) -> bool:
    return bool(tasks) and all(t.key in GROUNDED_TASKS for t in tasks)


def write_summary(run_dir, summary, tasks, attempts) -> None:
    task_keys = [t.key for t in tasks]
    grounded = is_grounded(tasks)
    ranked = []
    for model, rs in summary.items():
        ok = [r for r in rs if r.get("ok")]
        n_clean = sum(1 for r in ok if r["clean"])
        bytask = {tk: sum(1 for r in ok if r["task"] == tk and r["clean"])
                  for tk in task_keys}
        ranked.append({
            "model": model,
            "clean_rate": n_clean / len(ok) if ok else -1.0,
            "n_clean": n_clean, "n_ok": len(ok), "total": len(rs),
            "avg_s": sum(r["elapsed_s"] for r in ok) / len(ok) if ok else 0.0,
            "avg_tps": avg_tps(ok),
            "avg_w": sum(r["words"] for r in ok) / len(ok) if ok else 0.0,
            "bytask": bytask,
            "rules": sum(r.get("rules", 0) for r in ok),
            "rules_passed": sum(r.get("rules_passed", 0) for r in ok),
            "n_faithful": sum(1 for r in ok if r.get("faithful")),
            "faithful_bytask": {tk: sum(1 for r in ok if r["task"] == tk and r.get("faithful"))
                                for tk in task_keys},
        })
    for r in ranked:
        r["faithful_rate"] = r["n_faithful"] / r["n_ok"] if r["n_ok"] else -1.0
    # A grounded run is ranked on the facts first: length and format decide
    # most clean attempts and say little about faithfulness.
    headline = "faithful_rate" if grounded else "clean_rate"
    ranked.sort(key=lambda r: (-r[headline], -r["clean_rate"], -r["avg_tps"]))
    show_rules = any(r["rules"] for r in ranked)

    L = ["# Grounded writing benchmark" if grounded else "# Content benchmark", "",
         f"- Tasks: {len(tasks)} ({', '.join(task_keys)})",
         f"- Attempts per task: {attempts}",
         "- **Clean** = the attempt obeys every format + structure + "
         "instruction rule its task checks (each task scores itself)."]
    if grounded:
        L += ["- Each task is a brief with a fact list, sent with the system message its "
              "app would send. A clean attempt states every required fact and no number "
              "or name the brief did not give.",
              "- **Faithful** = the attempt states every required fact and nothing "
              "ungrounded, whatever its length or format. Models are ranked on it, then "
              "on clean rate, then on speed.",
              "- **Rules passed** counts single rules over all attempts, so a near miss "
              "reads differently from a reply that breaks everything."]
        if any(t.schema for t in tasks):
            L += ["- For a fact-check task the reply is schema JSON: the sentences of a "
                  "draft that its facts do not support. There, **Faithful** = every planted "
                  "claim reported and no supported sentence reported, **Clean** adds that "
                  "each reported sentence is copied exactly, and the rules are one per "
                  "sentence of the draft plus the copy rule."]
    L += [""]
    best = next((r for r in ranked if r["clean_rate"] >= 0), None)
    if best:
        faithful = f"{best['n_faithful']}/{best['n_ok']} faithful, " if grounded else ""
        L += [f"## 🏆 Winner: `{best['model']}` — {faithful}"
              f"{best['n_clean']}/{best['n_ok']} clean "
              f"({best['clean_rate']*100:.0f}%) @ {best['avg_tps']:.0f} tok/s", ""]
        valid = [r for r in ranked if r["clean_rate"] >= 0]
        runner_up = valid[1][headline] if len(valid) > 1 else None
        note = close_call_note(best[headline], runner_up, CLOSE_PTS,
                               f"{(best[headline] - (runner_up or 0))*100:.0f} pts")
        if note:
            L += [note, ""]
    L += ["| Rank | Model |" + (" Faithful |" if grounded else "")
          + " Clean rate | Clean | Avg s | Tok/s | Avg words |"
          + (" Rules passed |" if show_rules else ""),
          "|---|---|---|---|---|---|---|" + ("---|" if grounded else "")
          + ("---|" if show_rules else "")]
    for i, r in enumerate(ranked, 1):
        if r["n_ok"] == 0:
            L.append(f"| {i} | `{r['model']}` |" + (" — |" if grounded else "")
                     + f" (all failed) | 0/{r['total']} | — | — | — |"
                     + (" — |" if show_rules else ""))
            continue
        L.append(f"| {i} | `{r['model']}` | "
                 + (f"{r['n_faithful']}/{r['n_ok']} | " if grounded else "")
                 + f"{r['clean_rate']*100:.0f}% | "
                 f"{r['n_clean']}/{r['n_ok']} | {r['avg_s']:.1f} | {r['avg_tps']:.0f} | "
                 f"{r['avg_w']:.0f} |"
                 + (f" {r['rules_passed']}/{r['rules']} |" if show_rules else ""))
    # per-task matrix
    L += ["", f"### Per-task (clean / {attempts})", "",
          "| Model | " + " | ".join(task_keys) + " |",
          "|---|" + "---|" * len(task_keys)]
    for r in ranked:
        cells = " | ".join(f"{r['bytask'][tk]}/{attempts}" for tk in task_keys)
        L.append(f"| `{r['model']}` | {cells} |")
    def counts(field: str) -> list[tuple[str, dict]]:
        return [(r["model"], {tk: (r[field][tk], attempts) for tk in task_keys})
                for r in ranked if r["n_ok"]][:2]

    if grounded:
        L += ["", f"### Per-task (faithful / {attempts})", "",
              "| Model | " + " | ".join(task_keys) + " |",
              "|---|" + "---|" * len(task_keys)]
        for r in ranked:
            cells = " | ".join(f"{r['faithful_bytask'][tk]}/{attempts}" for tk in task_keys)
            L.append(f"| `{r['model']}` | {cells} |")
        faithful = head_to_head_section(counts("faithful_bytask"))
        clean = head_to_head_section(counts("bytask"))
        if faithful and clean:   # heading lines, then one note per measure
            L += faithful[:3] + [f"Faithful: {faithful[3]}", "", f"Clean: {clean[3]}"]
    else:
        L += head_to_head_section(counts("bytask"))
    # uncertainty: CI on the headline clean rate + the task each model is worst at
    L += ["", "### Uncertainty", "",
          "Clean rate with a 95% Wilson CI, the weakest task, and a small-sample "
          "flag. Clean is all-or-nothing per attempt, so at these counts the "
          "interval is wide; a one-attempt edge is noise.", ""]
    for r in ranked:
        if r["n_ok"] == 0:
            L.append(f"- `{r['model']}`: all attempts failed to produce output")
            continue
        rates = {tk: r["bytask"][tk] / attempts for tk in task_keys}
        bits = [f"{r['clean_rate']*100:.0f}% (95% CI {ci_str(r['n_clean'], r['n_ok'])})"]
        spread = spread_note(rates)
        if spread:
            bits.append(spread)
        caveat = sample_caveat(r["n_ok"])
        if caveat:
            bits.append(caveat)
        L.append(f"- `{r['model']}`: {'; '.join(bits)}")
    (run_dir / "summary.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print(f"Summary: {rel_path(run_dir / 'summary.md')}")
    if best:
        print(f"Winner:  {best['model']} ({best['clean_rate']*100:.0f}% clean)")


if __name__ == "__main__":
    sys.exit(main())
