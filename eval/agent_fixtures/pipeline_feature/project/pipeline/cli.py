"""Command line: python3 -m pipeline run --config FILE --input FILE..."""

import argparse
import sys
from datetime import date
from pathlib import Path

from pipeline.config import load_config
from pipeline.dates import parse_day
from pipeline.dedupe import dedupe
from pipeline.errors import PipelineError
from pipeline.export import to_json
from pipeline.filters import apply_filters
from pipeline.ingest.csv_source import load_csv
from pipeline.ingest.jsonl_source import load_jsonl
from pipeline.report import render_text
from pipeline.scoring import score_all

LOADERS = {".csv": load_csv, ".jsonl": load_jsonl}


def load_all(paths):
    listings = []
    for path in paths:
        loader = LOADERS.get(Path(path).suffix.lower())
        if loader is None:
            raise PipelineError(f"{path}: unsupported file type")
        listings += loader(path)
    return listings


def run(args):
    config = load_config(args.config)
    today = parse_day(args.today, "--today") if args.today else date.today()
    kept = apply_filters(dedupe(load_all(args.input)), config)
    scored = score_all(kept, config, today)
    text = to_json(scored) if args.format == "json" else render_text(scored)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="pipeline")
    commands = parser.add_subparsers(dest="command", required=True)
    run_cmd = commands.add_parser("run", help="read, filter, score and report")
    run_cmd.add_argument("--config", required=True)
    run_cmd.add_argument("--input", nargs="+", required=True)
    run_cmd.add_argument("--format", choices=["text", "json"], default="text")
    run_cmd.add_argument("--today", help="YYYY-MM-DD, for a repeatable run")
    run_cmd.add_argument("--out")
    args = parser.parse_args(argv)
    try:
        run(args)
    except (PipelineError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 0
