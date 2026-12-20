#!/usr/bin/env python3
"""
Promote the newest run results in eval/runs/<UTC>/ into the README leaderboard.

The problem this exists to prevent: `eval/runs/` is gitignored and the README
tables were hand-maintained, so the tables kept describing bases that were no
longer installed. That is exactly how the 2026-06-14 scores survived two base
swaps while still reading as current. A table nobody can regenerate is a table
nobody can trust.

This regenerates the block between the BENCH markers in README.md from whatever
`eval/runs/` actually holds, stamping the run directory and model set each number
came from. Anything outside the markers is untouched.

Usage:
  ./eval/promote.py                 # newest run per suite -> README.md
  ./eval/promote.py --dry-run       # print the block, write nothing
  ./eval/promote.py --check         # exit 1 if README is stale (for CI/hooks)
  ./eval/promote.py --run 20260728T182025Z   # pin one run stamp where present

Only suites that have a run are emitted; a suite with no results says so rather
than silently keeping an old row. Sources are parsed from each summary.md — the
`## 🏆` headline and the first `| Rank | Model |` table, which every runner
writes.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
RUNS = REPO_ROOT / "eval" / "runs"
README = REPO_ROOT / "README.md"

NO_RUNS = "no runs found"
START = "<!-- BENCH:START -->"
END = "<!-- BENCH:END -->"

WINNER_RE = re.compile(r"^##\s*🏆\s*[^:]+:\s*`([^`]+)`\s*—\s*(.+?)\s*$", re.M)
CLOSE_RE = re.compile(r"^⚠\s*\*\*Close result:\*\*", re.M)
# A leaderboard row is flagged as an older run when its run began more than this
# long before the newest one. Long enough for a `deep` pass, short enough that
# yesterday's runs are still flagged.
STALE_AFTER_HOURS = 12

# run-json.py states its document length in the summary. Only a normal-length
# run is the leaderboard's JSON row: a pressure pass is a different measurement,
# and one that finished last used to replace the row.
PRESSURE_RE = re.compile(r"^- Context pressure: \*\*(\w+)\*\*", re.M)

# suite -> (display label, preferred metric columns in priority order).
# The first column present in a summary's table wins, so a runner can rename a
# secondary column without breaking promotion.
SUITES: dict[str, tuple[str, tuple[str, ...]]] = {
    "speed":   ("Speed",               ("Gen tok/s",)),
    "code":    ("Coding",              ("Passed", "Pass rate")),
    "content": ("Content",             ("Clean", "Clean rate")),
    "learn":   ("Learning",            ("Teach /10",)),
    "tutor":   ("Tutor (leak-gated)",  ("Teach /10",)),
    "json":    ("JSON / long-context", ("Score",)),
    "persona": ("Prompt stack",        ("Clean rate",)),
    "tools":   ("Tool calling",        ("Passed", "Pass rate")),
    "agent":   ("Agentic tasks",       ("Passed", "Pass rate")),
}

# Extra context column worth carrying into the README next to the headline
# metric — the number that changes the decision when the headline is a tie.
SECONDARY: dict[str, str] = {
    "speed": "GPU/CPU split",
    "tools": "Pass rate",
    "learn": "Code pass",
    "tutor": "Leaks",
    "json": "Avg s",
    "agent": "Avg steps",
}


def parse_table(text: str) -> list[dict[str, str]]:
    """Parse the first `| Rank | Model | ... |` table into row dicts."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("| Rank | Model |"):
            header = [c.strip() for c in line.strip()[1:-1].split("|")]
            if (not line.rstrip().endswith("|") or len(header) < 3 or not all(header)
                    or len(set(header)) != len(header) or i + 1 >= len(lines)):
                return []
            divider = lines[i + 1].strip().split("|")
            if (len(divider) != len(header) + 2 or divider[0] or divider[-1]
                    or any(not re.fullmatch(r":?-+:?", c.strip()) for c in divider[1:-1])):
                return []
            rows = []
            models = set()
            for row in lines[i + 2:]:
                if not row.strip():
                    break
                if not row.startswith("|") or not row.rstrip().endswith("|"):
                    return []
                cells = [c.strip() for c in row.rstrip()[1:-1].split("|")]
                if len(cells) != len(header) or not cells[0].isdecimal():
                    return []
                model = cells[1].strip("`").strip()
                if not model or model in models:
                    return []
                models.add(model)
                rows.append(dict(zip(header, cells)))
            return rows
    return []


