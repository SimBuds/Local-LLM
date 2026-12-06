# listings pipeline

Reads job listings from CSV and JSONL files, removes duplicates, filters them,
scores them, and prints a report.

    python3 -m pipeline run --config config.json --input data/listings.csv data/feed.jsonl

Options: `--format text|json` (default text), `--today YYYY-MM-DD` (default is
the real date), `--out FILE` (default is standard output).

Layout:

- `pipeline/ingest/`: one module per file type, and `normalize.py`, which turns
  a raw record into a `Listing`.
- `pipeline/dedupe.py`: one listing per company and title.
- `pipeline/config.py`: reads and checks `config.json`.
- `pipeline/filters.py`, `pipeline/scoring.py`: what is kept and how it ranks.
- `pipeline/report.py`, `pipeline/export.py`: the text and JSON output.
- `pipeline/cli.py`: the command line.

Tests:

    python3 -m unittest discover -s tests -t .

Planned work is described under `docs/`.
