#!/usr/bin/env python3
"""
JSON / long-context benchmark: the eval the consumer apps (jobhunt, seo-cli)
actually depend on and the other runners ignore. For each task it constrains the
model's decode with a JSON schema (`response_format`), buries the answer facts
inside several thousand tokens of boilerplate, then measures three things:

  1. valid_json   — response parses as JSON at all.
  2. schema_ok    — parsed output conforms to the required schema (keys, types,
                    enums, nullability).
  3. facts        — fraction of content-correctness checks passed: did the model
                    pull the *right* facts out of the long document?

Ranking metric is the composite "task score" = mean over attempts of
(schema_ok AND all-facts-correct). Schema-valid but wrong-fact output does not
count — that's the failure mode that silently ships bad data in the real apps.

Usage:
  ./eval/run-json.py --models gemma qwen lite
  ./eval/run-json.py --models gemma --tasks jd_extract needle_recall
  ./eval/run-json.py --models gemma qwen lite --num-ctx 65536 --attempts 5
  ./eval/run-json.py --models gemma qwen lite --context-pressure medium   # longer docs
  ./eval/run-json.py --models gemma --tasks needle_recall --position all  # early/mid/late

--num-ctx is the minimum context each model must be serving (default 65536, room
for the high preset's largest prompt, 51307 tokens, and 131072 at max). The consumer apps need less:
SEO-LLM requires 32768 and Jobhunt sizes its prompts to fit 32768. llama.cpp
fixes context size when a model loads (ctx-size in its build-* preset), so it is
checked against the router before the run starts rather than sent per request; a
model below it aborts the run. A prompt that still overflows is rejected by the
server with an HTTP 400, not truncated. Temperature is forced to 0 for
deterministic extraction.

--context-pressure scales document length to test true long-context degradation:
normal (default, ~6-7k prompt tok) reproduces the standard docs; medium and high
lengthen them (~15-19k and ~39-52k tok). high was resized on 2026-10-09 to
fill most of the 64k context served until 2026-10-30 (it was ~21-27k, sized for
the old 32k), so high results before that date are not comparable. At today's
131072 context it fills about 40%. max (added 2026-11-14) fills 67-88% of 131072
(87676 to 115903 prompt tokens on lite). high and max are manual stress sweeps,
kept out of the default full comparison. --position moves the buried needle to the
start/middle/end so position bias can be measured.

Output:
  eval/runs/<UTC>/json/
    summary.md
    <model>/<task>-attempt-<n>.json   (raw model output)
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _gateway import (  # noqa: E402
    REPO_ROOT, add_seed_arg, after_failure, attempt_seed, avg_tps, ci_str, close_call_note,
    generate, get_effective_think, head_to_head_section, new_run_dir, positive_int, preflight, rel_path,
    resolve_model, sample_caveat, seed_opts, served_ctx, spread_note, tok_per_s,
)
from json_tasks import LONG_TASKS, TASKS, JsonTask, build_context  # noqa: E402

DEFAULT_OUT_ROOT = REPO_ROOT / "eval" / "runs"
CLOSE_PTS = 0.05  # score gaps within 5 points are a tie, not a quality win

# Context-pressure presets: multiplier on each task's normal document length.
# normal reproduces the default docs exactly; medium/high lengthen them to stress
# long-context recall. Measured on lite, 2026-10-09: high at 12.0 gives 39196 to
# 51307 prompt tokens across the tasks, about 14k under the 65536 context served
# then. Served context is 131072 since 2026-10-30, so high now fills about 40%.
# It was 6.0 (21016 to 27067), sized for the 32k context served until 2026-09-16.
# max (2026-11-14) fills most of the 131072 context, measured in TESTING-HISTORY.md, *JSON
# max pressure*. A new level rather than a bigger high keeps past high runs comparable.
PRESSURE = {"normal": 1.0, "medium": 4.0, "high": 12.0, "max": 28.0}
# Longest document, in words, measured to fit 131072 at max with the prompt stack
# and schema. test_json.py holds every task under it.
MAX_WORDS = 89602


def min_ctx(pressure: str) -> int:
    """Served context a pressure level needs. max is sized for 131072, so a
    65536 server would reject its longest prompts with HTTP 400 mid-run."""
    return 131072 if pressure == "max" else 65536
# Needle placement for single-needle tasks under --position (multi-needle tasks
# keep their own spread). "default" leaves each task's baked-in position alone.
POSITIONS = {"early": 0.15, "middle": 0.5, "late": 0.85}


@dataclass
class ResolvedTask:
    """A task with its document already built at the chosen pressure/position.
    `key` carries a position suffix (e.g. `needle_recall@late`) when positions vary,
    so summaries keep the variants separate."""
    key: str
    instruction: str
    context: str
    schema: dict
    checks: list


def resolve_tasks(tasks: list[JsonTask], pressure: str, position: str) -> list[ResolvedTask]:
    mult = PRESSURE[pressure]
    out: list[ResolvedTask] = []
    for t in tasks:
        target_words = round(t.base_words * mult)
        if position == "default" or len(t.needles) > 1:
            variants = [(None, "")]            # task default / multi-needle spread
        elif position == "all":
            variants = [(POSITIONS[p], f"@{p}") for p in ("early", "middle", "late")]
        else:
            variants = [(POSITIONS[position], f"@{position}")]
        for pos, suffix in variants:
            out.append(ResolvedTask(
                t.key + suffix, t.instruction,
                build_context(t, target_words, pos), t.schema, t.checks))
    return out


# --- minimal JSON-schema validator (stdlib only) ------------------------------
def schema_errors(value, schema, path="$") -> list[str]:
    """Validate `value` against the subset of JSON schema the tasks use:
    object/array/string/integer/number/boolean, type-unions incl. "null",
    required, properties, items, enum. Returns a list of error strings."""
    errs: list[str] = []
    t = schema.get("type")
    types = t if isinstance(t, list) else [t]

    if value is None:
        if "null" in types:
            return errs
        return [f"{path}: null not allowed"]

    # pick the first non-null type to validate against
    concrete = next((x for x in types if x != "null"), None)

    if concrete == "object":
        if not isinstance(value, dict):
            return [f"{path}: expected object, got {type(value).__name__}"]
        for req in schema.get("required", []):
            if req not in value:
                errs.append(f"{path}.{req}: missing required")
        for k, sub in schema.get("properties", {}).items():
            if k in value:
                errs += schema_errors(value[k], sub, f"{path}.{k}")
    elif concrete == "array":
        if not isinstance(value, list):
            return [f"{path}: expected array, got {type(value).__name__}"]
        items = schema.get("items")
        if items:
            for i, v in enumerate(value):
                errs += schema_errors(v, items, f"{path}[{i}]")
    elif concrete == "string":
        if not isinstance(value, str):
            errs.append(f"{path}: expected string, got {type(value).__name__}")
    elif concrete == "integer":
        if not isinstance(value, int) or isinstance(value, bool):
            errs.append(f"{path}: expected integer, got {type(value).__name__}")
    elif concrete == "number":
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            errs.append(f"{path}: expected number, got {type(value).__name__}")
    elif concrete == "boolean":
        if not isinstance(value, bool):
            errs.append(f"{path}: expected boolean, got {type(value).__name__}")

    if "enum" in schema and value not in schema["enum"]:
        errs.append(f"{path}: {value!r} not in enum {schema['enum']}")
    return errs


def build_prompt(task: JsonTask) -> str:
    return (
        f"{task.instruction}\n\n"
        f"Respond with a single JSON object matching the required schema. "
        f"Output only JSON.\n\n"
        f"--- DOCUMENT START ---\n{task.context}\n--- DOCUMENT END ---"
    )


def require_ctx(models: list[str], required: int) -> dict[str, int]:
    """Served n_ctx per model spec. Aborts when any model serves less than `required`.

    Runs before the run dir exists, so a too-small context stops the run instead of
    every attempt failing on the server's context-size 400 and the summary reading
    as a model that cannot do the task.
    """
    served = {spec: served_ctx(resolve_model(spec)[0]) for spec in models}
    short = [f"{spec} ({ctx})" for spec, ctx in served.items() if ctx < required]
    if short:
        raise SystemExit(
            f"ERROR: served context below --num-ctx {required}: {', '.join(short)}\n"
            f"  Raise ctx-size in that model's build-* script, then `make build` "
            f"and restart `make serve`.")
    return served


def run_attempt(model: str, task: JsonTask, n: int, total: int, timeout: int,
                thinking_mode: str, seed: int | None = None) -> dict:
    print(f"    {task.key:14s} [{n}/{total}] ", end="", flush=True)
    name, model_think = resolve_model(model)
    think = get_effective_think(thinking_mode, model_think)
    prompt = build_prompt(task)
    options = seed_opts(attempt_seed(seed, n), {"temperature": 0.0})

    t0 = time.monotonic()
    try:
        text, meta = generate(name, prompt, timeout, think=think,
                              options=options, fmt=task.schema)
    except (urllib.error.URLError, TimeoutError) as e:
        print(f"FAIL ({time.monotonic()-t0:.1f}s): {e}")
        return {"ok": False, "error": str(e), "exc": e,
                "elapsed_s": time.monotonic() - t0}
    elapsed = time.monotonic() - t0

    valid_json = True
    parsed = None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        valid_json = False

    serrs = schema_errors(parsed, task.schema) if valid_json else ["no JSON"]
    schema_ok = valid_json and not serrs

    check_results = []
    if valid_json:
        for label, fn in task.checks:
            try:
                check_results.append((label, bool(fn(parsed))))
            except Exception:
                check_results.append((label, False))
    n_pass = sum(1 for _, ok in check_results if ok)
    n_checks = len(task.checks)
    facts_ok = schema_ok and n_pass == n_checks

    tag = ("ok " if facts_ok else
           "SCHEMA?" if not schema_ok else
           f"facts {n_pass}/{n_checks}")
    print(f"{tag:>9}  {elapsed:6.1f}s  {tok_per_s(meta):5.1f} tok/s  "
          f"prompt~{meta.get('prompt_eval_count', 0)}tok")
    return {
        "ok": True, "valid_json": valid_json, "schema_ok": schema_ok,
        "schema_errors": serrs, "n_pass": n_pass, "n_checks": n_checks,
        "facts_ok": facts_ok, "checks": check_results,
        "elapsed_s": elapsed, "tok_per_s": tok_per_s(meta),
        "prompt_tokens": meta.get("prompt_eval_count", 0), "text": text,
    }


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", nargs="+", required=True)
    ap.add_argument("--tasks", nargs="+", default=list(TASKS),
                    help=f"Subset of: {', '.join(TASKS)}. Long-context tasks, run only "
                         f"when named and above normal pressure: {', '.join(LONG_TASKS)}")
    ap.add_argument("--attempts", type=positive_int, default=3)
    ap.add_argument("--num-ctx", type=int, default=None,
                    help="minimum context each model must serve (checked against the "
                         "router before the run; default 65536, or 131072 at max)")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--thinking", choices=["auto", "on", "off"], default="off")
    ap.add_argument("--context-pressure", choices=list(PRESSURE), default="normal",
                    help="document length preset: normal (default, current docs), "
                         "medium (~15-19k prompt tok), high (~39-52k, sized for a "
                         "64k context), max (~88-116k, sized for 131072). high and "
                         "max are manual stress sweeps, not part of the default run.")
    ap.add_argument("--position", choices=["default", *POSITIONS, "all"], default="default",
                    help="single-needle placement: default (task's own), early/middle/late, "
                         "or all (run each as a separate variant). Multi-needle tasks ignore it.")
    ap.add_argument("--out-root", type=Path, default=DEFAULT_OUT_ROOT)
    add_seed_arg(ap)
    args = ap.parse_args()
    if args.num_ctx is None:
        args.num_ctx = min_ctx(args.context_pressure)

    known = {**TASKS, **LONG_TASKS}
    unknown = [t for t in args.tasks if t not in known]
    if unknown:
        print(f"unknown tasks: {unknown}; choose from {list(known)}", file=sys.stderr)
        return 1
    # A normal-length run under json/ is what promote.py reads for the leaderboard,
    # and the long-context tasks are not part of that score.
    long_named = [t for t in args.tasks if t in LONG_TASKS]
    if long_named and args.context_pressure == "normal":
        print(f"long-context tasks {long_named} need --context-pressure medium, high or max",
              file=sys.stderr)
        return 1
    tasks = resolve_tasks([known[t] for t in args.tasks], args.context_pressure, args.position)
    # Fail before creating a run dir, not after filling it with zeros. Before
    # require_ctx too, so a down router reports itself instead of a served_ctx error.
    preflight(list(args.models))
    served = require_ctx(args.models, args.num_ctx)

    run_dir = new_run_dir(args.out_root) / "json"
    run_dir.mkdir(parents=True)
    print(f"Run dir:  {rel_path(run_dir)}")
    print(f"Tasks:    {', '.join(t.key for t in tasks)}  ({args.attempts}/model each)")
    print(f"Models:   {', '.join(args.models)}")
    print(f"Pressure: {args.context_pressure} (×{PRESSURE[args.context_pressure]}), "
          f"position {args.position}")
    print(f"Context:  served {', '.join(f'{m} {c}' for m, c in served.items())} "
          f"(minimum {args.num_ctx}), temperature 0\n")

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
        if not ok:
            ranked.append({"model": model, "score": -1.0, "n_ok": 0,
                           "total": len(all_r)})
            continue
        n = len(ok)
        ranked.append({
            "model": model,
            "score": sum(1 for r in ok if r["facts_ok"]) / n,
            "n_score": sum(1 for r in ok if r["facts_ok"]),
            "json_rate": sum(1 for r in ok if r["valid_json"]) / n,
            "schema_rate": sum(1 for r in ok if r["schema_ok"]) / n,
            "fact_rate": sum(r["n_pass"] for r in ok) / sum(r["n_checks"] for r in ok),
            "avg_s": sum(r["elapsed_s"] for r in ok) / n,
            "avg_tps": avg_tps(ok),
            "n_ok": n, "total": len(all_r), "by_task": by_task,
        })
    ranked.sort(key=lambda r: (-r["score"], -r.get("schema_rate", 0), -r.get("avg_tps", 0)))

    all_ok = [r for by_task in summary.values() for rs in by_task.values()
              for r in rs if r.get("ok")]
    mean_prompt = (sum(r["prompt_tokens"] for r in all_ok) / len(all_ok)
                   if all_ok else 0)
    L = ["# JSON / long-context benchmark", "",
         f"- Tasks: {len(tasks)} ({', '.join(t.key for t in tasks)})",
         f"- Attempts per task: {args.attempts}",
         f"- Context pressure: **{args.context_pressure}** "
         f"(×{PRESSURE[args.context_pressure]} normal doc length), "
         f"needle position: {args.position}",
         f"- Observed prompt size: ~{mean_prompt:.0f} tokens mean (every model "
         f"checked to serve at least {args.num_ctx} context), temperature 0",
         "- **Score** = fraction of attempts that are schema-valid AND pass every "
         "content check (right facts out of a long document). Schema-valid but "
         "wrong-fact output scores 0.", ""]
    best = next((r for r in ranked if r["score"] >= 0), None)
    if best:
        L += [f"## 🏆 Winner: `{best['model']}` — score "
              f"{best['score']*100:.0f}% (schema {best['schema_rate']*100:.0f}%, "
              f"facts {best['fact_rate']*100:.0f}%)", ""]
        valid = [r for r in ranked if r["score"] >= 0]
        runner_up = valid[1]["score"] if len(valid) > 1 else None
        note = close_call_note(best["score"], runner_up, CLOSE_PTS,
                               f"{(best['score'] - (runner_up or 0))*100:.0f} pts")
        if note:
            L += [note, ""]
    L += ["| Rank | Model | Score | Valid JSON | Schema OK | Fact rate | Avg s | Tok/s |",
          "|---|---|---:|---:|---:|---:|---:|---:|"]
    for i, r in enumerate(ranked, 1):
        if r["n_ok"] == 0:
            L.append(f"| {i} | `{r['model']}` | (all failed) | — | — | — | — | — |")
            continue
        L.append(f"| {i} | `{r['model']}` | {r['score']*100:.0f}% | "
                 f"{r['json_rate']*100:.0f}% | {r['schema_rate']*100:.0f}% | "
                 f"{r['fact_rate']*100:.0f}% | {r['avg_s']:.1f} | {r['avg_tps']:.0f} |")

    # Per-task breakdown (score per model × task)
    L += ["", "### Per-task score (schema-valid AND all facts correct)", "",
          "| Model | " + " | ".join(t.key for t in tasks) + " |",
          "|---|" + "---|" * len(tasks)]
    for r in ranked:
        if r["n_ok"] == 0:
            continue
        cells = []
        for t in tasks:
            rs = [x for x in r["by_task"][t.key] if x.get("ok")]
            passed = sum(1 for x in rs if x["facts_ok"])
            cells.append(f"{passed}/{len(rs)}" if rs else "—")
        L.append(f"| `{r['model']}` | " + " | ".join(cells) + " |")

    def task_counts(r: dict) -> dict[str, tuple[int, int]]:
        done = {t.key: [x for x in r["by_task"][t.key] if x.get("ok")] for t in tasks}
        return {k: (sum(1 for x in rs if x["facts_ok"]), len(rs)) for k, rs in done.items()}

    L += head_to_head_section([(r["model"], task_counts(r)) for r in ranked if r["n_ok"]][:2])

    # uncertainty: CI on the composite score + the task each model is worst at
    L += ["", "### Uncertainty", "",
          "Composite score with a 95% Wilson CI, the weakest task, and a "
          "small-sample flag. A schema-valid but wrong-fact answer scores 0, so "
          "a wide CI here means real risk of shipping bad data.", ""]
    for r in ranked:
        if r["n_ok"] == 0:
            L.append(f"- `{r['model']}`: all attempts failed to produce output")
            continue
        rates = {}
        for t in tasks:
            rs = [x for x in r["by_task"][t.key] if x.get("ok")]
            if rs:
                rates[t.key] = sum(1 for x in rs if x["facts_ok"]) / len(rs)
        bits = [f"{r['score']*100:.0f}% (95% CI {ci_str(r['n_score'], r['n_ok'])})"]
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
        print(f"Winner:  {best['model']} (score {best['score']*100:.0f}%)")


if __name__ == "__main__":
    sys.exit(main())