def _read_manifest(path: Path) -> dict | None:
    """Only an absent manifest is legacy. A damaged one cannot certify a run."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot read {path}: {exc}") from exc

    invalid = ValueError(f"invalid benchmark manifest: {path}")
    if (not isinstance(data, dict) or type(data.get("version")) is not int
            or data["version"] != 1 or data.get("run_id") != path.parent.name
            or data.get("output_class") not in ("official", "scratch")
            or not isinstance(data.get("models"), dict)
            or not isinstance(data.get("dirty"), (bool, type(None)))):
        raise invalid
    revision = data.get("revision")
    if revision is not None and (not isinstance(revision, str)
                                 or not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", revision)):
        raise invalid
    for name, item in data["models"].items():
        if not name or not isinstance(item, dict):
            raise invalid
        for key, pattern in (("prompt_sha256", r"[0-9a-f]{64}"),
                             ("build_info", r"b?[0-9]+(?:-[0-9a-f]+)?")):
            value = item.get(key)
            if value is not None and (not isinstance(value, str) or not re.fullmatch(pattern, value)):
                raise invalid
        flags = item.get("launch")
        if flags is not None:
            if not isinstance(flags, dict):
                raise invalid
            for key, value in flags.items():
                if key == "no-mmproj-offload":
                    if not isinstance(value, bool):
                        raise invalid
                elif not key or not isinstance(value, str) or not value:
                    raise invalid
        files = item.get("files")
        if not isinstance(files, dict):
            raise invalid
        for key, info in files.items():
            if key not in ("model", "spec-draft-model", "mmproj"):
                raise invalid
            if info is None:
                continue
            if (not isinstance(info, dict) or not isinstance(info.get("name"), str)
                    or not info["name"] or "/" in info["name"]):
                raise invalid
            for field in ("size", "mtime_ns"):
                value = info.get(field)
                if value is not None and (type(value) is not int or (field == "size" and value < 0)):
                    raise invalid
    return data


def _compatibility_warnings(parsed: dict, manifests: dict) -> list[str]:
    """Compare each known field across all runs, even across gaps in evidence."""
    legacy, incomplete, dirty = [], set(), []
    revisions, lineups = set(), set()
    known = {}
    coverage = {}
    for suite, entry in parsed.items():
        label = SUITES[suite][0]
        lineups.add(frozenset(entry["rows"]))
        manifest = manifests[entry["stamp"]]
        if manifest is None:
            legacy.append(label)
            continue
        if manifest.get("revision"):
            revisions.add(manifest["revision"])
        if not manifest.get("revision") or manifest.get("dirty") is None:
            incomplete.add(label)
        if manifest.get("dirty"):
            dirty.append(label)
        # Preflight includes judges. A ranked :think variant uses the base ID.
        evidence = manifest["models"]
        if any(spec.removesuffix(":think") not in evidence for spec in entry["rows"]):
            incomplete.add(label)
        for model, item in evidence.items():
            fields = {k: item.get(k) for k in ("build_info", "prompt_sha256")}
            flags = item.get("launch") or {}
            fields.update({f"launch.{k}": v for k, v in flags.items()})
            if (not item["files"].get("model") or not {"ctx-size", "temp"} <= flags.keys()
                    or not {"n-gpu-layers", "n-cpu-moe"} & flags.keys()):
                incomplete.add(label)
            for kind, info in item["files"].items():
                if info:
                    for key in ("name", "size", "mtime_ns"):
                        fields[f"files.{kind}.{key}"] = info.get(key)
            # A flag or sidecar reported by only some runs is uncertain.
            available = {key for key, value in fields.items() if value is not None}
            previous, source = coverage.setdefault(model, (available, label))
            if available != previous:
                incomplete.update((source, label))
            for key, value in fields.items():
                if value is None:
                    incomplete.add(label)
                    continue
                prior, other = known.setdefault((model, key), (value, suite))
                if value != prior:
                    raise ValueError(f"incompatible {model} {key} in {other} "
                                     f"({parsed[other]['stamp']}) and {suite} ({entry['stamp']})")

    warnings = []
    if legacy:
        affected = "all suites" if len(legacy) == len(parsed) else ", ".join(legacy)
        warnings.append("Unverified results without manifests for " + affected)
    if incomplete:
        warnings.append("Incomplete benchmark evidence for " + ", ".join(sorted(incomplete)))
    if len(lineups) > 1:
        warnings.append("Different model lineups across suites")
    if len(revisions) > 1:
        warnings.append("Different Git revisions across suites")
    if dirty:
        warnings.append("Uncommitted evaluation changes for " + ", ".join(dirty))
    return warnings


def newest_runs(pin: str | None, *, manifests: dict | None = None) -> dict[str, tuple[str, Path]]:
    """suite -> (run stamp, summary path), newest run per suite.

    Only directories containing a recognized summary participate in selection.
    """
    found: dict[str, tuple[str, Path]] = {}
    if not RUNS.is_dir():
        return found
    if manifests is None:
        manifests = {}
    candidates = []
    for run in RUNS.iterdir():
        if not run.is_dir() or (pin is not None and run.name != pin):
            continue
        summaries = {suite: run / suite / "summary.md" for suite in SUITES}
        available = {suite: path for suite, path in summaries.items() if path.is_file()}
        if available:
            candidates.append((run.name, available))

    # Keep first-seen suite order for model columns, but only read the newest
    # eligible summary. A superseded unreadable file cannot block promotion.
    by_suite: dict[str, list[tuple[str, Path]]] = {}
    for stamp, summaries in sorted(candidates, key=lambda item: _started(item[0])):
        for suite, path in summaries.items():
            by_suite.setdefault(suite, []).append((stamp, path))
    for suite, choices in by_suite.items():
        for stamp, path in reversed(choices):
            try:
                if suite == "json" and _is_pressure_run(path):
                    continue
            except (OSError, UnicodeError) as exc:
                raise ValueError(f"cannot read {path}: {exc}") from exc
            if stamp not in manifests:
                manifests[stamp] = _read_manifest(path.parent.parent / "manifest.json")
            manifest = manifests[stamp]
            if manifest is not None and manifest["output_class"] == "scratch":
                if pin is not None:
                    raise ValueError(f"cannot promote scratch run {stamp}")
                continue
            found[suite] = (stamp, path)
            break
    return found


def _started(stamp: str) -> tuple[datetime, int]:
    """Sort by UTC second, then the numeric suffix assigned by new_run_dir."""
    match = re.fullmatch(r"([0-9]{8}T[0-9]{6}Z)(?:-([1-9][0-9]*))?", stamp)
    if match:
        try:
            return datetime.strptime(match[1], "%Y%m%dT%H%M%SZ"), int(match[2] or 0)
        except ValueError:
            pass
    raise ValueError(f"invalid run stamp: {stamp}")


def _is_pressure_run(summary: Path) -> bool:
    """True for a JSON summary run at other than normal document length."""
    m = PRESSURE_RE.search(summary.read_text(encoding="utf-8"))
    return bool(m) and m.group(1) != "normal"


def metric(row: dict[str, str], prefs: tuple[str, ...]) -> str:
    for col in prefs:
        if row.get(col):
            return row[col]
    # Fall back to the first column after Rank/Model rather than dropping the row.
    rest = [k for k in row if k not in ("Rank", "Model")]
    return row[rest[0]] if rest else "—"


def build_block(pin: str | None) -> tuple[str, list[str]]:
    """Return (markdown block, warnings)."""
    manifests = {}
    runs = newest_runs(pin, manifests=manifests)
    warnings: list[str] = []
    if not runs:
        where = f"run {pin}" if pin else str(RUNS)
        return (f"{START}\n\n_No benchmark results found in {where}. "
                f"Run `./eval/run-profile.py standard --models gemma qwen qwen4 lite` "
                f"and the same with `judged`, "
                f"then `./eval/promote.py`._\n\n{END}"), [NO_RUNS]

    # Collect the model set across suites so the table columns are stable.
    models: list[str] = []
    parsed: dict[str, dict] = {}
    for suite, (stamp, path) in runs.items():
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise ValueError(f"cannot read {path}: {exc}") from exc
        rows = parse_table(text)
        metrics = SUITES[suite][1]
        if not rows or any(not any(row.get(key) for key in metrics) for row in rows):
            raise ValueError(f"missing or malformed ranking table in {path}")
        m = WINNER_RE.search(text)
        entry = {
            "stamp": stamp,
            "winner": m.group(1) if m else "—",
            "headline": m.group(2) if m else "",
            "close": bool(CLOSE_RE.search(text)),
            "rows": {r["Model"].strip("`"): r for r in rows},
        }
        parsed[suite] = entry
        for name in entry["rows"]:
            if name not in models:
                models.append(name)

    notices = _compatibility_warnings(parsed, manifests)
    warnings.extend(notices)

    # Staleness guard. "Newest per suite" silently mixes a fresh speed run with a
    # learn run from two base swaps ago — which is the exact drift this script was
    # written to kill, reintroduced one level down. A suite whose run began more
    # than STALE_AFTER_HOURS before the newest run is called out inline rather
    # than blended into the table. It was a UTC-day comparison until 2026-11-21,
    # which flagged the earlier suites of any pass that ran through midnight.
    stamps = sorted({e["stamp"] for e in parsed.values()}, key=_started)
    cutoff = _started(stamps[-1])[0] - timedelta(hours=STALE_AFTER_HOURS)
    for suite, e in parsed.items():
        e["stale"] = _started(e["stamp"])[0] < cutoff
    stale = sorted(s for s, e in parsed.items() if e["stale"])
    window = f"more than {STALE_AFTER_HOURS} hours before the newest run"
    if stale:
        warnings.append(
            f"stale suites ({window}): {', '.join(stale)} — "
            f"rerun ./eval/run-profile.py standard and judged so every row shares a lineup")

    L = [START, ""]
    L += [f"_Generated by `./eval/promote.py` from "
          f"{'run ' + stamps[0] if len(stamps) == 1 else f'{len(stamps)} runs, {stamps[0]}–{stamps[-1]}'} "
          f"(`eval/runs/`). Do not hand-edit: re-run the script._", ""]
    if notices:
        L += ["> **Comparison notes.** " + ". ".join(notices) + ".", ""]
    if stale:
        L += [f"> ⚠ **Mixed run dates.** {len(stale)} suite(s) below "
              f"(_{', '.join(SUITES[s][0] for s in stale)}_) come from a run that began "
              f"{window} and may describe a different base or lineup. "
              f"Rows marked ⚠ are not comparable with the rest; rerun "
              f"`./eval/run-profile.py standard` and `judged` to refresh them.", ""]
    L += ["| Suite | Winner | " + " | ".join(f"`{m}`" for m in models) + " |",
          "|---|---|" + "---|" * len(models)]

    for suite, (label, prefs) in SUITES.items():
        e = parsed.get(suite)
        if not e:
            L.append(f"| {label} | _not run_ | " + " | ".join("—" for _ in models) + " |")
            continue
        cells = []
        for name in models:
            row = e["rows"].get(name)
            if not row:
                cells.append("—")
                continue
            val = metric(row, prefs)
            sec = SECONDARY.get(suite)
            if sec and row.get(sec):
                val = f"{val}, {row[sec]}"
            cells.append(val)
        winner = "tie" if e["close"] else f"`{e['winner']}`"
        if e["stale"]:
            winner = f"⚠ {winner}"
        L.append(f"| {label} | {winner} | " + " | ".join(cells) + " |")

    L += ["", "Winner is `tie` where the runner flagged the margin as within its "
          "close-result threshold — those rows should break on speed, not the "
          "headline metric. Per-suite run directories:", ""]
    for suite in SUITES:
        e = parsed.get(suite)
        if e:
            L.append(f"- {SUITES[suite][0]}: `eval/runs/{e['stamp']}/{suite}/summary.md`"
                     + (" ⚠ older run" if e["stale"] else "")
                     + (f" — {e['headline']}" if e["headline"] else ""))
    L += ["", END]
    return "\n".join(L), warnings


def splice(block: str) -> str:
    text = README.read_text(encoding="utf-8")
    if START not in text or END not in text:
        raise SystemExit(
            f"README.md has no {START} / {END} markers — add them around the "
            f"leaderboard block so this script knows what to replace.")
    head, _, rest = text.partition(START)
    _, _, tail = rest.partition(END)
    return head + block + tail


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="print the block, write nothing")
    ap.add_argument("--check", action="store_true",
                    help="exit 1 if README.md does not match the current results")
    ap.add_argument("--run", default=None, metavar="STAMP",
                    help="pin to one eval/runs/<STAMP> instead of the newest per suite")
    args = ap.parse_args()

    try:
        block, warnings = build_block(args.run)
    except (OSError, ValueError) as exc:
        print(f"promotion stopped: {exc}", file=sys.stderr)
        return 1
    if NO_RUNS in warnings:
        print(f"promotion stopped: {NO_RUNS} for {args.run or RUNS}", file=sys.stderr)
        return 1
    for w in warnings:
        print(f"warning: {w}", file=sys.stderr)

    if args.dry_run:
        print(block)
        return 0

    updated = splice(block)
    current = README.read_text(encoding="utf-8")
    if args.check:
        if updated != current:
            print("README.md leaderboard is stale — run ./eval/promote.py", file=sys.stderr)
            return 1
        print("README.md leaderboard is up to date")
        return 0
    if updated == current:
        print("README.md leaderboard already up to date")
        return 0
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=README.parent,
                                         prefix=".README.md.", delete=False) as output:
            temporary = Path(output.name)
            output.write(updated)
        temporary.chmod(README.stat().st_mode & 0o7777)
        temporary.replace(README)
    except OSError as exc:
        print(f"promotion stopped: cannot replace {README}: {exc}", file=sys.stderr)
        return 1
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    print(f"README.md leaderboard updated from {RUNS}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
